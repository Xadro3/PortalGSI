"""Prepare the pinned Portal framework correction for an empty camera list.

This changes one Dalvik branch and the associated checksums in an offline copy.
It does not deploy the framework or change Android's camera hardware support.
"""

import argparse
import hashlib
from pathlib import Path
import struct
import zipfile
import zlib


SOURCE_SHA256 = "9c76780e75ff22c191941766b8d7abad7d6529874953d7afa8ae5d7568172a9b"
DEX_SHA256 = "cd4e02232bbc3d7481e11bc99cb97bad60cd7ea6ee981034045c46a6ee6fcebc"
BRANCH_OFFSET = 0x488DB2
ORIGINAL_CODE = bytes.fromhex("38 00 04 00 12 00 11 00 23 30 75 22")
PATCHED_CODE = bytes.fromhex("29 00 04 00 12 00 11 00 23 30 75 22")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def patch_framework(source, destination):
    original = source.read_bytes()
    if sha256(original) != SOURCE_SHA256:
        raise ValueError("Framework JAR hash does not match the reviewed Portal build")

    with zipfile.ZipFile(source) as jar:
        entry = jar.getinfo("classes.dex")
        dex = bytearray(jar.read(entry))
        central_offset = jar.start_dir

    if sha256(dex) != DEX_SHA256 or entry.compress_type != zipfile.ZIP_STORED:
        raise ValueError("Unexpected framework DEX hash or compression")
    if dex[BRANCH_OFFSET:BRANCH_OFFSET + len(ORIGINAL_CODE)] != ORIGINAL_CODE:
        raise ValueError("Reviewed conditional branch bytes are absent")

    # CameraManagerGlobal.extractCameraIdListLocked() already builds a list of
    # valid IDs. Always use its existing toArray path (including when empty).
    dex[BRANCH_OFFSET:BRANCH_OFFSET + len(PATCHED_CODE)] = PATCHED_CODE
    dex[12:32] = hashlib.sha1(dex[32:]).digest()
    struct.pack_into("<I", dex, 8, zlib.adler32(dex[12:]))
    crc = zlib.crc32(dex)

    # Keep the original ZIP layout, alignment, and every unrelated entry byte.
    # The reviewed DEX member is stored, has no data descriptor, and keeps its size.
    result = bytearray(original)
    local = entry.header_offset
    if result[local:local + 4] != b"PK\x03\x04" or entry.flag_bits != 0:
        raise ValueError("Unexpected ZIP local header or flags")
    name_size, extra_size = struct.unpack_from("<HH", result, local + 26)
    data_offset = local + 30 + name_size + extra_size
    if len(dex) != entry.file_size or data_offset + len(dex) > central_offset:
        raise ValueError("Unexpected ZIP data boundaries")
    if sha256(result[data_offset:data_offset + len(dex)]) != DEX_SHA256:
        raise ValueError("Unexpected stored DEX bytes")
    result[data_offset:data_offset + len(dex)] = dex
    struct.pack_into("<I", result, local + 14, crc)

    cursor = central_offset
    matches = 0
    while result[cursor:cursor + 4] == b"PK\x01\x02":
        name_size, extra_size, comment_size = struct.unpack_from("<HHH", result, cursor + 28)
        name = result[cursor + 46:cursor + 46 + name_size]
        if name == b"classes.dex":
            if struct.unpack_from("<I", result, cursor + 42)[0] != local:
                raise ValueError("ZIP central directory points to an unexpected local member")
            struct.pack_into("<I", result, cursor + 16, crc)
            matches += 1
        cursor += 46 + name_size + extra_size + comment_size
    if matches != 1 or result[cursor:cursor + 4] != b"PK\x05\x06":
        raise ValueError("Unexpected ZIP central-directory layout")

    if len(result) != len(original):
        raise ValueError("Framework JAR size changed")
    with destination.open("xb") as output:
        output.write(result)

    with zipfile.ZipFile(source) as before, zipfile.ZipFile(destination) as after:
        if after.testzip() is not None or before.namelist() != after.namelist():
            raise ValueError("Patched ZIP failed verification")
        for item in before.namelist():
            expected = dex if item == "classes.dex" else before.read(item)
            if after.read(item) != expected:
                raise ValueError(f"Unexpected modified archive member: {item}")
    print(f"Patched framework SHA-256: {sha256(result)}")
    print(f"Patched classes.dex SHA-256: {sha256(dex)}")
    return destination


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    patch_framework(args.source, args.destination)
