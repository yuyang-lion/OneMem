"""Stage the two macOS developer bundles in a new directory. Never install in place."""
from pathlib import Path
import argparse
import plistlib
import shutil
import subprocess

import build


def stage_bundle(name, original, output):
    identifier = "io.github.yuyang-lion.onemem.dev." + name.lower()
    subprocess.run(["codesign", "--verify", "--deep", "--strict", str(original)], check=True)
    old = original / "Contents"
    info = plistlib.loads((old / "Info.plist").read_bytes())
    if info["CFBundleIdentifier"] != identifier or info["CFBundleExecutable"] != "OneMem":
        raise ValueError("Expected a OneMem development bundle")
    new = output / original.name
    contents = new / "Contents"
    resources = contents / "Resources"
    (contents / "MacOS").mkdir(parents=True)
    info.update(CFBundleShortVersionString=build.VERSION, CFBundleVersion=build.VERSION)
    (contents / "Info.plist").write_bytes(plistlib.dumps(info))
    build.stage(resources, "macos-arm64", old / "Resources" / "runtime")
    shutil.copy2(old / "Resources" / "Console.icns", resources)
    (resources / "lab").mkdir()
    for file in ("entry.py", "owner.html", "owner.css", "owner.js"):
        shutil.copy2(build.HERE / "lab" / file, resources / "lab" / file)
    subprocess.run(["xcrun", "clang", "-arch", "arm64", "-mmacosx-version-min=12.0",
                    "-fobjc-arc", "-DONEMEM_DEVELOPMENT_BUNDLE", "-DONEMEM_DESKTOP_LAB",
                    "-framework", "Cocoa", str(build.HERE / "macos.m"),
                    "-o", str(contents / "MacOS" / "OneMem")], check=True)
    subprocess.run(["codesign", "--force", "--sign", "-", str(new)], check=True)
    subprocess.run(["codesign", "--verify", "--deep", "--strict", str(new)], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--templates", type=Path, default=Path.home() / "Desktop")
    args = parser.parse_args()
    args.output.mkdir()
    for backend in ("SQLite", "WeKnora"):
        stage_bundle(backend, args.templates / ("OneMem " + backend + ".app"), args.output)
