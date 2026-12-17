"""Local stdio setup. Browser requests name a client, never a file or a command."""
from __future__ import annotations

import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time

from .manage import Issue

LABELS = {"codex":"Codex", "claude":"Claude Code", "cursor":"Cursor", "workbuddy":"WorkBuddy"}
ACTIONS = {"clients", "sources", "connect_preview", "connect_commit"}
NAMES = ("onemem", "personal-memory", "personal_memory", "memory-mcp")


def location(client):
    home = Path.home()
    paths = {"claude": home/".claude.json", "workbuddy": home/".workbuddy/mcp.json",
             "cursor": home/".cursor/mcp.json",
             "codex": Path(os.environ.get("CODEX_HOME") or home/".codex")/"config.toml"}
    return paths[client]


def _entry(app, client):
    core = app.core
    source = Path(core.__file__).resolve()
    root = source.parent.parent
    env = {"ONEMEM_CLIENT":client, "MEMORY_DATA_DIR":str(core._data_directory().resolve())}
    if app.local:
        env.update(MEMORY_BACKEND="sqlite", MEMORY_DB_PATH=str(core._sqlite_database_path(app.cfg).resolve()))
        settings = os.devnull
        if app.cfg.get("MEMORY_HISTORY_DB_PATH"):
            env["MEMORY_HISTORY_DB_PATH"] = str(Path(app.cfg["MEMORY_HISTORY_DB_PATH"]).expanduser().resolve())
    else:
        # Never copy credentials into a client config or silently fall back to a different KB.
        settings = app.env_file
        if not settings or not settings.is_file():
            raise Issue("请用本次安装的配置文件启动管理页，再接入客户端。")
        disk = core.read_env_file(settings)
        keys = ("WEKNORA_BASE_URL","WEKNORA_KB_ID","WEKNORA_API_KEY","WEKNORA_ARCHIVE_KB_ID","WEKNORA_HISTORY_KB_ID")
        if core.uses_sqlite(disk) or any(disk.get(k) != app.cfg.get(k) for k in keys):
            raise Issue("配置文件与当前连接不一致。请先核对服务配置并重启管理页。")
        env["MEMORY_BACKEND"] = "weknora"
    for key in ("MEMORY_JOB_DIR","MEMORY_ARCHIVE_STATE_PATH"):
        if app.cfg.get(key):
            env[key] = str(Path(app.cfg[key]).expanduser().resolve())
    if app.cfg.get("MEMORY_MCP_LANG"):
        env["MEMORY_MCP_LANG"] = app.cfg["MEMORY_MCP_LANG"]
    if (root/"onemem-package.json").is_file() and (root/"launcher.py").is_file():
        args = ["-I","-B","-S","-X","utf8",str(root/"launcher.py")]
    else:
        args = ["-B","-X","utf8",str(source)]
    return {"command":sys.executable, "args":[*args,"--env-file",str(settings)], "env":env}


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError()
    return result


def _parse(raw, toml):
    if toml:
        try:
            import tomllib
        except ImportError:
            raise Issue("请使用桌面安装包或 Python 3.11 以上版本编辑 Codex 配置。")
        return tomllib.loads(raw.decode("utf-8"))
    return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique)


def _toml_patch(raw, name, entry):
    # Keep comments and unrelated settings byte-for-byte. Only replace conventional
    # top-level blocks. Parse the result again to catch dotted keys and multiline strings.
    quote = lambda x: json.dumps(x, ensure_ascii=False)
    section = "mcp_servers." + name
    keep, skip = [], False
    for line in raw.decode("utf-8").splitlines(keepends=True):
        if line.lstrip().startswith("["):
            skip = bool(re.fullmatch(r"\s*\[" + re.escape(section) + r"(?:\.[a-zA-Z_\d-]+)*\]\s*(?:#.*)?", line.strip()))
        if not skip:
            keep.append(line)
    env = entry.get("env") or {}
    env_block = ""
    if env:
        env_block = f"\n[{section}.env]\n" + "".join(
            f"{key} = {quote(value)}\n" for key, value in env.items()
        )
    return ("".join(keep) + f"\n[{section}]\ncommand = {quote(entry['command'])}\n"
            + f"args = {quote(entry['args'])}\n" + env_block).encode()


def _read(path):
    if not path.is_absolute() or path.is_symlink() or path.parent.is_symlink():
        raise Issue("配置路径包含链接，请手动核对。")
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_size > 4 * 1024 * 1024:
        raise Issue("配置不是普通文件或超过 4 MiB。")
    return path.read_bytes()


def _propose(app, client):
    path = location(client)
    raw = _read(path)
    toml = client == "codex"
    data = _parse(raw, toml) if raw is not None else {}
    field = "mcp_servers" if toml else "mcpServers"
    if not isinstance(data, dict) or not isinstance(data.get(field, {}), dict):
        raise ValueError()
    servers = data.setdefault(field, {})
    existing = [key for key in servers if key.lower() in NAMES]
    if len(existing) > 1:
        raise Issue("找到多个记忆服务，请先手动整理为一个。")
    name = existing[0] if existing else "onemem"
    entry = _entry(app, client)
    if existing and servers[name] == entry:
        return "configured", name, raw, raw
    if existing:
        prior = servers[name]
        if not isinstance(prior, dict) or not (
                str(prior.get("url","")).rstrip("/").endswith("/memory-mcp")
                or any(isinstance(v,str) and Path(v).name in ("server.py","launcher.py")
                       and ("onemem" in v.lower() or "memory-mcp" in v.lower() or v in entry["args"])
                       for v in prior.get("args",[]) or [])):
            raise Issue("同名服务的来源不明，已保留原配置。")
    servers[name] = entry
    updated = (_toml_patch(raw or b"",name,entry) if toml else
               (json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+"\n").encode())
    if _parse(updated, toml) != data:
        raise ValueError()
    return ("replace" if existing else "new"), name, raw, updated


def _change(app, client):
    try:
        return _propose(app, client)
    except Issue:
        raise
    except (OSError, ValueError, TypeError, RecursionError):
        raise Issue("无法安全修改该配置，请检查文件格式和权限。")


def _fingerprint(path, original, updated):
    return hashlib.sha256(os.fsencode(path)+b"\x00"+(original or b"")+b"\x00"+updated).hexdigest()


def _save(path, original, updated):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
    try:
        tmp.write_bytes(updated)
        backup = None
        if original is not None:
            with tempfile.NamedTemporaryFile(dir=path.parent,prefix=path.name+".onemem-",suffix=".bak",delete=False) as f:
                f.write(original)
                backup = Path(f.name).name
        if _read(path) != original:
            raise Issue("配置已变化，请重新预览。")
        if original is None:
            os.link(tmp,path)
        else:
            tmp.replace(path)
        return backup
    finally:
        tmp.unlink(missing_ok=True)


def _seen_path(core, cfg, client):
    db = core._sqlite_database_path(cfg).resolve() if core.uses_sqlite(cfg) else None
    target = core._project_catalog_target(cfg,"",db)
    return core._data_directory()/"clients"/target/(client+".json")


def observe(core, client, msg):
    """Only a generated stdio launch may report activity. Never log request data."""
    if client not in LABELS or not isinstance(msg,dict) or msg.get("method") not in ("initialize","tools/list","tools/call"):
        return
    try:
        path = _seen_path(core,core.load_config(),client)
        core._write_json_snapshot(path, {"at":int(time.time())})
    except (OSError,ValueError):
        pass


def _status(app, client):
    item = dict(client=client, label=LABELS[client])
    try:
        item["state"] = _change(app, client)[0]
    except Issue as error:
        item.update(state="blocked",reason=str(error))
    try:
        seen = _seen_path(app.core,app.cfg,client).stat().st_mtime
        item["seen"] = datetime.datetime.fromtimestamp(seen,datetime.timezone.utc).isoformat()
    except OSError:
        pass
    return item


def call(app, action, args, cursor):
    if action == "sources":
        def annotate(item, doc):
            header = doc["content"].split("\n\n",2)[1].splitlines()
            agent = header[1].rpartition(" | Source-Agent: ")[2].strip() if len(header)>1 else ""
            item["agent"] = agent if agent and agent!="unknown" and len(agent)<=80 and not app.core.has_secret(agent) else "未知来源"
        result = app._catalog(args, cursor, annotate=annotate)
        totals = {}
        for row in result["results"]:
            name = row["agent"]
            group = totals.setdefault(name, {"agent":name,"count":0,"latest":""})
            group["count"] += 1
            group["latest"] = max(group["latest"],row.get("updated_at") or "")
        result["results"] = list(totals.values())
        return result

    # A project credential cannot inspect or change machine-wide client settings.
    if app.bound:
        raise PermissionError()
    if action == "clients":
        return {"results":[_status(app,c) for c in LABELS]}
    manager = app.management
    if not manager.writable:
        raise PermissionError()
    if action == "connect_preview":
        client = args.get("client")
        if not isinstance(client,str) or client not in LABELS:
            raise ValueError()
        state, name, original, updated = _change(app,client)
        if state == "configured":
            raise Issue("已经接入，请重启客户端。")
        path = location(client)
        plan = dict(operation="connect", scope=args["scope"], client=client,
                    digest=_fingerprint(path,original,updated))
        return manager.issue_ticket(plan, dict(label=LABELS[client],state=state,name=name,
                                              file=path.name,backup=original is not None))
    if args.get("confirm") is not True or not isinstance(args.get("ticket"),str):
        raise ValueError()
    with manager.lock:
        plan = manager.plans.get(args["ticket"])
        if (not plan or plan["operation"]!="connect" or plan["until"]<=time.monotonic()
                or plan["scope"]!=args["scope"]):
            raise Issue("请重新预览接入配置。")
        if "done" not in plan:
            client = plan["client"]
            path = location(client)
            _, _, original, updated = _change(app,client)
            if _fingerprint(path,original,updated) != plan["digest"]:
                raise Issue("配置发生变化，请重新预览。")
            plan["done"] = {"backup":_save(path,original,updated)}
        return plan["done"]
