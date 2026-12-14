"""Project-bound console changes and maintenance. Never dispatch arbitrary MCP calls."""
from __future__ import annotations

import datetime
import json
import os
import re
import secrets
import threading
import time
from pathlib import Path
from contextlib import closing

from .backups import EmptyScope, backup, directory, inventory


READ = {
    "archives": {"scope", "cursor"}, "archived": {"scope", "archive_id", "revision"},
    "operations": {"scope", "cursor"}, "job": {"scope", "job_id"},
}
WRITE = {
    "connect_preview": {"scope","client"}, "connect_commit": {"scope","ticket","confirm"},
    "local_sessions": {"scope","client"},
    "extract": {"scope","export","sessions"},
    "import_preview": {"scope", "export", "sessions"}, "import_commit": {"scope", "export", "sessions", "ticket", "confirm"},
    "editor": {"scope", "doc_id", "revision"}, "download": {"scope", "filename"},
    "prepare": {"scope", "resume_id", "operation", "sources", "archive_id", "revision", "draft", "task"},
    "commit": {"scope", "ticket", "confirm", "keep_separate"},
}
CHANGED = "记录或目标标题已变化，请刷新后重新预览。"


class Issue(ValueError):
    """Only fixed, user-safe messages are sent to the browser."""


def _id(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 128 or value != value.strip():
        raise ValueError()
    return value


def _snapshot(core, row, scope, revision):
    if (not row or (core._identity(row) or (None, None))[1] != scope or core._revision(row) != revision):
        raise Issue(CHANGED)
    return row


def _check(result):
    if "error" in result:
        if "Refused" in result["error"]:
            raise Issue("检测到可能的凭据，请先移除敏感信息。")
        if result.get("status") == "changed":
            raise Issue(CHANGED)
        raise Issue("操作未完成。请核对原文、目标标题和归档配置。")
    return result


class Management:
    def __init__(self, app, writable, reminder_dir):
        self.core, self.cfg, self.local = app.core, app.cfg, app.local
        self.writable = writable
        archive = self.cfg.get("WEKNORA_ARCHIVE_KB_ID", "").strip()
        self.archive = self.local or bool(archive and archive != self.cfg.get("WEKNORA_KB_ID"))
        self.reviews = Path(reminder_dir) if reminder_dir else self.core._data_directory() / "reviews"
        self.lock = threading.Lock()
        self.plans = {}

    def call(self, action, args, cursor):
        core, scope = self.core, args["scope"]
        if action == "job":
            job_id = _id(args.get("job_id"))
            if not re.fullmatch("[a-f0-9]{64}", job_id):
                raise ValueError()
            path = core._generation_directory(self.cfg) / (job_id + ".json")
            job = None if path.is_symlink() else core._read_generation_job(path)
            if (not job or job.get("scope") != scope or job.get("request", {}).get("scope") != scope
                    or job.get("result", {}).get("scope") != scope):
                raise Issue("当前范围没有可查看的简报。")
            return job["result"]
        if action == "operations":
            return self.operations(scope, int(cursor or 0))
        if action in ("archives", "archived"):
            if not self.archive:
                raise Issue("尚未配置独立归档库。")
            if action == "archives":
                return self.archives(scope, int(cursor or 0))
            row = self.archived(args)
            return {"title": row["title"], "content": row["content"]}
        if not self.writable:
            raise PermissionError()
        if action == "download":
            name = args.get("filename")
            if name not in [row["filename"] for row in inventory(core, self.cfg, scope)]:
                raise ValueError()
            path = directory(core, self.cfg, scope) / name
            return open(path, "rb", opener=lambda p, flags: os.open(p, flags | getattr(os, "O_NOFOLLOW", 0)))
        if action == "editor":
            view = core.ProjectMemoryRead(self.cfg)
            doc = _snapshot(core, view.read_source(_id(args.get("doc_id"))), scope, args.get("revision"))
            data = core._memory_data(doc)
            if data["tags"] is None:
                raise Issue("这条记忆的标签格式无法识别，请先核对原文。")
            return {"title":doc["title"], "tags":data["tags"], "content":data["body"]}
        # HTTP request threads do not inherit the main thread's project context.
        token = core._PROJECT_CONFIG.set(self.cfg)
        try:
            if action == "prepare":
                return self.prepare(args)
            with self.lock:
                return self.commit(args)
        finally:
            core._PROJECT_CONFIG.reset(token)

    def archived(self, args):
        core = self.core
        key = _id(args.get("archive_id"))
        if self.local:
            row = None
            with core._sqlite_memory_snapshot(core._sqlite_database_path(self.cfg), 5) as conn:
                if conn is not None:
                    row = conn.execute("SELECT title,content FROM memory_archive WHERE original_doc_id=?", (key,)).fetchone()
        else:
            row = core.WeKnoraBackend(self.cfg, read_deadline=time.monotonic()+12).read_archive(key)
        return _snapshot(core, row, args["scope"], args.get("revision"))

    def archives(self, scope, offset, *, decision=None):
        core, size = self.core, 20
        if self.local:
            rows = []
            with core._sqlite_memory_snapshot(core._sqlite_database_path(self.cfg), 5) as conn:
                if conn is not None and conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='memory_archive'"
                ).fetchone():
                    rows = [dict(r) for r in conn.execute(
                        "SELECT original_doc_id,original_doc_id AS archive_id,title,content,archived_at FROM memory_archive WHERE "
                        + core.SQLITE_PROJECT_SCOPE + "=? ORDER BY archived_at DESC,original_doc_id LIMIT ? OFFSET ?",
                        (scope, size+1, offset))]
            more = len(rows) > size
            rows = rows[:size]
        else:
            backend = core.WeKnoraBackend(self.cfg, read_deadline=time.monotonic()+12)
            archive = backend._archive_backend()
            docs, total = archive._knowledge_page(offset//size+1, size)
            more = offset+len(docs) < total if total is not None else len(docs) == size
            rows = [backend.read_archive(d["id"]) for d in docs
                    if (d.get("title") or "").startswith(core.ARCHIVE_PREFIX+" ")]
        items = []
        for row in rows:
            identity = core._identity(row) if row else None
            if identity and identity[1] == scope:
                if decision and identity[0] != "decision":
                    continue
                items.append(dict(archive_id=row["archive_id"], revision=core._revision(row), scope=scope,
                                  title=row["title"], type=identity[0], updated_at=row["archived_at"],
                                  excerpt=core._memory_data(row)["body"][:160]))
                if decision:
                    decision(items[-1], {**row, "id": row["original_doc_id"]})
        return {"results": items, "next_cursor": str(offset+size) if more else None}

    def pending_dir(self, scope):
        # The receipt root is already partitioned by server, active KB and archive KB.
        log = self.core.archive_log(self.core.get_backend(self.cfg))
        return log.directory / "console" / self.core._digest(scope)

    def pending(self, scope):
        if self.local or not self.writable:
            return []
        items = []
        for path in self.pending_dir(scope).glob("*.json"):
            if path.is_symlink() or not re.fullmatch("[a-f0-9]{48}", path.stem):
                continue
            plan = self.core._read_generation_job(path)
            if plan and plan["scope"] == scope:
                items.append({"resume_id": path.stem, "operation": plan["operation"], "titles": plan["titles"]})
        return items

    def operations(self, scope, offset):
        core = self.core
        report_path = core.review_report_path(self.cfg, scope, self.reviews)
        report = None
        if report_path.is_file():
            raw = json.loads(report_path.read_text(encoding="utf-8"))
            if raw.get("scope") == scope:
                report = {key: raw[key] for key in ("as_of", "complete", "matching_scope", "issues")}
                report.update({k: len(raw[k]) for k in ("merge_candidates", "archive_candidates",
                                                        "stale_for_review", "other_for_review")})
        jobs = []
        for path in core._generation_directory(self.cfg).glob("*.json"):
            if path.is_symlink() or not re.fullmatch("[a-f0-9]{64}", path.stem):
                continue
            job = core._read_generation_job(path)
            if not job or job.get("scope") != scope or job.get("request", {}).get("scope") != scope:
                continue
            public = {k: job.get(k) for k in ("status", "attempts", "error")}
            jobs.append(dict(public, job_id=path.stem, updated=path.stat().st_mtime,
                             task=job["request"]["task"], result=(job.get("result") or {}).get("status")))
        jobs.sort(key=lambda row: (-row["updated"], row["job_id"]))
        return {"pending": self.pending(scope), "report": report, "jobs": jobs[offset:offset+20], "backups": inventory(core, self.cfg, scope),
                "next_cursor": str(offset+20) if len(jobs) > offset+20 else None}

    def prepare(self, args):
        core, scope, op = self.core, args["scope"], args.get("operation")
        if op == "resume":
            if self.local or set(args) != {"scope", "operation", "resume_id"}:
                raise ValueError()
            resume_id = _id(args["resume_id"])
            if not re.fullmatch("[a-f0-9]{48}", resume_id):
                raise ValueError()
            path = self.pending_dir(scope) / (resume_id + ".json")
            plan = None if path.is_symlink() else core._read_generation_job(path)
            if not plan or plan.get("scope") != scope or plan["operation"] not in ("create","edit","merge","archive","restore"):
                raise Issue("该操作已结束，请刷新任务列表。")
            display = dict(scope=scope, operation=op, originals=plan["titles"], draft=plan.get("draft"))
            return self.issue_ticket({**plan, "resume_id": resume_id}, display)
        fields = {"create": {"draft"}, "edit": {"draft", "sources"}, "merge": {"draft", "sources"},
                  "archive": {"sources"}, "delete": {"sources"}, "restore": {"archive_id", "revision"}, "queue": {"task"},
                  "report": set(), "backup": set()}
        if not isinstance(op, str) or op not in fields or args.keys() - {"scope","operation"} != fields[op]:
            raise ValueError()
        if op in ("edit", "merge", "archive", "restore") and not self.archive:
            raise Issue("请先配置独立归档库，保护原有版本。")
        plan = {"scope": scope, "operation": op}
        display = {"scope": scope, "operation": op}
        if "draft" in args:
            raw = args["draft"]
            agent = "OneMem Console"
            if op == "create" and isinstance(raw, dict) and "extracted_from" in raw:
                from .clients import LABELS
                raw = raw.copy()
                agent = raw.pop("extracted_from")
                if agent not in (*LABELS.values(), "对话导入"):
                    raise ValueError()
            if (not isinstance(raw, dict) or raw.keys() != {"title", "type", "tags", "content"}
                    or not all(isinstance(raw[k], str) for k in ("title", "type", "content"))
                    or not isinstance(raw["tags"], list) or len(raw["tags"]) > 64 or len(raw["title"]) > 512):
                raise ValueError()
            draft = core._draft({**raw, "scope": scope, "source_agent": agent},
                                core._normalize_lang(self.cfg.get("MEMORY_MCP_LANG")))
            body = core._draft_body(draft, datetime.date.today().isoformat())
            if core.has_secret(body):
                raise Issue("检测到可能的凭据，请先移除敏感信息。")
            display["draft"] = draft
        if "sources" in args:
            revisions = args["sources"]
            low, high = (2, core.MERGE_SOURCE_LIMIT) if op == "merge" else (1, 1)
            if not isinstance(revisions, dict) or not low <= len(revisions) <= high:
                raise ValueError()
            view = core.ProjectMemoryRead(self.cfg)
            originals = [_snapshot(core, view.read_source(_id(key)), scope, rev) for key, rev in revisions.items()]
            display["originals"] = [r["title"] for r in originals]
            if op == "delete":
                plan["sources"] = revisions.copy()
                display["type"] = core._identity(originals[0])[0]
                return self.issue_ticket(plan, display)
            if op == "archive":
                plan["sources"] = revisions.copy()
                result = _check(core.tool_archive_preview({"doc_ids": list(revisions)}))
                if any(r.get("revision") != revisions[r["doc_id"]] for r in result["items"]):
                    raise Issue(CHANGED)
            else:
                result = _check(core.tool_merge_preview({**draft, "doc_ids": list(revisions),
                                                        "source_revisions": revisions}))
                plan["draft"] = result["draft"]
                display["diffs"] = result["candidates"]
            plan["preview_id"] = result["preview_id"]
        elif op == "create":
            backend = core.get_backend(self.cfg)
            listed = backend.list_docs()
            if core._slot_conflicts(core._named_documents(backend, draft["title"], listed),
                                    draft["title"], (draft["type"], scope), set()):
                raise Issue("同名记忆已存在或无法核实归属，请打开原记录编辑或换一个标题。")
            try:
                similar = core._similar_candidates(backend, listed, draft)
                if any(c["reason"] == "unknown_identity" for c in similar):
                    raise Issue("相似记录归属不明，请先检查现有记忆。")
                display["similar"] = similar
                plan["similar"] = bool(similar)
            except (OSError, RuntimeError):
                raise Issue("相似性检查暂不可用，请稍后再试。")
            plan.update(draft=draft, body=body)
        elif op == "restore":
            entry = self.archived(args)
            if core.has_secret(entry["content"]):
                raise Issue("归档中含有疑似凭据，无法恢复。")
            be = core.get_backend(self.cfg)
            active = [r for r in core._named_documents(be, entry["title"])
                      if core._identity(r) in (None, core._identity(entry))]
            if len(active) > 1 or (active and not core._identity(active[0])):
                raise Issue("同名记录归属不明或存在多个版本，请先核对。")
            display.update(originals=[entry["title"]], archived=entry["content"])
            plan.update(archive_id=args["archive_id"], revision=args["revision"], current_id="", current_rev=None)
            if active:
                display["replacement"] = active[0]["content"]
                plan.update(current_id=active[0]["id"], current_rev=core._revision(active[0]))
        elif op == "queue":
            task = core._project_text(args["task"], "task", required=True)
            if scope == "global" or core.has_secret(task):
                raise Issue("请选择具体项目，并移除疑似凭据。")
            plan["task"] = display["task"] = task
        plan["titles"] = display.get("originals") or ([draft["title"]] if op == "create" else [])
        return self.issue_ticket(plan, display)

    def issue_ticket(self, plan, display):
        ticket = secrets.token_hex(24)
        with self.lock:
            now = time.monotonic()
            self.plans = {k:v for k,v in self.plans.items() if v["until"] > now}
            if len(self.plans) >= 100:
                raise Issue("本次会话预览过多，请稍后再试。")
            self.plans[ticket] = {**plan, "until": now+600}
        return {**display, "ticket": ticket}

    def commit(self, args):
        core, scope = self.core, args["scope"]
        key = _id(args.get("ticket"))
        plan = self.plans.get(key)
        if not plan or plan["until"] <= time.monotonic() or plan["scope"] != scope:
            raise Issue("预览已失效，请重新预览。")
        if plan["operation"] in ("import", "connect"):
            raise ValueError()
        if args.get("confirm") is not True or (plan.get("similar") and args.get("keep_separate") is not True):
            raise ValueError()
        if "done" in plan:
            return plan["done"]
        if plan["operation"] == "archive" and "resume_id" not in plan and not plan.get("submitted"):
            doc_id, revision = next(iter(plan["sources"].items()))
            _snapshot(core, core.ProjectMemoryRead(self.cfg).read_source(doc_id), scope, revision)
            plan["submitted"] = True
        key = plan.get("resume_id", key)
        path = None
        if not self.local and plan["operation"] in ("create","edit","merge","archive","restore"):
            path = self.pending_dir(scope) / (key + ".json")
            if "resume_id" in plan and not path.is_file():
                raise Issue("该操作已结束，请刷新任务列表。")
            # Persist only after confirmation. A lost HTTP response must not force a new write.
            if not path.exists():
                core._write_json_snapshot(path, {k:v for k,v in plan.items() if k not in ("until","similar")})
        try:
            result = self.execute(key, plan)
        except Issue:
            if path and plan["operation"] in ("edit", "merge"):
                log = core.archive_log(core.get_backend(self.cfg))
                preview_id = plan["preview_id"]
                if log.get("merge_document_attempt", preview_id) and not log.get("merge_done", preview_id):
                    return {"action": "pending"}
            if path:
                path.unlink(missing_ok=True)
            raise
        if result.get("action") == "pending":
            return {"action":"pending"}
        if path:
            path.unlink(missing_ok=True)
        plan["done"] = {k:v for k,v in result.items() if k in ("action","doc_id","job_id","filename")}
        return plan["done"]

    def execute(self, key, plan):
        core, scope, op = self.core, plan["scope"], plan["operation"]
        if op == "create":
            result = self.create(key, plan)
        elif op == "delete":
            # The checked revision covers the full Markdown, including its project.
            doc_id, revision = next(iter(plan["sources"].items()))
            if plan.get("submitted"):
                raise Issue("已提交删除，请刷新列表核对结果。")
            plan["submitted"] = True
            status = core.get_backend(self.cfg).delete_active(doc_id, revision)
            if status in ("missing", "changed"):
                raise Issue(CHANGED)
            if status == "failed":
                raise Issue("删除被拒绝，请检查写入权限。")
            if status != "deleted":
                raise Issue("暂时无法确认删除结果，请刷新列表核对。")
            result = {"action": "deleted"}
        elif op in ("edit", "merge"):
            result = core.tool_merge_commit({"preview_id":plan["preview_id"],"draft":plan["draft"],"confirm":True})
        elif op == "archive":
            reply = _check(core.tool_archive_commit({"preview_id":plan["preview_id"],"confirm":True}))
            result = {"action": reply["results"][0]["status"]}
        elif op == "restore":
            result = core.tool_restore({"archive_id":plan["archive_id"], "current_doc_id":plan["current_id"],
                                        "request_id":key}, expected_entry=plan["revision"],
                                       expected_current=plan["current_rev"])
        elif op == "queue":
            job = _check(core.tool_queue_generation({"scope":scope, "task":plan["task"], "request_id":key}))
            result = {"action":"queued", "job_id":job["job_id"]}
        elif op == "report":
            report = core._collect_review_reminder(scope, self.cfg, core.REVIEW_REMINDER_DEFAULT_PAGES)
            if not report["complete"] and not report["examined"]:
                raise Issue("扫描失败，保留原有报告。")
            core._write_json_snapshot(core.review_report_path(self.cfg, scope, self.reviews), report)
            result = {"action":"reported"}
        elif op == "backup":
            try:
                result = backup(core, self.cfg, scope, key)
            except EmptyScope:
                raise Issue("本范围暂无可备份的记忆。")
        else:
            raise ValueError()
        _check(result)
        if result.get("action") not in ("pending", "created", "updated", "merged", "archived", "deleted", "restored",
                                       "queued", "reported", "backed_up"):
            if result.get("doc_id"):
                raise Issue("已保存新版本，但原记录发生变化。请先核对活跃记忆和归档。")
            raise Issue(CHANGED)
        return result

    def create(self, key, plan):
        core = self.core
        draft = plan["draft"]
        be = core.get_backend(self.cfg)
        title, identity = draft["title"], (draft["type"], draft["scope"])
        if self.local:
            with closing(be._connect()) as conn, conn:
                conn.execute("BEGIN IMMEDIATE")
                if core._slot_conflicts(be._named_rows(conn, title), title, identity, set()):
                    raise Issue(CHANGED)
                doc_id = secrets.token_hex(16)
                be._insert_doc(conn, doc_id, title, plan["body"])
        else:
            log = core.archive_log(be)
            if not log.get("console_create_attempt", key) and not log.get("console_create", key):
                if core._slot_conflicts(core._named_documents(be, title), title, identity, set()):
                    raise Issue(CHANGED)
            try:
                doc_id, _ = be._operation_document(log, "console_create", key, title, plan["body"], status="publish")
            except core.ArchiveWriteRejected:
                raise Issue("远端拒绝写入，请检查配置和写入权限。")
            except core.ArchivePending:
                return {"action":"pending"}
        return {"action":"created", "doc_id":doc_id}
