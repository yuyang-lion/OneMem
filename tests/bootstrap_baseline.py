"""Measure existing first-read behavior. Only synthetic data in a temporary SQLite DB."""

from __future__ import annotations

import json
import tempfile
from contextlib import closing
from pathlib import Path

from project_brief_replay import ROOT, server, stdio


def seed(path: Path, noise: int) -> None:
    db = server.SQLiteBackend({"MEMORY_DB_PATH": str(path)})
    with closing(db._connect()) as conn, conn:
        def add(key, kind, scope, title, body, date="2026-01-01"):
            draft = server._draft(dict(type=kind, scope=scope, title=title, content=body), "zh")
            db._insert_doc(conn, key, draft["title"], server._draft_body(draft, date))
            conn.execute("UPDATE docs SET updated_at = ? WHERE id = ?", (date, key))

        add("profile", "profile", "global", "画像", "旧设备环境。" * 300 + "\n称呼我为小林。")
        add("lang", "preference", "global", "回复语言", "优先使用简体中文。")
        add("style", "habit", "global", "评审习惯", "先给结论，再列风险。")
        add("task", "project", "Demo", "上线", "待办：复核回滚清单。")
        for i in range(noise):
            add(f"private-{i:04}", "project", "Personal", f"私人事项 {i}", "合成干扰项。", "2026-12-01")


def inspect_candidates(env: dict) -> dict:
    """Check the existing internal reader, without a search query or a new MCP tool."""
    view = server.ProjectMemoryRead(env, verification_slots=3)
    rows = [row for row in view.candidates("global")
            if row["type"] in {"profile", "preference", "habit"} and not row["needs_review"]]
    verified = view.verify_selected(rows)
    return {
        "verified_ids": sorted(verified),
        "examined": view.scan()["examined"],
        "complete": view.scan()["complete"],
    }


def measure(noise: int) -> dict:
    with tempfile.TemporaryDirectory(prefix="onemem-bootstrap-") as folder:
        root = Path(folder)
        db = root / "fixture.db"
        seed(db, noise)
        settings = root / "fixture.env"
        settings.write_text("MEMORY_BACKEND=sqlite\n", encoding="utf-8")
        env = dict(MEMORY_BACKEND="sqlite", MEMORY_DB_PATH=str(db), MEMORY_DATA_DIR=folder,
                   ONEMEM_CLIENT="", HOME=folder, PYTHONDONTWRITEBYTECODE="1")
        with stdio(ROOT / "src/server.py", root, env, env_file=settings) as client:
            first = client.call("memory_get_core_profile")
            catalog = [item["doc_id"] for item in first["memory_catalog"]]
            more = client.call("memory_read_core_profile", doc_id=first["core_profile_doc_id"],
                               offset=first["profile_next_offset"], revision=first["profile_revision"])
            known = client.call("memory_search", scope="global", query="回复语言")
            brief = client.call("memory_get_project_brief", scope="Demo")
            rejected = client.call("memory_get_project_brief", scope="global")
            return {
                "records": first["total_memories"],
                "first_profile_chars": len(first["core_profile"]),
                "name_on_first_page": "小林" in first["core_profile"],
                "name_on_second_page": "小林" in more["core_profile"],
                "pref_titles": len({"lang", "style"}.intersection(catalog)),
                "personal_titles": sum(key.startswith("private-") for key in catalog),
                "known_query_hits_lang": any(r["doc_id"] == "lang" for r in known["results"]),
                "demo_continuation": [r["doc_id"] for r in brief["sections"]["continuation_sources"]],
                "global_brief_rejected": "error" in rejected,
                "internal_without_query": inspect_candidates(env),
            }


if __name__ == "__main__":
    for count in (0, 30, 1000):
        print(json.dumps(measure(count), ensure_ascii=False))
