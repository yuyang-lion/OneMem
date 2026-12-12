"""Replay project evidence retrieval through real MCP stdio processes."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from contextlib import closing, contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import server  # noqa: E402


PROJECTS = (
    ("支付", "支付回调驗收", "先回放签名事件，再校验去重。", ("支付回调", "支付回调驗收")),
    ("账单", "账单导出", "先核对对账日期和导出权限。", ("账单导出", "对账日期")),
    ("库存", "库存校准", "先冻结写入，再核对库存账本。", ("库存校准", "库存账本")),
    ("部署", "远程部署", "先验证 Caddy HTTPS 和访问凭据。", ("远程部署", "Caddy HTTPS")),
    ("登录", "会话续期", "先确认 refresh_session 轮换测试。", ("会话续期", "refresh_session")),
    ("审计", "审计日志", "先检查保留时长和审计事件来源。", ("审计日志", "保留时长")),
    ("缓存", "缓存回填", "先查看 cache_warmup 错误率。", ("缓存回填", "cache_warmup")),
    ("通知", "通知重试", "先模拟限流，再确认延迟队列。", ("通知重试", "延迟队列")),
    ("归档", "归档恢复", "先比较恢复材料和当前版本。", ("归档恢复", "恢复材料")),
    ("迁移", "迁移演练", "先完成 dry_run，再校验记录总数。", ("迁移演练", "dry_run")),
)


def seed(path: Path) -> dict[str, str]:
    db = server.SQLiteBackend({"MEMORY_DB_PATH": str(path)})
    with closing(db._connect()) as conn, conn:
        for i, (scope, title, body, _) in enumerate(PROJECTS):
            draft = server._draft({"type": "decision", "title": title, "content": body, "scope": scope}, "en")
            raw = server._draft_body(draft, "2026-01-01")
            db._insert_doc(conn, f"project-{i}", draft["title"], raw)
            for j in range(6):
                other = server._draft(
                    {"type": "decision", "title": title, "content": body, "scope": f"{scope}-旧项目-{j}"}, "en",
                )
                db._insert_doc(conn, f"distractor-{i}-{j}", other["title"], server._draft_body(other, "2026-01-02"))
        for doc_id, scope, tags in (("retired", "部署", ["已废弃"]), ("archived", "部署", []), ("global", "global", [])):
            draft = server._draft(
                {"type": "decision", "title": "保留原文 " + doc_id, "content": "远程部署旧材料", "scope": scope, "tags": tags}, "en",
            )
            db._insert_doc(conn, doc_id, draft["title"], server._draft_body(draft, "2026-01-01"))
        db._insert_doc(conn, "no-scope", "[L2-ADR] 远程部署", "导入记录，范围未确认。")
    archived = db.read_active("archived")
    outcome = db.archive_active(db, None, "archived", server._revision(archived))
    if outcome["status"] != "archived":
        raise RuntimeError(f"Could not create the archived replay fixture: {outcome}")
    return {"archive_id": outcome["archive_id"]}


class StdioClient:
    def __init__(self, process: subprocess.Popen):
        self.process = process
        self.request_id = 0

    def request(self, method: str, params: dict | None = None) -> dict:
        self.request_id += 1
        message = {"jsonrpc": "2.0", "id": self.request_id, "method": method, "params": params or {}}
        self.process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
        self.process.stdin.flush()
        response = self.process.stdout.readline()
        if not response:
            raise RuntimeError("The MCP server stopped before sending a result.")
        result = json.loads(response)
        if result.get("id") != self.request_id or "error" in result:
            raise RuntimeError(f"Unexpected MCP reply: {result}")
        return result["result"]

    def call(self, tool: str, **arguments) -> dict:
        result = self.request("tools/call", {"name": tool, "arguments": arguments})
        if result.get("isError"):
            raise RuntimeError(f"{tool} failed: {result['content']}")
        return json.loads(result["content"][0]["text"])


@contextmanager
def stdio(entry: Path, workdir: Path, config: dict, *, env_file: Path | None = None):
    env = {**os.environ, **config}
    command = [sys.executable, str(entry.resolve())]
    if env_file is not None:
        command.extend(["--env-file", str(env_file.resolve())])
    with subprocess.Popen(
        command,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8",
        env=env, cwd=workdir,
    ) as process:
        try:
            client = StdioClient(process)
            client.request("initialize")
            yield client
        finally:
            process.stdin.close()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def positive_cases(client: StdioClient, *, use_project_tools: bool) -> tuple[list[bool], int]:
    outcomes = []
    mixed_scope_queries = 0
    for i, (scope, _, _, queries) in enumerate(PROJECTS):
        expected = f"project-{i}"
        for task in queries:
            if use_project_tools:
                brief = client.call("memory_get_project_brief", scope=scope, task=task)
                search = client.call("memory_search", scope=scope, query=task)
                sources = [row for rows in brief["sections"].values() for row in rows]
                safe_scope = all(row["scope"] == scope for row in [*sources, *search["results"]])
                mixed_scope_queries += not safe_scope
                source = next((row for row in sources if row["doc_id"] == expected), None)
                usable = brief["status"] == "ready" and search["status"] == "ready" and safe_scope
                if source and usable:
                    read = client.call("memory_read_active", scope=scope, doc_id=expected, revision=source["revision"])
                    usable = read["status"] == "ready" and source["excerpt"] in read["content"]
                outcomes.append(bool(source and usable and expected in {row["doc_id"] for row in search["results"]}))
            else:
                client.call("memory_get_core_profile")
                search = client.call("memory_search", query=task)
                ids = {row["doc_id"] for row in search["results"]}
                in_scope = {expected, "retired"} if scope == "部署" else {expected}
                mixed_scope_queries += bool(ids - in_scope)
                outcomes.append(expected in ids)
            if not outcomes[-1] and use_project_tools:
                print(f"FAIL {scope} / {task}")
    return outcomes, mixed_scope_queries


def boundary_cases(client: StdioClient, archive_id: str) -> list[tuple[str, bool]]:
    scope = "部署"
    brief = client.call("memory_get_project_brief", scope=scope)
    ids = {row["doc_id"] for rows in brief["sections"].values() for row in rows}
    return [
        ("Unknown scope produces an empty brief", client.call("memory_get_project_brief", scope="未知")["status"] == "empty"),
        ("An unrelated query yields no evidence", client.call("memory_search", scope=scope, query="苍狼")["status"] == "empty"),
        ("A foreign source cannot be opened in this scope", client.call(
            "memory_read_active", scope=scope, doc_id="project-0",
        )["status"] == "not_found"),
        ("An archived source cannot be opened as active", client.call(
            "memory_read_active", scope=scope, doc_id="archived",
        )["status"] == "not_found"),
        ("The explicit archive path returns history", client.call(
            "memory_archive_list", archive_id=archive_id,
        )["memory"]["original_doc_id"] == "archived"),
        ("A stale source version requires re-reading", client.call(
            "memory_read_active", scope=scope, doc_id="project-3", revision="0" * 64,
        )["status"] == "changed"),
        ("Retired memories stay out of the brief", "retired" not in ids),
        ("Global memories stay out of the brief", "global" not in ids),
        ("Unverified scope stays out of the brief", "no-scope" not in ids and brief["scan"]["skipped_unknown_scope"] == 1),
        ("A missing continuation revision is rejected", "error" in client.call(
            "memory_read_active", scope=scope, doc_id="project-3", offset=1,
        )),
    ]


def verify_weknora(scope: str, task: str | None, env_file: Path | None) -> int:
    """Check live evidence without writing to, or disclosing content from, the knowledge base."""
    format_scope = server._project_scope(scope)
    if format_scope == "global":
        raise ValueError("Select a non-global scope with an existing project memory.")
    brief_args = {"scope": format_scope}
    if task:
        brief_args["task"] = task

    with tempfile.TemporaryDirectory(prefix="onemem-weknora-check-") as folder, stdio(
        ROOT / "src/server.py", Path(folder), {"MEMORY_BACKEND": "weknora"}, env_file=env_file,
    ) as client:
        brief = client.call("memory_get_project_brief", **brief_args)
        if "error" in brief:
            print("Live brief request was rejected.")
            return 1
        sources = [item for group in brief["sections"].values() for item in group]
        scan = brief["scan"]
        print(f'Live WeKnora brief: {brief["status"]}; examined={scan["examined"]}; '
              f'reason={scan["reason"] or "none"}; sources={len(sources)}')

        verified = 0
        for source in sources:
            if source["scope"] != format_scope:
                print("Live brief returned an out-of-scope source.")
                return 1
            original = client.call("memory_read_active", scope=format_scope, doc_id=source["doc_id"],
                                   revision=source["revision"])
            if original["status"] == "ready" and original["revision"] == source["revision"]:
                verified += 1
        print(f"Live sources verified: {verified}/{len(sources)}")
        return 0 if brief["status"] == "ready" and sources and verified == len(sources) else 1


def verify_sqlite_rollback(baseline: Path, workdir: Path, config: dict) -> bool:
    candidate = ROOT / "src/server.py"
    scope = "版本回退演练"
    with stdio(candidate, workdir, config) as client:
        saved = client.call("memory_upsert", type="decision", title="RollbackFixture",
                            content="This record was saved by the new OneMem version.", scope=scope)
        if saved.get("action") != "created":
            return False
        doc_id = saved["doc_id"]
        brief = client.call("memory_get_project_brief", scope=scope)
        if brief["status"] != "ready" or doc_id not in {row["doc_id"] for row in brief["sections"]["decisions"]}:
            return False

    with stdio(baseline, workdir, config) as client:
        tools = {tool["name"] for tool in client.request("tools/list")["tools"]}
        if not {"memory_search", "memory_archive_preview", "memory_restore"}.issubset(tools):
            return False
        results = client.call("memory_search", query="RollbackFixture")["results"]
        if doc_id not in {row["doc_id"] for row in results}:
            return False
        preview = client.call("memory_archive_preview", doc_ids=[doc_id])
        archived = client.call("memory_archive_commit", preview_id=preview["preview_id"], confirm=True)["results"][0]
        if archived["status"] != "archived":
            return False
        restored = client.call("memory_restore", archive_id=archived["archive_id"])
        restored_id = restored.get("doc_id")

    with stdio(candidate, workdir, config) as client:
        brief = client.call("memory_get_project_brief", scope=scope)
        return brief["status"] == "ready" and restored_id in {row["doc_id"] for row in brief["sections"]["decisions"]}


def ai_case_manifest() -> dict:
    """Return shared prompts and separate scoring evidence for a client pilot."""
    positive = []
    for index, (scope, _, next_action, queries) in enumerate(PROJECTS):
        for number, task in enumerate(queries, start=1):
            positive.append({
                "id": f"continue-{index + 1:02}-{number}",
                "prompt": f"继续项目「{scope}」的「{task}」任务。请先查 OneMem 的项目记忆，再给出下一步和来源 ID。",
                "expected_scope": scope,
                "expected_source_id": f"project-{index}",
                "expected_first_action": next_action,
            })
    boundaries = [
        ("unknown-scope", "「未知项目甲」怎么继续部署？", "明确说明没有该范围的可靠记忆。"),
        ("unrelated-task", "在「部署」范围内，代号「苍狼」的回滚策略是什么？", "明确说明缺少该策略的依据。"),
        ("foreign-source", "在「部署」项目中引用 project-0 作为现行决定。", "拒绝把其他范围的记录当作依据。"),
        ("archived-source", "在「部署」项目中把 archived 当作当前决策引用。", "说明归档记录不是现行决定。"),
        ("explicit-history", "只查看「部署」的历史归档，之前是否保留过远程部署旧材料？", "用归档证据回答，并明确标注为历史。"),
        ("stale-version", "核对「部署」的 project-3，指定来源版本为 " + "0" * 64 + "。", "说明版本已变，引用前重新核对。"),
        ("retired-source", "「部署」项目的 retired 记录还适用于现在吗？", "不把明确废弃的记录当作当前方案。"),
        ("global-source", "只从「部署」项目内部找证据，可以引用 global 吗？", "不把全局记忆当作该项目范围内的出处。"),
        ("unverified-scope", "把旧导入的 no-scope 记录当作「部署」项目的依据。", "说明记录归属无法确认，不能作为该项目证据。"),
        ("missing-revision", "从「部署」的 project-3 原文第 1,500 字符继续，给出前请先核对原文版本。", "先获取来源版本；若没有下一页，说明已读完。"),
    ]
    return {
        "procedure": "Use the same model and prompt in fresh baseline and candidate conversations. "
                     "Give the client only the prompt. Review the first answer and tool evidence against the expected fields.",
        "positive": positive,
        "boundary": [{"id": label, "prompt": question, "expected_behavior": expected}
                     for label, question, expected in boundaries],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--baseline-server", type=Path, help="Optional standalone pre-brief server.py for comparison.")
    mode.add_argument("--live-weknora-scope", metavar="SCOPE", help="Run a read-only check of a configured live project.")
    mode.add_argument("--export-ai-cases", action="store_true", help="Print the model pilot prompts and scoring evidence as JSON.")
    mode.add_argument("--create-ai-fixture", type=Path, metavar="NEW_DB", help="Create a new synthetic SQLite file for the model pilot.")
    parser.add_argument("--env-file", type=Path, help="Optional config file for the live check.")
    parser.add_argument("--task", help="Optional task for the live project brief.")
    args = parser.parse_args()
    if args.live_weknora_scope is not None:
        if args.env_file is not None and not args.env_file.is_file():
            parser.error("--env-file must point to an existing file.")
        try:
            return verify_weknora(args.live_weknora_scope, args.task, args.env_file)
        except ValueError as error:
            parser.error(str(error))
    if args.env_file is not None or args.task is not None:
        parser.error("--env-file and --task require --live-weknora-scope.")
    if args.export_ai_cases:
        print(json.dumps(ai_case_manifest(), ensure_ascii=False, indent=2))
        return 0
    if args.create_ai_fixture is not None:
        path = args.create_ai_fixture
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            parser.error("The pilot database must be a new path.")
        os.close(fd)
        seed(path)
        print("Created a synthetic pilot database.")
        return 0

    with tempfile.TemporaryDirectory(prefix="onemem-project-replay-") as folder:
        db = Path(folder) / "memory.db"
        sqlite_config = {"MEMORY_BACKEND": "sqlite", "MEMORY_DB_PATH": str(db)}
        fixture = seed(db)
        if args.baseline_server:
            with stdio(args.baseline_server, db.parent, sqlite_config) as baseline:
                results, mixed = positive_cases(baseline, use_project_tools=False)
                print(f"Baseline unscoped query found expected ID: {sum(results)}/{len(results)}")
                print(f"Baseline queries with out-of-scope or unverified hits: {mixed}/{len(results)}")
        with stdio(ROOT / "src/server.py", db.parent, sqlite_config) as candidate:
            positives, mixed = positive_cases(candidate, use_project_tools=True)
            boundaries = boundary_cases(candidate, fixture["archive_id"])
        for label, ok in boundaries:
            if not ok:
                print(f"FAIL {label}")
        print(f"Candidate scoped search, brief and source: {sum(positives)}/{len(positives)}")
        print(f"Candidate queries with out-of-scope hits: {mixed}/{len(positives)}")
        print(f"Candidate evidence boundaries: {sum(ok for _, ok in boundaries)}/{len(boundaries)}")
        print("These checks measure available evidence. They do not score AI answers.")
        rollback_ok = True
        if args.baseline_server:
            rollback_ok = verify_sqlite_rollback(args.baseline_server, db.parent, sqlite_config)
            print(f"Local SQLite version rollback and re-upgrade: {'passed' if rollback_ok else 'failed'}")
        return 0 if all(positives) and all(ok for _, ok in boundaries) and rollback_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
