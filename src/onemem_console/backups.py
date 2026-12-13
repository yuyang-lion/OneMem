"""Scope-filtered exports. No user-supplied file names or paths."""
from __future__ import annotations

import datetime
import json
import os
import re
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path


class EmptyScope(ValueError):
    pass


def directory(core, cfg, scope):
    local = core._sqlite_database_path(cfg).resolve() if core.uses_sqlite(cfg) else None
    target = core._project_catalog_target(cfg, scope, local)
    root = Path(cfg.get("BACKUP_DIR") or core._data_directory() / "backups").expanduser()
    return root / target


def inventory(core, cfg, scope):
    items = []
    for path in sorted(directory(core, cfg, scope).glob("onemem-*"), reverse=True):
        if path.is_symlink() or not re.fullmatch(r"onemem-\d{8}-\d{6}-[a-f0-9]{12}\.(db|zip)", path.name):
            continue
        if path.is_file():
            items.append({"filename":path.name, "bytes":path.stat().st_size})
    return items[:20]


def _local(core, cfg, scope, target):
    # Rebuild a new database so unrelated rows cannot survive in free pages or the FTS index.
    copied = 0
    with core._sqlite_memory_snapshot(core._sqlite_database_path(cfg), 10) as src:
        if src is None:
            raise EmptyScope()
        be = core.SQLiteBackend({"MEMORY_BACKEND":"sqlite", "MEMORY_DB_PATH":str(target)})
        with closing(be._connect()) as dest, dest:
            for row in src.execute("SELECT id,title,content,created_at,updated_at FROM docs WHERE "
                                   + core.SQLITE_PROJECT_SCOPE + "=?", (scope,)):
                if (core._identity(row) or (None,None))[1] != scope:
                    continue
                be._insert_doc(dest, row["id"], row["title"], row["content"])
                dest.execute("UPDATE docs SET created_at=?,updated_at=? WHERE id=?",
                             (row["created_at"], row["updated_at"], row["id"]))
                copied += 1
            if src.execute("SELECT 1 FROM sqlite_master WHERE name='memory_archive'").fetchone():
                for row in src.execute("SELECT original_doc_id,title,content,archived_at FROM memory_archive WHERE "
                                       + core.SQLITE_PROJECT_SCOPE + "=?", (scope,)):
                    if (core._identity(row) or (None,None))[1] == scope:
                        dest.execute("INSERT INTO memory_archive VALUES (?,?,?,?)", tuple(row))
                        copied += 1
            dest.commit()
            dest.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            # A downloaded snapshot must also open in a read-only directory without WAL sidecars.
            if dest.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
                raise RuntimeError("Backup could not be finalized")
            if dest.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("Backup verification failed")
    return copied


def _remote(core, cfg, scope, target):
    be = core.get_backend(cfg)
    manifest = []
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as bundle:
        for item in be.list_docs():
            if not (item.get("title") or "").startswith(tuple(core.TYPE_TO_PREFIX.values())):
                continue
            row = be.read_active(item["id"])
            if not row:
                raise RuntimeError("Catalog changed")
            if (core._identity(row) or (None,None))[1] != scope:
                continue
            name = f"memory-{len(manifest)+1:06d}.md"
            bundle.writestr(name, row["content"])
            manifest.append(dict(file=name, doc_id=item["id"], title=row["title"], revision=core._revision(row)))
        bundle.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return len(manifest)


def backup(core, cfg, scope, key):
    folder = directory(core, cfg, scope)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    local = core.uses_sqlite(cfg)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    name = f"onemem-{stamp}-{key[:12]}" + (".db" if local else ".zip")
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        path = Path(temp) / name
        if not (_local if local else _remote)(core, cfg, scope, path):
            raise EmptyScope()
        path.chmod(0o600)
        os.link(path, folder/name)
    return {"action":"backed_up", "filename":name}
