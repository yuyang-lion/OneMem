"""One-time offline conversion of legacy OneMem operation receipts."""
import argparse
import json
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from weknora_receipts import WeKnoraReceipts, _save


def convert_legacy(source: Path) -> int:
    """Offline only. Publish the complete journal together and keep the source intact."""
    source = source.expanduser().absolute()
    target = source.with_name(source.name + ".d")
    if target.exists():
        raise FileExistsError(f"Refusing to overwrite {target}")
    with tempfile.TemporaryDirectory(dir=source.parent) as tmp:
        root = Path(tmp) / "receipts"
        count = 0
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as db:
            for scope, stage, key, raw in db.execute("SELECT scope,stage,key,value FROM memory_archive_operations"):
                value = json.loads(raw)
                if scope == "sqlite" or not isinstance(value, dict):
                    raise ValueError("Expected a WeKnora operation journal.")
                log = WeKnoraReceipts(root, scope)
                if not log.remember(stage, key, value)[1] or log.get(stage, key) != value:
                    raise ValueError("Could not verify the converted receipt.")
                count += 1
        _save(root / "converted.json", {"rows": count})
        root.rename(target)
    return count


def main():
    parser = argparse.ArgumentParser(description="Convert an offline WeKnora operation journal to JSON receipts.")
    parser.add_argument("path", type=Path)
    print(f"Converted {convert_legacy(parser.parse_args().path)} receipts. Original file retained.")


if __name__ == "__main__":
    main()
