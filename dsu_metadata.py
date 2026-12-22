"""Validate Android 10 DSU standalone LP metadata and build read-only hash commands.

The DSU writer may bypass the encrypted host filesystem; the native extent map,
not a normal backing-file read, identifies the plaintext guest system bytes.
This module never creates device mappings or writes to any device.
"""
import hashlib
import math
import re
import struct


def parse_metadata(data):
    if len(data) < 4096 + 128 or len(data) > 2 * 1024**2:
        raise ValueError("Unexpected DSU metadata file size")
    magic, geometry_size = struct.unpack_from("<II", data)
    if magic != 0x616c4467 or geometry_size != 52:
        raise ValueError("Unsupported DSU metadata geometry")
    geometry = bytearray(data[:geometry_size])
    geometry[8:40] = bytes(32)
    if hashlib.sha256(geometry).digest() != data[8:40]:
        raise ValueError("DSU geometry checksum mismatch")
    maximum, slots, block_size = struct.unpack_from("<III", data, 40)
    if not 4096 <= maximum <= 1024**2 or not 1 <= slots <= 4 or block_size != 4096:
        raise ValueError("Unsupported DSU geometry dimensions")
    base = 4096
    magic, major, minor, header_size = struct.unpack_from("<IHHI", data, base)
    if (magic, major, minor, header_size) != (0x414c5030, 10, 0, 128):
        raise ValueError("Unsupported DSU LP metadata version")
    header = bytearray(data[base:base + header_size])
    header[12:44] = bytes(32)
    if hashlib.sha256(header).digest() != data[base + 12:base + 44]:
        raise ValueError("DSU metadata header checksum mismatch")
    table_size = struct.unpack_from("<I", data, base + 44)[0]
    if header_size + table_size > maximum or len(data) != base + header_size + table_size:
        raise ValueError("DSU metadata tables outside file")
    tables = data[base + header_size:]
    if hashlib.sha256(tables).digest() != data[base + 48:base + 80]:
        raise ValueError("DSU metadata table checksum mismatch")
    descriptors = {}
    spans = []
    for name, offset, expected_size in (("partitions", 80, 52), ("extents", 92, 24),
                                       ("groups", 104, 48), ("devices", 116, 64)):
        start, count, entry_size = struct.unpack_from("<III", data, base + offset)
        end = start + count * entry_size
        if entry_size != expected_size or not 0 < count <= 4096 or end > len(tables):
            raise ValueError("Invalid DSU table descriptor: " + name)
        descriptors[name] = (start, count, entry_size)
        spans.append((start, end))
    spans.sort()
    if any(a[1] > b[0] for a, b in zip(spans, spans[1:])):
        raise ValueError("Overlapping DSU metadata tables")

    def name_of(raw):
        name = raw.split(b"\0", 1)[0].decode("ascii")
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", name):
            raise ValueError("Unsafe DSU partition/device name")
        return name

    device_offset, device_count, device_entry_size = descriptors["devices"]
    if device_count != 1:
        raise ValueError("This Portal DSU verifier expects one userdata backing device")
    first, alignment, alignment_offset, size, raw_name, flags = struct.unpack_from("<QIIQ36sI", tables, device_offset)
    device_name = name_of(raw_name)
    if device_name != "userdata" or size <= 0 or first * 512 >= size:
        raise ValueError("Unexpected DSU backing device")
    device = dict(name=device_name, bytes=size, first_sector=first)
    partition_offset, partition_count, partition_entry_size = descriptors["partitions"]
    extent_offset, extent_count, extent_entry_size = descriptors["extents"]
    groups = descriptors["groups"][1]
    partitions = {}
    used_extents = set()
    physical_spans = []
    for index in range(partition_count):
        raw_name, attributes, first_extent, count, group = struct.unpack_from("<36s4I", tables, partition_offset + index * partition_entry_size)
        name = name_of(raw_name)
        if name in partitions or group >= groups or count <= 0 or first_extent + count > extent_count:
            raise ValueError("Invalid DSU partition table")
        extents = []
        for extent_index in range(first_extent, first_extent + count):
            if extent_index in used_extents:
                raise ValueError("Repeated DSU extent index")
            used_extents.add(extent_index)
            sectors, kind, offset, source = struct.unpack_from("<QIQI", tables, extent_offset + extent_index * extent_entry_size)
            if kind != 0 or source != 0 or not 0 < sectors or offset < first or (offset + sectors) * 512 > size:
                raise ValueError("DSU extent outside backing device or unsupported mapping")
            extents.append(dict(sectors=sectors, physical_sector=offset, source=source))
            physical_spans.append((offset, offset + sectors))
        partitions[name] = dict(bytes=sum(e["sectors"] for e in extents) * 512, extents=extents)
    physical_spans.sort()
    if any(a[1] > b[0] for a, b in zip(physical_spans, physical_spans[1:])):
        raise ValueError("Overlapping DSU physical extents")
    if set(partitions) != {"system_gsi", "userdata_gsi"} or len(used_extents) != extent_count:
        raise ValueError("Unexpected or unreferenced DSU partitions/extents")
    return dict(devices=[device], partitions=partitions, geometry_and_table_checksums_valid=True,
                metadata_sha256=hashlib.sha256(data).hexdigest())


def raw_hash_command(layout, name):
    if name != "system_gsi" or layout["devices"][0]["name"] != "userdata":
        raise ValueError("Only the known guest system mapping can be hashed")
    rows = []
    for extent in layout["partitions"][name]["extents"]:
        if extent["source"] != 0:
            raise ValueError("Unexpected guest backing device index")
        offset = extent["physical_sector"] * 512
        length = extent["sectors"] * 512
        block = math.gcd(math.gcd(offset, length), 1024**2)
        rows.append(f"{offset // block} {length // block} {block}")
    command = '''set -o pipefail
{
while read portal_skip portal_count portal_bs; do
 dd if=/dev/block/by-name/userdata bs="$portal_bs" skip="$portal_skip" count="$portal_count" 2>/dev/null || exit 1
done <<'PORTAL_EXTENTS'
''' + "\n".join(rows) + '''\nPORTAL_EXTENTS
} | sha256sum'''
    if len(command.encode()) > 40000:
        raise ValueError("Too many extents for one bounded ADB verification command")
    return command
