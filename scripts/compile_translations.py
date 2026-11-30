#!/usr/bin/env python3
"""Compile locale/<lang>/LC_MESSAGES/django.po into django.mo without gettext.

The deployment host may not have the gettext ``msgfmt`` binary, so this
small pure-Python compiler covers the .po files used by this project
(simple msgid/msgstr pairs, no plurals or contexts). Run from the repo
root after editing a .po file:

    python scripts/compile_translations.py
"""

import struct
import sys
from pathlib import Path


def parse_po(path):
    messages = {}
    msgid = None
    msgstr = None
    section = None

    def decode_escapes(text):
        # .po files store \n, \t, \" and \\ as escapes; the .mo needs the
        # real characters (the header's Content-Type line especially).
        return (
            text.replace("\\\\", "\x00")
            .replace("\\n", "\n")
            .replace("\\t", "\t")
            .replace('\\"', '"')
            .replace("\x00", "\\")
        )

    def flush():
        if msgid is not None and msgstr is not None:
            # Keep the "" header entry: it carries the charset (UTF-8).
            messages[decode_escapes(msgid)] = decode_escapes(msgstr)

    def unquote(text):
        text = text.strip()
        if text.startswith('"') and text.endswith('"'):
            return text[1:-1]
        return text

    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("msgid "):
            flush()
            msgid = unquote(line[6:])
            msgstr = None
            section = "id"
        elif line.startswith("msgstr "):
            msgstr = unquote(line[7:])
            section = "str"
        elif line.startswith('"'):
            value = unquote(line)
            if section == "id":
                msgid += value
            elif section == "str":
                msgstr += value
    flush()
    return messages


def write_mo(messages, path):
    keys = sorted(messages)
    offsets = []
    ids = b""
    strs = b""
    for key in keys:
        # .mo lengths are BYTE lengths, not character counts (Bangla text
        # is multi-byte in UTF-8).
        key_bytes = key.encode("utf-8")
        value_bytes = messages[key].encode("utf-8")
        offsets.append((len(ids), len(key_bytes), len(strs), len(value_bytes)))
        ids += key_bytes + b"\x00"
        strs += value_bytes + b"\x00"
    n = len(keys)
    keystart = 7 * 4 + 16 * n
    valuestart = keystart + len(ids)
    output = struct.pack(
        "Iiiiiii",
        0x950412DE,  # magic
        0,  # revision
        n,
        7 * 4,  # offset of original-strings table
        7 * 4 + 8 * n,  # offset of translation-strings table
        0,  # hash table size
        valuestart + len(strs),  # hash table offset (unused)
    )
    for o1, l1, o2, l2 in offsets:
        output += struct.pack("ii", l1, keystart + o1)
    for o1, l1, o2, l2 in offsets:
        output += struct.pack("ii", l2, valuestart + o2)
    output += ids
    output += strs
    Path(path).write_bytes(output)
    return n


def main():
    root = Path(__file__).resolve().parent.parent
    count = 0
    for po_path in sorted((root / "locale").glob("*/LC_MESSAGES/django.po")):
        messages = parse_po(po_path)
        mo_path = po_path.with_suffix(".mo")
        n = write_mo(messages, mo_path)
        print(f"{po_path.relative_to(root)} -> {mo_path.relative_to(root)} ({n} strings)")
        count += 1
    if count == 0:
        print("No .po files found.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
