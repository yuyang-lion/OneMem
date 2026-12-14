"""Offline, per-user setup and entry point for the packaged OneMem server."""
from __future__ import annotations

import argparse
from contextlib import closing
import getpass
import json
import os
from pathlib import Path
import secrets
import shutil
import sys
import tempfile
import urllib.parse

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))
import server

WINDOWS = os.name == "nt"
PYTHON = Path("runtime/python.exe" if WINDOWS else "runtime/bin/python3.12")
FLAGS = ["-I", "-B", "-S", "-X", "utf8"]
MARKER = "onemem-package.json"


def destination():
    if WINDOWS:
        return Path(os.environ["LOCALAPPDATA"]) / "Programs" / "OneMem"
    return Path.home() / ".local" / "share" / "onemem"


def settings_path():
    return server._data_directory() / ".env"


def new_config(backend, fields=None):
    if not backend:
        print("首次安装，请选择一种存储方案。")
        print("  1. SQLite  本机存储，离线可用")
        print("  2. WeKnora  连接已有的知识库")
        choice = input("输入 1 或 2，回车选择 SQLite > ").strip() or "1"
        if choice not in ("1", "2"):
            raise ValueError("请选择 1 或 2。")
        backend = "sqlite" if choice == "1" else "weknora"
    cfg = {"MEMORY_BACKEND": backend, "MEMORY_MCP_LANG":"zh",
           "MEMORY_MCP_HOST":"127.0.0.1", "MEMORY_MCP_TOKEN":"mmcp_" + secrets.token_urlsafe(32)}
    if backend == "sqlite":
        import sqlite3
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("SELECT 1")
    else:
        base = (fields["URL"] if fields is not None else input("WeKnora API 地址 > ")).strip().rstrip("/")
        url = urllib.parse.urlsplit(base)
        if (url.scheme not in ("http", "https") or not url.hostname or url.username is not None
                or url.query or url.fragment or any(c.isspace() for c in base)):
            raise ValueError("请填写完整的 HTTP(S) 服务地址，不含账号、参数或片段。")
        if url.scheme == "http" and url.hostname not in ("127.0.0.1","::1","localhost"):
            print("提示：远程 HTTP 会明文传输凭据与内容，建议使用 HTTPS。")
        cfg["WEKNORA_BASE_URL"] = base
        key = fields["KEY"] if fields is not None else getpass.getpass("API Key（输入不回显）> ")
        cfg["WEKNORA_API_KEY"] = key.strip()
        ids = set()
        for name, label in [("KB_ID","活跃库"),("ARCHIVE_KB_ID","归档库（选填）"),("HISTORY_KB_ID","历史库（选填）")]:
            value = (fields[name] if fields is not None else input(label+" ID > ")).strip()
            if value:
                if value in ids or any(c.isspace() or c in "/?#" for c in value):
                    raise ValueError("各知识库需使用不同的有效 ID。")
                ids.add(value)
                cfg["WEKNORA_"+name] = value
    if server.validate_config(cfg) or any("\n" in v or "\r" in v for v in cfg.values()):
        raise ValueError("配置不完整，请检查必填项。")
    return cfg


def prepare_settings(backend, fields=None):
    path = settings_path()
    if path.is_file():
        cfg = server.load_config(path)
        if server.validate_config(cfg):
            raise ValueError(f"请先检查已有配置 {path}。")
        chosen = "sqlite" if server.uses_sqlite(cfg) else "weknora"
        if backend and backend != chosen:
            raise ValueError(f"已有配置使用 {chosen}，已保留原配置。")
        print(f"沿用已有 {chosen} 配置。")
        return None
    cfg = new_config(backend, fields)
    if os.environ.get("MEMORY_BACKEND") and server.uses_sqlite(os.environ) != server.uses_sqlite(cfg):
        raise ValueError("环境变量 MEMORY_BACKEND 与所选方案冲突。")
    return cfg


def save_settings(root, cfg):
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if cfg:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            for key, value in cfg.items():
                out.write(f"{key}={value}\n")
    client = {"mcpServers":{"onemem":{"command":str(root / PYTHON),
              "args":[*FLAGS, str(root / "launcher.py"), "--env-file", str(path)]}}}
    snippet = path.parent / "onemem-client.json"
    server._write_json_snapshot(snippet, client)
    print(f"OneMem {server.VERSION} 已就绪。\n程序目录  {root}\n用户配置  {path}\nMCP 客户端配置示例  {snippet}")
    if not WINDOWS:
        print(f'打开管理页  "{root / "onemem"}" --desktop')


def linux_entry(executable):
    # Desktop Entry Exec quoting is not shell quoting.
    path = str(executable).replace("%", "%%")
    for char in ('\\', '"', '`', '$'):
        path = path.replace(char, '\\\\' + char)
    return ('[Desktop Entry]\nType=Application\nName=OneMem\n'
            f'Exec="{path}" --desktop\nTerminal=true\nCategories=Utility;\n')


def install_user(root, target):
    if root == target.resolve() or root.is_relative_to(target.resolve()):
        raise ValueError("请从单独解压的安装目录执行升级。")
    if target.is_symlink() or (target.exists() and not (target / MARKER).is_file()):
        raise ValueError(f"目标位置已有其他文件，已停止安装。{target}")
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        stage = Path(tmp)/"app"
        shutil.copytree(root, stage, symlinks=True)
        previous = target.with_name(target.name + "-previous-" + secrets.token_hex(4))
        if target.exists():
            target.rename(previous)
        try:
            stage.rename(target)
        except OSError:
            if previous.exists():
                previous.rename(target)
            raise
        if previous.exists():
            print(f"旧程序已保留在 {previous}")
    if WINDOWS and os.environ.get("APPDATA"):
        folder = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "OneMem.cmd").write_bytes(
            b'@echo off\r\n"%LOCALAPPDATA%\\Programs\\OneMem\\OneMem.cmd"\r\n')
    elif not WINDOWS:
        link = Path.home() / ".local/bin/onemem"
        link.parent.mkdir(parents=True, exist_ok=True)
        if not os.path.lexists(link):
            link.symlink_to(target/"onemem")
        elif link.resolve() != target/"onemem":
            print(f"保留已有的 {link}。请使用完整路径。")

        if sys.platform.startswith("linux"):
            entry = Path.home()/".local/share/applications/io.github.yuyang_lion.OneMem.desktop"
            entry.parent.mkdir(parents=True, exist_ok=True)
            if not os.path.lexists(entry):
                with entry.open("x", encoding="utf-8") as out:
                    out.write(linux_entry(target/"onemem"))


def setup(args):
    parser = argparse.ArgumentParser(prog="OneMem")
    parser.add_argument("--backend", choices=("sqlite","weknora"))
    options = parser.parse_args(args[1:])
    return configure(args[0] == "--install-user", options.backend)


def configure(install, backend, fields=None):
    cfg = prepare_settings(backend, fields)
    root = ROOT
    if install:
        root = destination()
        install_user(ROOT, root)
    save_settings(root, cfg)
    return 0


def main(args):
    if WINDOWS and args in (["--wizard"], ["--wizard-test"]):
        sys.path.insert(0, str(ROOT))
        from wizard import show
        return show(sys.modules[__name__], test=args == ["--wizard-test"])
    if args and args[0] in ("--setup", "--install-user"):
        return setup(args)
    if args == ["--desktop"] and not settings_path().is_file():
        setup(["--setup"])
    if args == ["--menu"]:
        if not settings_path().exists():
            setup(["--setup"])
        print("1. 只读管理页    2. 可写管理页    3. 检查当前方案    4. 查看配置路径")
        choice = input("选择功能，回车打开只读管理页 > ").strip() or "1"
        if choice == "4":
            return setup(["--setup"])
        if choice not in ("1","2","3"):
            raise ValueError("无效选项。")
        args = {"1":["--console","--port","0"], "2":["--console-write","--port","0"], "3":["--check"]}[choice]
    # Never pick up an unrelated .env from the client's working directory.
    if not any(a.split("=")[0] in ("--env-file","--project-config","--version","--help","-h","--generate-token") for a in args):
        if not settings_path().is_file():
            raise ValueError("请先运行 OneMem 的初始化向导 --setup。")
        args = ["--env-file", str(settings_path()), *args]
    return server.main(args)


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except (ValueError, OSError, EOFError, KeyboardInterrupt) as exc:
        print(f"OneMem 未完成操作。{exc}", file=sys.stderr)
        raise SystemExit(1)
