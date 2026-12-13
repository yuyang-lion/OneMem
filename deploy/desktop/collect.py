"""Collect only the eight verified artifacts from this version's native jobs."""
from pathlib import Path
import hashlib
import shutil
import sys
import build


def collect(source, output, tag):
    if tag != "v" + build.VERSION:
        raise ValueError("Tag does not match the package version")
    checks = {}
    for target in build.TARGETS:
        folder = source / ("OneMem-" + target)
        suffixes = {"macos": [".pkg"], "windows": ["-Setup.exe"], "linux": [".deb", ".tar.gz"]}
        expected = {build.prefix(True) + target + suffix for suffix in suffixes[target.split("-")[0]]}
        manifest = (folder/"SHA256SUMS").read_text(encoding="ascii").splitlines()
        if len(manifest) != len(expected):
            raise ValueError("Unexpected artifact count for " + target)
        for line in manifest:
            digest, name = line.split("  ")
            if name not in expected or name in checks:
                raise ValueError("Unexpected or duplicate artifact")
            file = folder/name
            if file.is_symlink() or not file.stat().st_size or hashlib.sha256(file.read_bytes()).hexdigest() != digest:
                raise ValueError("Invalid artifact " + name)
            checks[name] = (digest, file)
    output.mkdir()
    for name, (_, file) in checks.items():
        shutil.copyfile(file, output/name)
    (output/"SHA256SUMS").write_bytes("".join(
        f"{checks[name][0]}  {name}\n" for name in sorted(checks)).encode("ascii"))


if __name__ == "__main__":
    collect(Path("incoming"), Path("release"), sys.argv[1])
