"""Inspect release artifacts, then exercise the matching native build in an isolated home."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import struct
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from http.client import HTTPConnection
from urllib.parse import urlsplit

import build


def deb_payload(pkg):
    with pkg.open("rb") as archive:
        assert archive.read(8) == b"!<arch>\n"
        for name in ("debian-binary","control.tar.gz","data.tar.gz"):
            head = archive.read(60)
            assert head[:16].decode().strip().rstrip("/") == name
            size = int(head[48:58])
            data = archive.read(size)
            archive.read(size % 2)
            if name == "debian-binary":
                assert data == b"2.0\n"
            elif name == "control.tar.gz":
                with tarfile.open(fileobj=io.BytesIO(data)) as control:
                    meta = control.extractfile("./control").read()
                    assert b"Architecture: "+(b"arm64" if "-arm64" in pkg.name else b"amd64") in meta
        return io.BytesIO(data)


def pe_arch(image):
    assert image[:2] == b"MZ"
    offset = struct.unpack_from("<I",image,60)[0]
    assert image[offset:offset+4] == b"PE\0\0"
    return struct.unpack_from("<H",image,offset+4)[0]


def unpack(pkg, temp, target):
    temp.mkdir()
    arch = target.split("-")[1]
    if pkg.suffix == ".exe":
        image = pkg.read_bytes()
        assert pe_arch(image) == (0xaa64 if arch=="arm64" else 0x8664)
        end = image.rfind(b"PK\x05\x06")
        assert end>0
        with zipfile.ZipFile(io.BytesIO(image[:end+22])) as archive:
            assert not archive.testzip()
            archive.extractall(temp)
        assert pe_arch((temp/"runtime/python.exe").read_bytes()) == pe_arch(image)
        assert (temp/"runtime/DLLs/_sqlite3.pyd").is_file()
        assert b"--desktop" in (temp/"OneMem.cmd").read_bytes()
        assert (temp/"wizard.py").read_bytes() == (build.HERE/"wizard.py").read_bytes()
        assert not (temp/"runtime/DLLs/_tkinter.pyd").exists()
        assert struct.unpack_from("<H", image, struct.unpack_from("<I",image,60)[0]+24+68)[0] == 2
        return temp
    if pkg.suffix == ".pkg":
        subprocess.run(["pkgutil","--expand-full",str(pkg),str(temp/"package")],check=True)
        root = temp/"package/Payload"
        assert b"--desktop" in (root/"OneMem.command").read_bytes()
        cpu = subprocess.check_output(["lipo","-archs",str(root/"runtime/bin/python3.12")],text=True)
        assert build.ARCH[arch].replace("aarch64","arm64") in cpu.split()
        launcher = root/"OneMem.app/Contents/MacOS/OneMem"
        assert subprocess.check_output(["lipo", "-archs", launcher], text=True).split() == cpu.split()
        subprocess.run(["codesign", "--verify", "--strict", root/"OneMem.app"], check=True)
        return root
    deb = pkg.suffix == ".deb"
    with tarfile.open(fileobj=deb_payload(pkg) if deb else None,name=None if deb else pkg) as archive:
        assert all(not m.name.startswith("/") and ".." not in Path(m.name).parts and
                   (m.isdir() or m.isfile()) for m in archive)
        archive.extractall(temp)
    root = temp/("opt/onemem" if deb else "OneMem")
    image = (root/"runtime/bin/python3.12").read_bytes()
    assert image[:4] == b"\x7fELF"
    assert struct.unpack_from("<H",image,18)[0] == (183 if arch=="arm64" else 62)
    if deb:
        assert b"onemem --desktop" in (temp/"usr/share/applications/io.github.yuyang_lion.OneMem.desktop").read_bytes()
    if deb and sys.platform=="linux":
        subprocess.run(["dpkg-deb","--info",str(pkg)],check=True,stdout=subprocess.DEVNULL)
    return root


def check_modes(cmd, home, env):
    with subprocess.Popen([*cmd, "--desktop", "--no-open"], env=env, cwd=home,
                          stdout=subprocess.PIPE, text=True, encoding="utf-8") as proc:
        try:
            proc.stdout.readline()
            link = urlsplit(proc.stdout.readline().strip())
            assert link.hostname == "127.0.0.1" and link.fragment.startswith("desktop.")
            def post(action, token, data, csrf=""):
                conn = HTTPConnection(link.hostname, link.port, timeout=5)
                try:
                    conn.request("POST", "/api/"+action, json.dumps(data), {
                        "Origin":"http://"+link.netloc, "Authorization":"Bearer "+token,
                        "Content-Type":"application/json", "X-OneMem-CSRF":csrf})
                    reply = conn.getresponse()
                    assert reply.status == 200, (action, reply.status)
                    return json.load(reply)
                finally:
                    conn.close()
            launch = post("launcher", link.fragment, {})
            assert launch["local"]
            for mode in ("read", "write", "read", "exit"):
                launch = post("mode", link.fragment, {"mode":mode}, launch["csrf"])
                if mode != "exit":
                    session = post("session", launch["token"], {})
                    assert session["readonly"] == (mode=="read")
                    assert ("csrf" in session) == (mode=="write")
        finally:
            proc.terminate()


def smoke(pkg, root, home, system_install=False):
    home.mkdir()
    env = {k:v for k,v in os.environ.items() if not k.startswith(("WEKNORA_", "MEMORY_", "PYTHON"))}
    env.update(HOME=str(home),USERPROFILE=str(home),LOCALAPPDATA=str(home/"Local"),
               APPDATA=str(home/"Roaming"),MEMORY_DATA_DIR=str(home/"data"))

    def run(*args, content="", ok=True):
        r = subprocess.run(args, env=env, cwd=home, input=content, text=True, encoding="utf-8",
                           capture_output=True, timeout=100)
        assert (r.returncode==0)==ok, (args,r.stdout,r.stderr)
        return r.stdout

    system = None
    if system_install and pkg.suffix in (".deb", ".pkg"):
        if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
            raise RuntimeError("System installs are only for disposable GitHub-hosted runners")
        if pkg.suffix == ".deb":
            system = ["sudo", "dpkg", "-i", str(pkg)]
            root = Path("/opt/onemem")
        else:
            system = ["sudo", "installer", "-pkg", str(pkg), "-target", "/"]
            root = Path("/Applications/OneMem")
        subprocess.run(system, check=True, timeout=120)
    if pkg.suffix == ".pkg":
        run(root/"OneMem.app/Contents/MacOS/OneMem", "--check-entry")
    if pkg.suffix == ".exe":
        setup = [pkg]
    elif pkg.suffix == ".gz":
        setup = [root/"install.sh"]
    else:
        entry = Path("/usr/bin/onemem") if system and pkg.suffix == ".deb" else root/"onemem"
        setup = [entry,"--setup"]
    if pkg.suffix == ".exe":
        run(pkg, "--wizard-test")
        assert (home/"Roaming/Microsoft/Windows/Start Menu/Programs/OneMem.cmd").exists()
    else:
        run(*setup,"--backend","sqlite")
    path = home/"data/.env"
    original = path.read_bytes()
    assert b"WEKNORA_" not in original
    client = json.loads((home/"data/onemem-client.json").read_text(encoding="utf-8"))["mcpServers"]["onemem"]
    cmd = [client["command"], *client["args"]]
    assert "SQLite backend ready" in run(*cmd,"--check")
    check_modes(cmd, home, env)
    if pkg.suffix == ".pkg":
        assert "Desktop picker PASS" in run(root/"OneMem.app/Contents/MacOS/OneMem", "--self-test")
    if pkg.suffix == ".gz":
        assert b"--desktop" in (home/".local/share/applications/io.github.yuyang_lion.OneMem.desktop").read_bytes()
    def call(tool, args):
        body = {"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":tool,"arguments":args}}
        response = json.loads(run(*cmd,content=json.dumps(body,ensure_ascii=False)+"\n"))
        return json.loads(response["result"]["content"][0]["text"])
    saved = call("memory_upsert",dict(type="project",scope="demo",title="中文示例",content="离线验收记录"))
    assert saved["action"]=="created"
    job = call("memory_queue_generation",dict(scope="demo",task="离线验收"))
    run(*cmd,"--worker-once")
    assert call("memory_generation_status",dict(scope="demo",job_id=job["job_id"]))["status"]=="complete"
    if system:
        subprocess.run(system, check=True, timeout=120)
    run(*setup,"--backend","sqlite")
    if pkg.suffix in (".exe", ".gz"):
        installed = Path(client["command"]).parents[1 if pkg.suffix==".exe" else 2]
        assert any(installed.parent.glob(installed.name + "-previous-*/onemem-package.json"))
    run(*setup,"--backend","weknora",ok=False)
    assert original==path.read_bytes()
    assert call("memory_search",dict(query="离线验收"))["results"][0]["doc_id"]==saved["doc_id"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out",type=Path,default=build.ROOT/"dist/desktop")
    parser.add_argument("--native",action="store_true")
    parser.add_argument("--system-install",action="store_true")
    parser.add_argument("--weknora-env",type=Path,help="Opt into read-only checks against a configured WeKnora")
    args = parser.parse_args()
    if not __debug__ or (args.system_install or args.weknora_env) and not args.native:
        parser.error("Use normal Python with --native for runtime tests")
    cpu = "arm64" if platform.machine().lower() in ("arm64","aarch64") else "x64"
    host = {"darwin":"macos","linux":"linux","win32":"windows"}[sys.platform]+"-"+cpu
    verified = executed = 0
    for line in (args.out/"SHA256SUMS").read_text().splitlines():
        digest,name = line.split("  ")
        pkg = (args.out/name).resolve()
        assert hashlib.sha256(pkg.read_bytes()).hexdigest()==digest
        target = next(t for t in build.TARGETS if t in name)
        with tempfile.TemporaryDirectory() as td:
            root = unpack(pkg, Path(td)/"unpacked",target)
            assert json.loads((root/"onemem-package.json").read_text())["target"]==target
            assert not list(root.rglob(".env")) and not list(root.rglob("*.db"))
            staged = [*build.MODULES]
            for package in build.SOURCE_PACKAGES:
                staged.extend(f"{package}/{relative}" for relative in build.package_files(package))
            for f in staged:
                assert (root/"src"/f).read_bytes()==(build.ROOT/"src"/f).read_bytes()
            assert (root/"launcher.py").read_bytes()==(build.HERE/"launcher.py").read_bytes()
            if args.native and host==target:
                smoke(pkg,root,Path(td)/"测试 用户",args.system_install)
                if args.weknora_env:
                    import live_check
                    cmd = ([root/"runtime/python.exe", "-I", "-B", "-S", "-X", "utf8", root/"launcher.py"]
                           if target.startswith("windows") else [root/"onemem"])
                    live_check.check(cmd,args.weknora_env.resolve())
                executed+=1
            verified+=1
            print("OK",name,flush=True)
    assert verified and (executed or not args.native)
    print(f"{verified} artifacts verified, {executed} tested on {host}")


if __name__=="__main__":
    main()
