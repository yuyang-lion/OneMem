"""Decision history and conversation imports scoped to the running console."""

from __future__ import annotations

import datetime
import hashlib
import json
import re
import time

from .manage import Issue

FIELDS = {
    "graph": {"scope", "root_ids", "depth"},
    "timeline": {"scope", "cursor"},
    "history": {"scope", "query", "cursor"},
    "history_source": {"scope", "doc_id", "revision", "offset"},
}
IMPORT_LIMIT = 16 * 1024 * 1024


def timeline(app, scope, cursor):
    # Page the two catalogs independently. Only attach opaque links, never an
    # unverified predecessor ID. The client joins matching authorized events.
    active, archive = json.loads(cursor) if cursor else (0, 0 if app.management.archive else None)

    def annotate(item, doc):
        record, _ = app.core._project_record(doc, scope)
        item["event"] = app._signature("decision", scope, doc["id"])
        if record["previous"]:
            item["previous"] = app._signature("decision", scope, record["previous"])
        item["recorded"] = record["updated_at"]
        if "archive_id" in item:
            item["archived_at"] = item["updated_at"]
            item["updated_at"] = item["archived_at"] or item["recorded"]

    live = app._catalog({"scope":scope, "type":"decision"}, active, annotate=annotate) if active is not None else {}
    saved = app.management.archives(scope, int(archive), decision=annotate) if archive is not None else {}
    offsets = [live.get("next_cursor"), saved.get("next_cursor")]
    return {"results": live.get("results", []) + saved.get("results", []),
            "partial": bool(live.get("partial")), "archive": app.management.archive,
            "next_cursor": json.dumps(offsets) if any(offsets) else None}


def message_summary(item, doc):
    _, _, text = doc["content"].partition("\n\n")
    metadata, _, body = text.partition("\n\n")
    updated = re.search(r" \| Updated: (\d{4}-\d{2}-\d{2})$", metadata.split("\n", 1)[0])
    item["updated_at"] = updated[1] if updated and updated[1] != "1970-01-01" else None
    try:
        original = json.loads(body)
    except (ValueError, RecursionError):
        return
    message = original.get("message") if isinstance(original, dict) else None
    if not isinstance(message, dict):
        return
    if isinstance(original.get("conversation_id"), str) and isinstance(original.get("node_id"), str):
        item["conversation"] = original["conversation_id"]
        item["node"] = original["node_id"]
        item["parent"] = original.get("parent_id")
    author = message.get("author")
    role = (author.get("role") if isinstance(author, dict) else None) or message.get("role")
    if role in ("user", "assistant", "system", "tool"):
        item["role"] = role
    content = message.get("content")
    if isinstance(content, dict) and isinstance(content.get("parts"), list):
        content = " ".join(p for p in content["parts"] if isinstance(p, str))
    if isinstance(content, str) and content.strip():
        item["excerpt"] = " ".join(content.split())[:200]


def history_settings(app):
    try:
        return app.core._history_config(app.cfg)
    except (OSError, ValueError, RuntimeError):
        return None


def _receipt_path(app, cfg, scope):
    core = app.core
    db = core._sqlite_database_path(cfg).resolve() if app.local else None
    target = core._project_catalog_target(cfg, scope, db)
    return core._generation_directory(app.cfg) / "history" / (target + ".json")


def _normalized(export):
    from history_import import normalize_history
    try:
        records = normalize_history(export, max_bytes=4 * IMPORT_LIMIT)
        digest = hashlib.sha256()
        for _, _, original in records:
            digest.update(original.encode("utf-8"))
            digest.update(b"\x00")
    except OverflowError:
        raise Issue("展开后的消息超过 64 MiB，请使用命令行导入。")
    except (ValueError, TypeError, RecursionError):
        raise Issue("无法解析对话，请使用包含独立会话和消息 ID 的 conversations.json。")
    if not records:
        raise Issue("导出文件中没有可导入的消息。")
    return records, digest.hexdigest()


def history(app, action, args, cursor):
    core, manager, scope = app.core, app.management, args["scope"]
    if action.startswith("import_") and not manager.writable:
        raise PermissionError()
    if scope == "global":
        raise Issue("请先选择具体项目。")
    cfg = history_settings(app)
    if not cfg:
        raise Issue("历史库未配置或与其他存储冲突，请先配置独立历史库。")
    if action == "history_source":
        if not args.get("revision"):
            raise ValueError()
        return core.tool_read_active(args, cfg=cfg)
    receipt = _receipt_path(app, cfg, scope)
    if action == "history":
        result = app._catalog(args, cursor, cfg=cfg, annotate=message_summary)
        if not cursor and not receipt.is_symlink():
            summary = core._read_generation_job(receipt)
            if summary and summary.get("scope") == scope:
                result["last_import"] = {k:summary[k] for k in (
                    "at", "messages", "saved", "reused", "blocked", "failed", "pending")}
        return result

    from .capture import records_for, samples
    records, digest = records_for(app, args)
    if action == "import_preview":
        summary = {"messages":len(records), "blocked":0}
        summary["chunks"] = sum(1 for _ in core._history_documents(records, scope, summary))
        if "sessions" in args:
            summary["samples"] = samples(core,records)
        # Never persist the upload or cache conversation text in preview tickets.
        plan = {"scope":scope, "operation":"import", "digest":digest, "target":str(receipt)}
        return manager.issue_ticket(plan, summary)
    key = args.get("ticket")
    if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{48}", key) or args.get("confirm") is not True:
        raise ValueError()
    with manager.lock:
        plan = manager.plans.get(key)
        if (not plan or plan["until"] <= time.monotonic() or plan["scope"] != scope
                or plan["operation"] != "import" or plan["digest"] != digest or plan["target"] != str(receipt)):
            raise Issue("预览已过期或文件内容已变化，请重新预览。")
        if "done" not in plan:
            summary = core.import_history_records(records, scope, app.cfg)
            summary["at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
            plan["done"] = summary
        core._write_json_snapshot(receipt, {"scope": scope, **plan["done"]})
        return plan["done"]
