#!/usr/bin/env python3
"""Optional one-way read-only backup: export WeKnora `mem` docs to local Markdown files."""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import server  # noqa: E402


def main():
    cfg = server.load_config()
    if server.uses_sqlite(cfg):
        raise SystemExit("Markdown export requires WeKnora. Use SQLite's .backup command to back up your database.")
    out_dir = Path(cfg.get("BACKUP_DIR", Path.cwd() / "backups"))
    out_dir.mkdir(parents=True, exist_ok=True)
    docs = server.list_all_docs(cfg)
    for d in docs:
        title = d.get("title") or d.get("id")
        safe_name = re.sub(r'[/\\:*?"<>|]', "_", title).strip() + ".md"
        content = server.read_doc_content(cfg, d["id"])
        (out_dir / safe_name).write_text(content + "\n", encoding="utf-8")
    print(f"Backed up {len(docs)} memories from WeKnora to {out_dir}")


if __name__ == "__main__":
    main()
