"""Build offline, architecture-specific packages from uv-managed standalone CPython."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import tarfile
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
VERSION = re.search(r'^version = "([^"]+)"', (ROOT/"pyproject.toml").read_text(encoding="utf-8"), re.M)[1]
PY_VERSION = "3.12.14"
PY_BUILD = "20260901"
ARCH = {"x64":"x86_64", "arm64":"aarch64"}
TARGETS = [f"{system}-{arch}" for system in ("windows","macos","linux") for arch in ARCH]
MODULES = ("server.py","onemem_connector.py","history_import.py","weknora_receipts.py","migrate_weknora_receipts.py","backup_to_markdown.py")
SOURCE_PACKAGES = {
    "onemem_console": frozenset({".py", ".html", ".js", ".css"}),
    "onemem_connect": frozenset({".py"}),
}
IGNORED_SOURCE_DIRS = frozenset({"__pycache__", ".git", ".pytest_cache", ".mypy_cache"})


def package_files(package):
    """List only allowlisted runtime files from one source package.

    New modules and matching web assets are picked up automatically.  Cache
    directories and AppleDouble metadata are skipped; test stores, dotfiles,
    keys and unknown file types stop the build rather than being bundled.
    """
    if package not in SOURCE_PACKAGES:
        raise ValueError(f"Unknown source package: {package}")
    source = ROOT / "src" / package
    allowed = SOURCE_PACKAGES[package]
    files = []
    for directory, dirnames, filenames in os.walk(source):
        dirnames[:] = sorted(name for name in dirnames
                             if name not in IGNORED_SOURCE_DIRS and not name.startswith("."))
        for filename in sorted(filenames):
            if filename == ".DS_Store" or filename.startswith("._"):
                continue
            path = Path(directory) / filename
            suffix = path.suffix.lower()
            if path.is_symlink() or filename.startswith(".") or suffix not in allowed:
                raise ValueError(f"Refusing unsafe or unexpected package file: {package}/{path.name}")
            files.append(path.relative_to(source).as_posix())
    if not files:
        raise ValueError(f"Source package has no runtime files: {package}")
    return tuple(files)


def copy_source_package(package, destination):
    source = ROOT / "src" / package
    for relative in package_files(package):
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source / relative, target)


def runtime_name(target):
    system, arch = target.split("-")
    abi = "gnu" if system == "linux" else "none"
    return f"cpython-{PY_VERSION}-{system}-{ARCH[arch]}-{abi}"


def copy_runtime(source, dest, windows):
    if (source/"BUILD").read_text().strip() != PY_BUILD:
        raise ValueError(f"Expected CPython {PY_VERSION}+{PY_BUILD} in {source}")
    # Exclude uv's absolute interpreter symlinks, build headers, pip and GUI modules.
    lib = "Lib" if windows else "lib/python3.12"
    shutil.copytree(source/lib, dest/lib, ignore=shutil.ignore_patterns(
        "__pycache__", "*.pyc", "site-packages", "ensurepip", "idlelib", "turtledemo", "tkinter", "_tkinter.*"))
    if windows:
        shutil.copytree(source/"DLLs", dest/"DLLs",
                        ignore=shutil.ignore_patterns("_tkinter.*", "tk86t.dll", "tcl86t.dll"))
        for path in [source/"python.exe", source/"LICENSE.txt", *source.glob("*.dll")]:
            shutil.copy2(path,dest/path.name)
    else:
        (dest/"bin").mkdir()
        shutil.copy2(source/"bin/python3.12",dest/"bin/python3.12")
        for path in (source/"lib").glob("libpython*"):
            if not path.is_symlink():
                shutil.copy2(path,dest/"lib"/path.name)
    shutil.copy2(source/"BUILD",dest/"BUILD")


def script(path, content):
    path.write_bytes(content.encode("utf-8"))
    path.chmod(0o755)


def stage(app, target, runtime):
    windows = target.startswith("windows")
    copy_runtime(runtime,app/"runtime",windows)
    (app/"src").mkdir(parents=True, exist_ok=True)
    for file in MODULES:
        shutil.copy2(ROOT/"src"/file, app/"src"/file)
    for package in SOURCE_PACKAGES:
        copy_source_package(package, app/"src"/package)
    for file in ("launcher.py","START.txt"):
        shutil.copy2(HERE/file,app/file)
    shutil.copy2(ROOT/"LICENSE",app/"LICENSE")
    info = dict(name="OneMem",version=VERSION,target=target,python=PY_VERSION,build=PY_BUILD,
                runtime="https://github.com/astral-sh/python-build-standalone")
    (app/"onemem-package.json").write_text(json.dumps(info,indent=2)+"\n",encoding="utf-8")
    if windows:
        shutil.copy2(HERE/"wizard.py", app/"wizard.py")
        command = '"%~dp0runtime\\python.exe" -I -B -S -X utf8 "%~dp0launcher.py" '
        for name,args in [("onemem-cli.cmd","%*"),("OneMem.cmd","--desktop\r\nif errorlevel 1 pause")]:
            script(app/name, "@echo off\r\nsetlocal DisableDelayedExpansion\r\n"+command+args+"\r\n")
    else:
        script(app/"onemem", '''#!/bin/sh
set -eu
entry=$0
if [ -L "$entry" ]; then entry=$(readlink "$entry"); fi
root=$(CDPATH= cd -P "$(dirname "$entry")" && pwd)
exec "$root/runtime/bin/python3.12" -I -B -S -X utf8 "$root/launcher.py" "$@"
''')
        if target.startswith("macos"):
            script(app/"OneMem.command", '#!/bin/sh\nexec "$(dirname "$0")/onemem" --desktop\n')


def windows_package(app, work, out, arch):
    with zipfile.ZipFile(work/"payload.zip","w",compression=zipfile.ZIP_DEFLATED) as bundle:
        for path in sorted(app.rglob("*")):
            if path.is_file():
                bundle.write(path,path.relative_to(app).as_posix())
    shutil.copy2(HERE/"windows.go",work/"setup.go")
    env = dict(os.environ,GOOS="windows", GOARCH="amd64" if arch=="x64" else "arm64",
               CGO_ENABLED="0",GOTOOLCHAIN="local")
    subprocess.run(["go","build","-ldflags=-H=windowsgui","-trimpath","-buildvcs=false","-o",str(out),"setup.go"],cwd=work,env=env,check=True)


def mac_package(app, out, arch, release):
    bundle = app/"OneMem.app"
    contents = bundle/"Contents"
    (contents/"MacOS").mkdir(parents=True)
    info = dict(CFBundleName="OneMem", CFBundleExecutable="OneMem", CFBundlePackageType="APPL",
                CFBundleIdentifier="io.github.yuyang-lion.onemem.launcher", CFBundleVersion=VERSION,
                CFBundleShortVersionString=VERSION, LSMinimumSystemVersion="11.0", LSUIElement=True)
    (contents/"Info.plist").write_bytes(plistlib.dumps(info))
    cpu = "arm64" if arch == "arm64" else "x86_64"
    subprocess.run(["xcrun","clang","-arch",cpu,"-mmacosx-version-min=11.0","-fobjc-arc",
                    "-framework","Cocoa",str(HERE/"macos.m"),"-o",str(contents/"MacOS/OneMem")],check=True)
    config = app.parent/"components.plist"
    config.write_bytes(plistlib.dumps([dict(RootRelativeBundlePath="OneMem.app",
        BundleIsRelocatable=False, BundleHasStrictIdentifier=True, BundleIsVersionChecked=True,
        BundleOverwriteAction="upgrade")]))
    options = ["--component-plist", str(config)]
    if release:
        identity = os.environ["MAC_APP_IDENTITY"]
        runtime = app/"runtime"
        for item in [*runtime.rglob("*.so"), *runtime.rglob("*.dylib"), runtime/"bin/python3.12", bundle]:
            subprocess.run(["codesign","--force","--timestamp","--options","runtime","--sign",identity,str(item)],check=True)
            subprocess.run(["codesign","--verify","--strict",str(item)],check=True)
        options += ["--sign", os.environ["MAC_INSTALLER_IDENTITY"], "--timestamp"]
    else:
        subprocess.run(["codesign","--force","--sign","-",str(bundle)],check=True)
    subprocess.run(["pkgbuild","--root",str(app),"--install-location","/Applications/OneMem",
                    "--identifier","io.github.yuyang-lion.onemem","--version",VERSION,
                    "--ownership","recommended",*options,str(out)],check=True)
    if release:
        subprocess.run(["xcrun","notarytool","submit",str(out),"--keychain-profile",
                        os.environ["MAC_NOTARY_PROFILE"],"--wait"],check=True)
        subprocess.run(["xcrun","stapler","staple",str(out)],check=True)
        subprocess.run(["xcrun","stapler","validate",str(out)],check=True)
        subprocess.run(["spctl","--assess","--type","install",str(out)],check=True)


def tarball(root, out, prefix):
    def owner(member):
        member.uid = member.gid = 0
        member.uname = member.gname = "root"
        return member
    with tarfile.open(out, "w:gz", compresslevel=5, format=tarfile.GNU_FORMAT) as bundle:
        bundle.add(root,arcname=prefix,filter=owner)


def debian(app, work, out, arch, release):
    # Debian's three-member ar format; no host dpkg or root privileges needed.
    control = work/"control"
    control.mkdir()
    (control/"control").write_text(f"""Package: onemem
Version: {VERSION}{"" if release else "~preview1"}
Section: utils
Priority: optional
Architecture: {arch}
Maintainer: OneMem <bjauto@gmail.com>
Depends: libc6, ca-certificates
Description: OneMem cross-client memory server with local console
 Run onemem --setup once for each user to configure a single backend.
""",encoding="utf-8")
    tarball(control,work/"control.tar.gz",".")
    (work/"debian-binary").write_bytes(b"2.0\n")
    tree = work/"tree"
    (tree/"opt").mkdir(parents=True)
    (tree/"usr/bin").mkdir(parents=True)
    app.rename(tree/"opt/onemem")
    script(tree/"usr/bin/onemem",'#!/bin/sh\nexec /opt/onemem/onemem "$@"\n')
    applications = tree/"usr/share/applications"
    applications.mkdir(parents=True)
    (applications/"io.github.yuyang_lion.OneMem.desktop").write_text(
        '[Desktop Entry]\nType=Application\nName=OneMem\nExec=/usr/bin/onemem --desktop\nTerminal=true\nCategories=Utility;\n',
        encoding="utf-8")
    tarball(tree,work/"data.tar.gz",".")
    with out.open("wb") as package:
        package.write(b"!<arch>\n")
        for name in ("debian-binary","control.tar.gz","data.tar.gz"):
            file = work/name
            size = file.stat().st_size
            package.write(f"{name+'/':<16}{0:<12}{0:<6}{0:<6}{'100644':<8}{size:<10}`\n".encode("ascii"))
            with file.open("rb") as source:
                shutil.copyfileobj(source,package)
            if size%2:
                package.write(b"\n")


def prefix(release):
    return f"OneMem-{VERSION}-" + ("" if release else "preview-")


def build(target, runtimes, out, release=False):
    name = prefix(release) + target
    system, arch = target.split("-")
    print("Building",name,flush=True)
    with tempfile.TemporaryDirectory(dir=out) as temp:
        work = Path(temp)
        app = work/"OneMem"
        stage(app,target,runtimes/runtime_name(target))
        if system == "windows":
            exe = work/(name+"-Setup.exe")
            windows_package(app,work,exe,arch)
            if release:
                subprocess.run(["pwsh","-NoProfile","-File",str(HERE/"sign.ps1"),str(exe)],check=True)
        elif system == "macos":
            mac_package(app,work/(name+".pkg"),arch,release)
        else:
            install = app/"install.sh"
            script(install,'#!/bin/sh\nexec "$(dirname "$0")/onemem" --install-user "$@"\n')
            tarball(app,work/(name+".tar.gz"),"OneMem")
            install.unlink()
            debian(app,work,work/(name+".deb"),"amd64" if arch=="x64" else arch,release)
        for file in work.glob(name+"*"):
            file.replace(out/file.name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=TARGETS, action="append")
    parser.add_argument("--out", type=Path, default=ROOT/"dist/desktop")
    parser.add_argument("--runtimes",type=Path,default=ROOT/"build/runtimes")
    parser.add_argument("--fetch-only",action="store_true")
    parser.add_argument("--fetch",action="store_true",help="Download pinned CPython runtimes using uv")
    parser.add_argument("--release", action="store_true", help="Produce signed release artifacts in a clean output directory")
    args = parser.parse_args()
    if args.release and args.out.exists() and any(args.out.iterdir()):
        parser.error("Release output directory must be empty")
    targets = args.target or TARGETS
    out, runtimes = args.out.resolve(),args.runtimes.resolve()
    if f'VERSION = "{VERSION}"' not in (ROOT/"src/server.py").read_text(encoding="utf-8"):
        parser.error("Version mismatch")
    out.mkdir(parents=True,exist_ok=True)
    if args.fetch or args.fetch_only:
        subprocess.run(["uv","python","install","--no-bin","--no-registry","--install-dir",str(runtimes),
                        *(runtime_name(t) for t in targets)],check=True)
    if args.fetch_only:
        return
    for target in targets:
        build(target,runtimes,out,args.release)
    lines = []
    for file in sorted(out.glob(prefix(args.release)+"*")):
        if file.is_file():
            lines.append(hashlib.sha256(file.read_bytes()).hexdigest()+"  "+file.name+"\n")
    (out/"SHA256SUMS").write_bytes("".join(lines).encode("ascii"))
    print("Packages:",out)


if __name__=="__main__":
    main()
