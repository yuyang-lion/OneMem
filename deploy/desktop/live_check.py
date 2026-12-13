"""Opt-in read-only WeKnora checks. Never print API responses or credentials."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile


def check(command, settings):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("WEKNORA_", "MEMORY_", "PYTHON"))}
    with tempfile.TemporaryDirectory() as temp:
        env.update(MEMORY_DATA_DIR=temp, HOME=temp, USERPROFILE=temp)
        def run(args, data=""):
            proc = subprocess.run([*command, "--env-file", settings, *args], cwd=temp,
                                  env=env, input=data, capture_output=True, encoding="utf-8", timeout=95)
            if proc.returncode:
                raise RuntimeError("WeKnora check failed. Verify network, config and read permissions.")
            return proc.stdout
        # Refuse SQLite before invoking --check, which could initialize a local DB.
        values = {}
        for raw in settings.read_text(encoding="utf-8").splitlines():
            key, _, value = raw.partition("=")
            values[key.strip()] = value.strip().strip("'\"")
        if values.get("MEMORY_BACKEND", "weknora").lower() != "weknora" or not values.get("WEKNORA_KB_ID"):
            raise ValueError("Provide a WeKnora configuration file.")
        if "WeKnora connection verified" not in run(["--check"]):
            raise RuntimeError("WeKnora unavailable.")
        print("OK WeKnora connection", flush=True)
        for tool, args, key in [("memory_list", {"limit": 2}, "memories"),
                                ("memory_search", {"query": "OneMem", "top_k": 2}, "results")]:
            req = dict(jsonrpc="2.0", id=1, method="tools/call", params=dict(name=tool, arguments=args))
            try:
                res = json.loads(run([], json.dumps(req)+"\n"))["result"]
                body = json.loads(res["content"][0]["text"])
                items = body[key]
                if not isinstance(items, list) or len(items) > 2 or any(not row["doc_id"] for row in items):
                    raise ValueError()
            except (ValueError, KeyError, IndexError, TypeError):
                raise RuntimeError(f"{tool} response failed validation") from None
            print("OK", tool, "with hits" if items else "empty",
                  "keyword fallback" if body.get("search_mode") == "keyword" else "", flush=True)
        if list(Path(temp).rglob("*.db")):
            raise RuntimeError("Unexpected SQLite file")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", required=True, type=Path)
    parser.add_argument("command", nargs="+")
    args = parser.parse_args()
    check([str(Path(p).resolve()) for p in args.command], args.env_file.resolve())
