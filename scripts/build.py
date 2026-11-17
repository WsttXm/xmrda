#!/usr/bin/env python3
"""Fetch, patch and build xmrda's Android arm64 server from official Frida."""

import argparse
import hashlib
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys


ROOT = Path(__file__).resolve().parent.parent
VERSION = "17.16.1"
SOURCE_COMMIT = "39b021c90b0eb83952dd53924e4d2c129ad74312"
NDK_VERSION = "29.0.14206865"
COMPONENTS = ("releng", "subprojects/frida-core", "subprojects/frida-gum")
PATCHES = (
    ("superrepo.patch", ""),
    ("frida-core.patch", "subprojects/frida-core"),
    ("frida-gum.patch", "subprojects/frida-gum"),
)


def run(*args: object, cwd: Path | None = None) -> None:
    command = [str(arg) for arg in args]
    print("+ " + " ".join(command), flush=True)
    subprocess.run(command, cwd=cwd, check=True)


def git(repo: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-C", str(repo), *args], text=True
    ).strip()


def check_source(source: Path) -> None:
    if git(source, "describe", "--tags", "--exact-match", "HEAD") != VERSION:
        raise ValueError(f"Expected official Frida tag {VERSION}")
    if git(source, "rev-parse", "HEAD") != SOURCE_COMMIT:
        raise ValueError("Official Frida commit does not match the pinned version")
    for component in COMPONENTS:
        repo = source / component
        if git(repo, "rev-parse", "--show-toplevel") != str(repo):
            raise ValueError(f"Submodule is not initialized: {component}")
        expected = git(source, "rev-parse", f"HEAD:{component}")
        if git(repo, "rev-parse", "HEAD") != expected:
            raise ValueError(f"Submodule commit mismatch: {component}")


def fetch(source: Path) -> None:
    if source.exists():
        raise ValueError(f"Source directory already exists: {source}")
    source.parent.mkdir(parents=True, exist_ok=True)
    run("git", "clone", "--depth", "1", "--branch", VERSION,
        "https://github.com/frida/frida.git", source)
    run("git", "-C", source, "submodule", "update", "--init", "--recursive",
        "--depth", "1", *COMPONENTS)
    check_source(source)
    run("git", "-C", source, "submodule", "status", "--recursive")
    print(f"Official Frida {VERSION}: {SOURCE_COMMIT}", flush=True)


def apply_patches(source: Path) -> None:
    check_source(source)
    topatch = source / "subprojects/frida-core/src/topatch.py"
    if topatch.exists():
        raise ValueError(f"Postprocessor already exists: {topatch}")
    # Preflight every patch before changing any source file.
    for name, relative in PATCHES:
        repo = source / relative
        if git(repo, "status", "--porcelain"):
            raise ValueError(f"Source repository must be clean: {repo}")
        run("git", "-C", repo, "apply", "--check", ROOT / "patches" / name)
    for name, relative in PATCHES:
        repo = source / relative
        run("git", "-C", repo, "apply", ROOT / "patches" / name)
        run("git", "-C", repo, "diff", "--check")
    shutil.copyfile(ROOT / "scripts/topatch.py", topatch)
    print(f"Applied xmrda patches to official Frida {VERSION}", flush=True)


def build(source: Path, output: Path, jobs: int) -> None:
    check_source(source)
    ndk_value = os.environ.get("ANDROID_NDK_ROOT")
    if not ndk_value:
        raise ValueError("Set ANDROID_NDK_ROOT to Android NDK r29")
    properties = (Path(ndk_value) / "source.properties").read_text()
    revision = re.search(r"^Pkg\.Revision\s*=\s*(\S+)", properties, re.MULTILINE)
    if revision is None or revision.group(1) != NDK_VERSION:
        raise ValueError(f"Android NDK {NDK_VERSION} is required")
    for name, relative in PATCHES:
        run("git", "-C", source / relative, "apply", "--reverse", "--check",
            ROOT / "patches" / name)
    postprocessor = source / "subprojects/frida-core/src/topatch.py"
    if postprocessor.read_bytes() != (ROOT / "scripts/topatch.py").read_bytes():
        raise ValueError("Source postprocessor does not match this project")

    build_dir = source / "build-android-arm64"
    archive_name = f"xmrda-server-{VERSION}-android-arm64.xz"
    output.mkdir(parents=True, exist_ok=True)
    archive = output / archive_name
    sums = output / "SHA256SUMS"
    if archive.exists() or sums.exists():
        raise ValueError(f"Output files already exist: {output}")
    build_dir.mkdir()  # A fresh build avoids stale configure state.
    run(source / "configure", "--host=android-arm64", "--enable-server",
        "--disable-gadget", "--disable-inject", cwd=build_dir)
    run("make", f"-j{jobs}", cwd=build_dir)

    server = build_dir / "subprojects/frida-core/server/xmrda-server"
    with server.open("rb") as stream:
        header = stream.read(20)
    if (len(header) != 20 or header[:6] != b"\x7fELF\x02\x01"
            or struct.unpack_from("<H", header, 18)[0] != 183):
        raise ValueError("Expected an ELF64 little-endian AArch64 server")
    temporary = output / f"{archive_name}.tmp"
    try:
        with temporary.open("xb") as stream:
            subprocess.run(["xz", "-T0", "-c", str(server)], stdout=stream, check=True)
        temporary.rename(archive)
    finally:
        temporary.unlink(missing_ok=True)
    checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
    sums.write_text(f"{checksum}  {archive_name}\n")
    print(f"Built {archive}\nSHA256: {checksum}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("fetch", "patch", "build", "all"))
    parser.add_argument("--source-dir", type=Path, default=ROOT / "frida")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "dist-android")
    parser.add_argument("--jobs", type=int, default=os.cpu_count() or 1)
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    source = args.source_dir.resolve()
    output = args.output_dir.resolve()
    if args.stage in ("fetch", "all"):
        fetch(source)
    if args.stage in ("patch", "all"):
        apply_patches(source)
    if args.stage in ("build", "all"):
        build(source, output, args.jobs)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"xmrda: {error}", file=sys.stderr)
        sys.exit(1)
