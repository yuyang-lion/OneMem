"""Local project directory. Display names never replace the scope in stored records."""
from __future__ import annotations

import json
import time
import unicodedata

from .manage import Issue

READ = {"projects": {"scope"}}
WRITE = {"project_change": {"scope", "operation", "name", "version", "confirm"}}
SPECIAL = ("", "global")
RESERVED = ("global", "全局记忆", "全部范围")


def _key(value):
    return unicodedata.normalize("NFKC", value).strip().casefold()


def _name(core, value):
    name = core._project_scope(value)
    if (_key(name) in RESERVED or not _key(name) or "|" in _key(name)
            or any(unicodedata.category(c) in ("Cc","Cs") for c in name)):
        raise Issue("请换一个项目名称，不能使用保留名称或特殊分隔符。")
    if core.has_secret(name):
        raise Issue("项目名称中可能包含凭据，请检查。")
    return name


def _path(app):
    core = app.core
    db = core._sqlite_database_path(app.cfg).resolve() if app.local else None
    target = core._project_catalog_target(app.cfg, "", db)
    return core._data_directory() / "console-projects" / (target + ".json")


def _read(app):
    path = _path(app)
    try:
        if path.is_symlink():
            raise ValueError()
        data = app.core._read_generation_job(path)
        if data is None and not path.exists():
            return {"entries": {}, "recent": []}
        if (not isinstance(data, dict) or not isinstance(data.get("entries"), dict)
                or not isinstance(data.get("recent"), list)
                or not all(isinstance(scope, str) for scope in data["recent"])):
            raise ValueError()
        for scope, item in data["entries"].items():
            if (not isinstance(item, dict) or not isinstance(item.get("name"), str)
                    or not isinstance(item.get("removed"), bool) or scope in SPECIAL):
                raise ValueError()
        return data
    except (OSError, ValueError, RecursionError):
        raise Issue("项目目录不可读，已保留原文件。请检查本机目录权限与内容。")


def initial(app, explicit):
    if app.bound:
        return {}
    try:
        data = _read(app)
    except Issue as error:
        return {"project_warning":str(error)}
    saved = data["recent"]
    scope = app.initial if explicit or not saved else saved[0]
    return {"scope":scope, "project_names":{s:v["name"] for s,v in data["entries"].items()
                                           if v["name"] != s}}


def _sqlite(core, cfg, active):
    # Stream only the Markdown header and verify it with the same parser as the catalog.
    with core._sqlite_memory_snapshot(core._sqlite_database_path(cfg), 5) as db:
        if db is None:
            return
        tables = [("docs","active" if active else "history")]
        if active and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='memory_archive'").fetchone():
            tables.append(("memory_archive","archive"))
        for table,kind in tables:
            # Large tags can extend beyond the normal prefix. Fetch those records
            # in full so an unusually long metadata block never hides a project.
            query = ("SELECT title, CASE WHEN instr(substr(content,length(title)+5,1024),"
                     "char(10)||char(10))>0 THEN substr(content,1,length(title)+1028) "
                     "ELSE content END AS content FROM " + table)
            for row in db.execute(query):
                yield kind, row


def _remote(core, cfg, kind, deadline):
    backend = core.WeKnoraBackend(cfg,read_deadline=deadline)
    page, size = 1, core.CATALOG_LIMIT
    seen = set()
    while True:
        docs,total = backend._knowledge_page(page,size)
        for doc in docs:
            if doc["id"] in seen:
                raise RuntimeError("Catalog changed")
            seen.add(doc["id"])
            if kind == "archive":
                if not (doc.get("title") or "").startswith(core.ARCHIVE_PREFIX+" "):
                    continue
                outer = core._review_document(backend,doc)
                if not outer:
                    continue
                try:
                    row = json.loads(outer["content"])
                except ValueError:
                    continue
                if (not isinstance(row,dict) or not isinstance(row.get("title"),str)
                        or not isinstance(row.get("content"),str)
                        or not outer["title"].endswith(" "+row["title"])):
                    continue
            else:
                row = core._review_document(backend,doc)
            if row:
                yield kind, row
        if (page*size>=total if total is not None else len(docs)<size):
            return
        page += 1


def _inventory(app):
    core = app.core
    sources = [("active",app.cfg)]
    if not app.local and app.management.archive:
        sources.append(("archive",{**app.cfg,"WEKNORA_KB_ID":app.cfg["WEKNORA_ARCHIVE_KB_ID"]}))
    try:
        sources.append(("history",core._history_config(app.cfg)))
    except ValueError:
        pass
    counts = {}
    partial = False
    deadline = time.monotonic()+12
    for kind, cfg in sources:
        try:
            records = _sqlite(core,cfg,kind=="active") if app.local else _remote(core,cfg,kind,deadline)
            for bucket,doc in records:
                identity = core._identity(doc)
                if not identity or identity[1] in SPECIAL:
                    continue
                scope = identity[1]
                if len(scope)>128 or core.has_secret(scope):
                    continue
                stats = counts.setdefault(scope,dict(active=0,archive=0,history=0))
                stats[bucket] += 1
        except (OSError,RuntimeError,ValueError):
            partial = True
    return counts,partial


def _directory(app, data, counts):
    entries = data["entries"]
    scopes = set(entries) | counts.keys()
    if app.initial not in SPECIAL and app.explicit:
        scopes.add(app.initial)
    recent = {s:i for i,s in enumerate(data["recent"])}
    rows = []
    for scope in scopes:
        item = entries.get(scope, {"name":scope,"removed":False})
        stats = counts.get(scope,dict(active=0,archive=0,history=0))
        version = app._signature("project", [scope,item,stats], "")
        rows.append(dict(scope=scope,version=version,**item,**stats))
    return sorted(rows,key=lambda r:(recent.get(r["scope"],len(recent)),_key(r["name"]),r["scope"]))


def _remember(data, scope):
    data["recent"] = [scope] + [s for s in data["recent"] if s != scope][:99]


def call(app, action, args):
    if app.bound:
        raise PermissionError()
    if action=="projects":
        counts,partial = _inventory(app)
        # Selecting an existing item must not double as an unchecked create.
        app.discovered_scopes = frozenset(counts)
        return {"results":_directory(app,_read(app),counts),"partial":partial}
    if not app.management.writable:
        raise PermissionError()
    op, scope = args.get("operation"),args["scope"]
    fields = {"select":set(),"create":{"name"},"rename":{"name","version"},
              "remove":{"version","confirm"},"restore":{"version"}}
    if not isinstance(op,str) or op not in fields or args.keys()-{"scope","operation"}!=fields[op]:
        raise ValueError()
    if op in ("rename","remove","restore") and scope in SPECIAL:
        raise ValueError()
    if op == "remove" and args["confirm"] is not True:
        raise ValueError()
    if op != "select":
        counts,partial = _inventory(app)
        if partial:
            raise Issue("项目目录读取不完整，无法核对重名或记录数量，请稍后重试。")
    path = _path(app)
    with app.core._generation_lock(path):
        data = _read(app)
        entries = data["entries"]
        if op=="select":
            if entries.get(scope,{}).get("removed"):
                raise Issue("项目已移除，请先恢复。")
            if scope not in SPECIAL:
                if (scope not in entries and scope not in app.discovered_scopes
                        and not (app.explicit and scope==app.initial)):
                    raise Issue("项目不存在，请重新打开列表或新建项目。")
                entries.setdefault(scope, {"name":scope,"removed":False})
            _remember(data,scope)
        else:
            rows = _directory(app,data,counts)
            if op!="create":
                row = next((r for r in rows if r["scope"]==scope),None)
                if not row or row["version"]!=args["version"] or row["removed"]!=(op=="restore"):
                    raise Issue("项目或记录数量已变化，请重新打开列表核对。")
            if op in ("create","rename"):
                name = _name(app.core,args["name"])
                for r in rows:
                    if op=="rename" and r["scope"]==scope:
                        continue
                    if _key(name) in (_key(r["scope"]),_key(r["name"])):
                        raise Issue("该项目已移除，请在列表中恢复。" if r["removed"] else "项目名称已存在，请直接选择。")
                if op=="create":
                    scope = name
                    _remember(data,scope)
                entries[scope] = {"name":name,"removed":False}
            elif op=="remove":
                if scope in counts:
                    entries[scope] = {"name":row["name"],"removed":True}
                else:
                    entries.pop(scope,None)
                data["recent"] = [s for s in data["recent"] if s != scope]
            else:
                entries[scope]["removed"] = False
                _remember(data,scope)
        app.core._write_json_snapshot(path,data)
        if op=="remove":
            app.discovered_scopes = app.discovered_scopes - {scope}
        if op=="remove" and scope==app.initial:
            app.explicit = False
            app.initial = "" if app.local else "global"
    return {"scope":scope,"name":entries.get(scope,{}).get("name",scope)}
