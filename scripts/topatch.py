#!/usr/bin/env python3
"""Rewrite ELF metadata and selected fixed-length strings after linking."""

import argparse
from pathlib import Path

import lief


RODATA_STRINGS = (
    b"FridaScriptEngine",
    b"GLib-GIO",
    b"GDBusProxy",
    b"GumScript",
)
BYTE_REPLACEMENTS = (
    (b"gum-js-loop", b"xmrda-js-lp"),
    (b"gmain", b"xmain"),
    (b"gdbus", b"xdbus"),
)
PRESERVED_SYMBOLS = frozenset({
    "_frida_compiler_backend_build",
    "_frida_compiler_backend_watch",
    "_frida_compiler_backend_watch_session_dispose",
})


def rename(name: str) -> str:
    return name.replace("frida", "xmrda").replace("FRIDA", "XMRDA")


def patch(path: Path) -> None:
    binary = lief.ELF.parse(str(path))
    if binary is None:
        raise ValueError(f"Not a supported ELF file: {path}")

    symbol_count = 0
    for symbol in binary.symbols:
        # compiler.vala resolves these plugin ABI entrypoints by their exact names.
        if symbol.name in PRESERVED_SYMBOLS:
            continue
        replacement = "main" if symbol.name == "frida_agent_main" else rename(symbol.name)
        if replacement != symbol.name:
            symbol.name = replacement
            symbol_count += 1

    # SONAME lives in .dynstr. Update it through ELF metadata before rebuilding the file.
    for entry in binary.dynamic_entries:
        if isinstance(entry, lief.ELF.DynamicSharedObject):
            original = entry.name
            entry.name = rename(original)
            if entry.name != original:
                print(f"[xmrda] SONAME: {original} -> {entry.name}", flush=True)

    section = binary.get_section(".rodata")
    rodata_count = 0
    if section is not None:
        content = bytes(section.content)
        for original in RODATA_STRINGS:
            count = content.count(original)
            content = content.replace(original, original[::-1])
            rodata_count += count
        section.content = list(content)

    binary.write(str(path))

    # Only equal-length replacements are permitted on the serialized ELF.
    data = path.read_bytes()
    byte_count = 0
    for original, replacement in BYTE_REPLACEMENTS:
        if len(original) != len(replacement):
            raise ValueError(f"Unequal raw replacement: {original!r} -> {replacement!r}")
        byte_count += data.count(original)
        data = data.replace(original, replacement)
    path.write_bytes(data)
    if lief.ELF.parse(str(path)) is None:
        raise ValueError(f"ELF became unreadable after patching: {path}")
    print(f"[xmrda] {path.name}: {symbol_count} symbols, "
          f"{rodata_count} rodata strings, {byte_count} fixed-length strings", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    args = parser.parse_args()
    patch(args.binary)


if __name__ == "__main__":
    main()
