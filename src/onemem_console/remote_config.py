"""Conflict-safe preview/commit for remote connector client entries (T08).

This layer reuses the console's existing client-file parser, fingerprint and
atomic save helpers.  It never stores a URL, database path or credential in a
client configuration; the entry only launches the local connector by alias.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import secrets
import sys
import threading
import time

from . import clients
from .manage import Issue


ALIAS_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
SENSITIVE_CONFIG_RE = re.compile(
    r"(?i)(?<![a-z0-9])(?:[a-z0-9]+[-_])*(?:authorization|api[-_]?key|"
    r"access[_-]?token|auth[_-]?token|client[_-]?secret|secret[_-]?key|"
    r"token|secret|password|passwd|credential|bearer)\b\s*['\"]?\s*[:=]"
)


def _validate_alias(alias):
    if not isinstance(alias, str) or not ALIAS_RE.fullmatch(alias):
        raise Issue("连接别名需以小写字母开头，仅含小写字母、数字、连字符或下划线。")
    return alias


def _validate_client(client):
    if not isinstance(client, str) or client not in clients.LABELS:
        raise ValueError()
    return client


def _display_path(path):
    try:
        return "~/" + Path(path).resolve().relative_to(Path.home().resolve()).as_posix()
    except (ValueError, OSError):
        return Path(path).name


def contains_sensitive_config(raw):
    """Conservatively identify a file that must not be copied to a plain backup."""

    if not raw:
        return False
    text = raw.decode("utf-8", errors="replace")
    try:
        from onemem_connect.bootstrap import contains_secret
        if contains_secret(text):
            return True
    except Exception:
        pass
    return bool(SENSITIVE_CONFIG_RE.search(text))


def connector_script_path():
    return Path(__file__).resolve().parents[1] / "onemem_connector.py"


def connector_entry(alias, *, connector_script=None):
    _validate_alias(alias)
    script = Path(connector_script).expanduser().absolute() if connector_script else connector_script_path()
    if script.suffix.lower() != ".py" or script.name.startswith("."):
        raise Issue("连接器启动脚本无效。")
    return {
        "command": sys.executable,
        "args": ["-I", "-B", "-S", "-X", "utf8", str(script), "stdio", "--alias", alias],
    }


def _is_remote_connector_entry(entry, alias):
    if not isinstance(entry, dict):
        return False
    args = entry.get("args")
    if not isinstance(args, list) or any(not isinstance(item, str) for item in args):
        return False
    names = [Path(item).name for item in args]
    if "onemem_connector.py" not in names or "stdio" not in args:
        return False
    for index, item in enumerate(args[:-1]):
        if item == "--alias" and args[index + 1] == alias:
            return True
    return False


def _is_local_onemem_entry(entry):
    if not isinstance(entry, dict):
        return False
    args = entry.get("args")
    env = entry.get("env")
    if isinstance(args, list) and any(
        isinstance(item, str) and Path(item).name in ("server.py", "launcher.py")
        for item in args
    ):
        if isinstance(env, dict) and any(
            str(key).startswith(("MEMORY_", "WEKNORA_")) for key in env
        ):
            return True
        if "--env-file" in args:
            return True
    return False


class RemoteConfigPlanner:
    def __init__(
        self,
        *,
        path_resolver=None,
        connector_script=None,
        clock=None,
        ticket_ttl=300,
    ):
        self._path_resolver = path_resolver or clients.location
        self._connector_script = connector_script
        self._clock = clock or time.monotonic
        self._ttl = int(ticket_ttl)
        self._plans = {}
        self._lock = threading.Lock()

    def _path(self, client):
        try:
            return Path(self._path_resolver(client)).expanduser().absolute()
        except (KeyError, TypeError, ValueError, OSError):
            raise Issue("无法定位该客户端的配置文件。") from None

    def _prepare(self, client, alias):
        client = _validate_client(client)
        alias = _validate_alias(alias)
        path = self._path(client)
        try:
            original = clients._read(path)
        except Issue:
            raise
        except OSError:
            raise Issue("无法安全读取该客户端配置。") from None
        if original is not None and contains_sensitive_config(original):
            raise Issue("现有配置可能包含密钥，无法安全创建普通备份；已中止修改。")
        toml = client == "codex"
        try:
            data = clients._parse(original, toml) if original is not None else {}
        except Issue:
            raise
        except (ValueError, TypeError, UnicodeDecodeError, RecursionError):
            raise Issue("无法安全修改该配置，请检查文件格式和权限。") from None
        field = "mcp_servers" if toml else "mcpServers"
        if not isinstance(data, dict) or not isinstance(data.get(field, {}), dict):
            raise Issue("无法安全修改该配置，请检查文件格式和权限。")
        servers = data.setdefault(field, {})
        entry = connector_entry(alias, connector_script=self._connector_script)
        existing = servers.get(alias)
        if existing == entry:
            state = "configured"
        elif existing is not None:
            if not _is_remote_connector_entry(existing, alias):
                raise Issue("同名连接不属于 OneMem 远程连接器，已保留原配置。")
            state = "replace"
        else:
            state = "new"
        for name, value in servers.items():
            if name != alias and _is_remote_connector_entry(value, alias):
                raise Issue("该连接别名已被其他条目使用，请换一个别名。")
        local_present = any(_is_local_onemem_entry(value) for value in servers.values())
        if state != "configured":
            servers[alias] = entry
            try:
                updated = (
                    clients._toml_patch(original or b"", alias, entry)
                    if toml else
                    (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
                )
                check = clients._parse(updated, toml)
            except (ValueError, TypeError, UnicodeEncodeError, RecursionError):
                raise Issue("无法安全修改该配置，请检查文件格式和权限。") from None
            if check != data:
                raise Issue("无法安全修改该配置，请检查文件格式和权限。")
        else:
            updated = original
        return {
            "client": client,
            "label": clients.LABELS[client],
            "alias": alias,
            "path": path,
            "file": _display_path(path),
            "state": state,
            "original": original,
            "updated": updated,
            "entry": entry,
            "backup": original is not None,
            "existing_count": len(servers),
            "local_onemem_present": local_present,
            "digest": clients._fingerprint(path, original, updated),
        }

    @staticmethod
    def _public(plan):
        return {
            "ticket": plan.get("ticket"),
            "client": plan["client"],
            "label": plan["label"],
            "alias": plan["alias"],
            "file": plan["file"],
            "state": plan["state"],
            "name": plan["alias"],
            "backup": plan["backup"],
            "entry": plan["entry"],
            "existing_count": plan["existing_count"],
            "local_onemem_present": plan["local_onemem_present"],
            "affects": {
                "scope": "all_projects",
                "remote_only": True,
                "new_database": False,
                "switches_local_config": False,
                "starts_capture": False,
            },
            "can_apply": plan["state"] != "configured",
        }

    def preview(self, client, alias):
        plan = self._prepare(client, alias)
        if plan["state"] == "configured":
            plan["ticket"] = None
            return self._public(plan)
        ticket = secrets.token_urlsafe(24)
        now = self._clock()
        stored = dict(plan)
        stored["ticket"] = ticket
        stored["expires"] = now + self._ttl
        with self._lock:
            self._plans[ticket] = stored
            self._prune(now)
        return self._public(stored)

    def _prune(self, now):
        for ticket, plan in list(self._plans.items()):
            if plan["expires"] <= now:
                self._plans.pop(ticket, None)

    def commit(self, client, alias, ticket, confirm):
        _validate_client(client)
        alias = _validate_alias(alias)
        if confirm is not True or not isinstance(ticket, str) or not ticket:
            raise ValueError()
        with self._lock:
            now = self._clock()
            self._prune(now)
            plan = self._plans.get(ticket)
            if (
                plan is None
                or plan["client"] != client
                or plan["alias"] != alias
                or plan["expires"] <= now
            ):
                raise Issue("配置预览已过期，请重新核对。")
        current = self._prepare(client, alias)
        if current["state"] == "configured" or current["digest"] != plan["digest"]:
            with self._lock:
                self._plans.pop(ticket, None)
            raise Issue("配置发生变化，请重新预览。")
        path = current["path"]
        try:
            backup = clients._save(path, current["original"], current["updated"])
        except Issue:
            raise
        except OSError:
            raise Issue("无法安全写入配置，原文件已保留。") from None
        with self._lock:
            self._plans.pop(ticket, None)
        return {
            "applied": True,
            "state": plan["state"],
            "client": client,
            "label": clients.LABELS[client],
            "alias": alias,
            "file": current["file"],
            "backup": backup,
            "entry": current["entry"],
        }


__all__ = [
    "ALIAS_RE",
    "RemoteConfigPlanner",
    "connector_entry",
    "connector_script_path",
    "contains_sensitive_config",
]
