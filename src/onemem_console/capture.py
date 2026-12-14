"""Opt-in session discovery and deterministic, user-message-only suggestions."""
from __future__ import annotations

import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import stat

from .clients import LABELS
from .explore import IMPORT_LIMIT, _normalized
from .manage import Issue


def _files(app, scope, client):
    if app.bound:
        raise PermissionError()
    home = Path.home()
    locations = {
        "codex": (Path(os.environ.get("CODEX_HOME") or home/".codex")/"sessions","*/*/*/*.jsonl"),
        "claude": (home/".claude/projects","*/*.jsonl"),
        "workbuddy": (home/".workbuddy/projects","*/*.jsonl"),
        "cursor": (home/".cursor/projects","*/agent-transcripts/*/*.jsonl"),
    }
    if not isinstance(client, str) or client not in locations:
        raise ValueError()
    root, pattern = locations[client]
    if root.is_symlink() or root.parent.is_symlink():
        return
    for path in root.glob(pattern):
        try:
            if path.is_symlink() or path.resolve() != root.resolve()/path.relative_to(root):
                continue
            info = path.stat()
            if not stat.S_ISREG(info.st_mode) or not info.st_size or info.st_nlink != 1:
                continue
            # Stable across appends, scoped to this console and project.
            key = app._signature("session", [client,scope,info.st_dev,info.st_ino],str(path))
            yield path, dict(key=key,size=info.st_size,updated=int(info.st_mtime),client=client)
        except (OSError,RuntimeError):
            continue


def _text(value):
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        value = value.get("parts")
    if not isinstance(value,list):
        return ""
    return "\n".join(p if isinstance(p,str) else p["text"] for p in value
                     if isinstance(p,str) or (isinstance(p,dict) and
                     p.get("type") in ("input_text","output_text","text") and isinstance(p.get("text"),str)))


def _transcript(client, text, identifier):
    messages, events = [], []
    for i,line in enumerate(text.splitlines()):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            raise Issue("对话文件格式不完整，请稍后重试或选择 JSON 导出文件。")
        if not isinstance(row,dict):
            continue
        msg = row.get("message",row)
        if row.get("type") in ("response_item","event_msg"):
            msg = row.get("payload")
        if not isinstance(msg,dict) or row.get("isMeta") or row.get("isSidechain"):
            continue
        event = msg.get("type") in ("user_message","agent_message")
        role = ("user" if msg.get("type")=="user_message" else "assistant") if event else msg.get("role",row.get("type"))
        if role not in ("user","assistant"):
            continue
        content = _text(msg.get("message") if event else msg.get("content")).strip()
        if not content or content.startswith(("<environment_context>", "<permissions instructions>", "# AGENTS.md instructions")):
            continue
        (events if event else messages).append(dict(id=str(i), role=role, content=content,
                  create_time=row.get("timestamp") or msg.get("timestamp"), client=client))
    if not messages and not events:
        raise Issue("未识别到用户或助手的文本消息，请改用标准对话 JSON。")
    return {"id":client+"-"+identifier,"title":LABELS[client]+" · "+identifier[:10],"messages":messages or events}


def records_for(app, args):
    if ("export" in args) == ("sessions" in args):
        raise ValueError()
    if "export" in args:
        payload = args["export"]
        if isinstance(payload,dict) and "transcript" in payload:
            client, raw = payload.get("client"), payload["transcript"]
            if not isinstance(client,str) or client not in LABELS or not isinstance(raw,str):
                raise ValueError()
            payload = [_transcript(client,raw,hashlib.sha256(raw.encode()).hexdigest())]
        return _normalized(payload)
    source = args["sessions"]
    if not isinstance(source,dict) or source.keys() != {"client","keys"}:
        raise ValueError()
    client, keys = source["client"],source["keys"]
    if (not isinstance(keys,list) or not 1<=len(keys)<=20 or not all(isinstance(k,str) for k in keys)
            or len(set(keys)) != len(keys)):
        raise ValueError()
    paths = {info["key"]:p for p,info in _files(app,args["scope"],client) if info["key"] in keys}
    if len(paths) != len(keys):
        raise Issue("会话已变化，请重新选择。")
    conversations, remaining = [], IMPORT_LIMIT
    for key in keys:
        path = paths[key]
        with open(path,"rb",opener=lambda p,f: os.open(p,f | getattr(os,"O_NOFOLLOW",0))) as fp:
            raw = fp.read(remaining+1)
        remaining -= len(raw)
        if remaining<0:
            raise Issue("所选会话超过 16 MiB，请减少选择。")
        identifier = hashlib.sha256(str(path).encode()).hexdigest()
        conversations.append(_transcript(client,raw.decode("utf-8-sig"),identifier))
    return _normalized(conversations)


# Match explicit, affirmative statements. Never run instructions in imported text.
RULES = (
    ("preference",r"^(?:我(?:更)?(?:喜欢|偏好|希望以后)|以后请|请始终|I (?:prefer|like)\b|Always use\b)"),
    ("habit",r"^(?:我(?:习惯|通常|一般)|I (?:usually|always)\b)"),
    ("decision",r"^(?:(?:我们|项目)?(?:已经?|最终)?决定|架构决策|(?:we )?decided\b|decision:)"),
    ("playbook",r"^(?:操作流程|发布流程|部署步骤|runbook:|workflow:)"),
    ("profile",r"^(?:我叫|我的名字是|我的职业是|my name is\b)"),
    ("project",r"^(?:(?:这个|本|当前)?项目.{0,24}(?:使用|采用|依赖|部署在)|(?:our |this )?project uses\b)"),
)
REMEMBER = re.compile(r"^(?:请(?:帮我)?记住|记住|请记录|remember(?: that)?\b)[，,：: ]*",re.I)


def samples(core, records):
    """One filtered user excerpt per selected local conversation, only for preview."""
    first = {}
    for title,_,serialized in records:
        if title in first or core.has_secret(serialized):
            continue
        msg = json.loads(serialized)["message"]
        if msg.get("role") == "user":
            first[title] = " ".join(_text(msg.get("content")).split())[:120]
    return list(first.values())


def _suggest(core, records):
    candidates, seen, blocked = [], set(), 0
    for _,date,serialized in reversed(records):
        msg = json.loads(serialized)["message"]
        author = msg.get("author")
        role = author.get("role") if isinstance(author,dict) else msg.get("role")
        if role != "user":
            continue
        if core.has_secret(serialized):
            blocked += 1
            continue
        client = msg.get("client")
        source = LABELS.get(client,"对话导入") if isinstance(client,str) else "对话导入"
        text = _text(msg.get("content"))
        for line in reversed(re.split(r"[\r\n。！!]+",text)):
            line = line.strip()
            value = REMEMBER.sub("",line).strip()
            if not 4<=len(value)<=400 or "?" in value or "？" in value or core.has_secret(value):
                continue
            kind = next((k for k,pattern in RULES if re.search(pattern,value,re.I)),None)
            if not kind and line == value:
                continue
            key = " ".join(value.casefold().split())
            if key in seen:
                continue
            if len(candidates) >= 60:
                return dict(candidates=candidates[::-1],blocked=blocked,limited=True)
            seen.add(key)
            candidates.append(dict(title=value[:42],type=kind or "project",tags=["对话提取"],
                                   content=value,extracted_from=source,date=date))
    return dict(candidates=candidates[::-1],blocked=blocked,limited=False)


def call(app,action,args):
    if not app.management.writable:
        raise PermissionError()
    if args["scope"] == "global":
        raise Issue("请先选择具体项目。")
    if action=="local_sessions":
        files = sorted((info for _,info in _files(app,args["scope"],args.get("client"))),
                       key=lambda f:f["updated"],reverse=True)
        return {"results":files[:200],"limited":len(files)>200}
    records, _ = records_for(app,args)
    return {"messages":len(records), **_suggest(app.core,records)}
