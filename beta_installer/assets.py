"""Pinned downloads and reproducible preparation of the audio-fixed GSI."""

import hashlib
import json
import lzma
from pathlib import Path
import shutil
import struct
import time
import urllib.request
import zipfile


MIB = 1024**2
GIB = 1024**3
BLOCK = MIB


def digest(path):
    with Path(path).open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def verify(path, record):
    path = Path(path)
    if not path.is_file() or ("bytes" in record and path.stat().st_size != record["bytes"]):
        raise RuntimeError(f"Missing or wrong-size file: {path.name}")
    if digest(path) != record["sha256"]:
        raise RuntimeError(f"SHA-256 mismatch: {path.name}")
    return path


def fetch(record, cache, log, local=None):
    """Use a verified cache, imported file, or exact upstream URL."""
    target = Path(cache) / record["filename"]
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        try:
            return verify(target, record)
        except RuntimeError:
            rejected = target.with_name(target.name + f".invalid-{time.time_ns()}")
            target.rename(rejected)
            log(f"Preserved a corrupt cache file as {rejected.name}; downloading a verified copy.")
    partial = target.with_suffix(target.suffix + ".partial")
    if partial.exists():
        partial.unlink()  # A previous incomplete download, only in our cache.
    try:
        if local:
            verify(local, record)
            shutil.copyfile(local, partial)
        else:
            request = urllib.request.Request(record["url"], headers={"User-Agent": "PortalGSI/0.1"})
            log(f"Downloading {target.name} from its publisher...")
            with urllib.request.urlopen(request, timeout=60) as response, partial.open("xb") as output:
                total = last = 0
                limit = record.get("bytes", 100 * MIB)
                while chunk := response.read(MIB):
                    total += len(chunk)
                    if total > limit:
                        raise RuntimeError("Download exceeded its expected size")
                    output.write(chunk)
                    if total - last >= 64 * MIB:
                        log(f"Downloaded {total // MIB} MiB")
                        last = total
        verify(partial, record)
        partial.replace(target)
        return target
    except Exception:
        if partial.exists():
            partial.unlink()
        raise


def make_delta(original, patched, destination):
    """Record changed MiB ranges from two same-size pinned raw images."""
    if original.stat().st_size != patched.stat().st_size:
        raise ValueError("The source and patched images have different sizes")
    count = 0
    with original.open("rb") as before, patched.open("rb") as after, zipfile.ZipFile(
        destination, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=6
    ) as archive, archive.open("ranges.bin", "w", force_zip64=True) as delta:
        offset = 0
        while old := before.read(BLOCK):
            new = after.read(len(old))
            if old != new:
                delta.write(struct.pack("<QI", offset, len(new)))
                delta.write(new)
                count += 1
            offset += len(old)
    return count


def apply_delta(image, delta, size):
    """Apply bounded, sorted, disjoint ranges without changing image size."""
    if image.stat().st_size != size:
        raise RuntimeError("Raw image size mismatch before patch")
    end = 0
    with zipfile.ZipFile(delta) as archive, archive.open("ranges.bin") as changes, image.open("r+b") as output:
        while header := changes.read(12):
            if len(header) != 12:
                raise RuntimeError("Truncated image patch")
            offset, length = struct.unpack("<QI", header)
            if offset < end or offset % BLOCK or not 0 < length <= BLOCK or offset + length > size:
                raise RuntimeError("Invalid image patch range")
            data = changes.read(length)
            if len(data) != length:
                raise RuntimeError("Truncated image patch payload")
            output.seek(offset)
            output.write(data)
            end = offset + length
    if image.stat().st_size != size:
        raise RuntimeError("Image patch changed the file size")


def prepare_image(bundle, cache, profile, log, local=None):
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    image = cache / "system.audio-fixed.img"
    if image.exists():
        try:
            return verify(image, profile["image"])
        except RuntimeError:
            rejected = image.with_name(image.name + f".invalid-{time.time_ns()}")
            image.rename(rejected)
            log(f"Preserved a corrupt prepared image as {rejected.name}; rebuilding it.")
    if shutil.disk_usage(cache).free < profile["image"]["bytes"] + profile["archive"]["bytes"] + GIB:
        raise RuntimeError("At least 6 GiB free disk space is needed to prepare Android 14")
    archive = fetch(profile["archive"], cache, log, local)
    delta = verify(bundle / "payload" / profile["delta"]["filename"], profile["delta"])
    partial = image.with_suffix(".partial")
    if partial.exists():
        partial.unlink()
    try:
        log("Extracting the pinned Android 14 image...")
        total = 0
        with lzma.open(archive, "rb") as source, partial.open("xb") as output:
            while chunk := source.read(BLOCK):
                total += len(chunk)
                if total > profile["raw"]["bytes"]:
                    raise RuntimeError("Expanded image is larger than expected")
                output.write(chunk)
        verify(partial, profile["raw"])
        log("Applying the verified audio compatibility patch...")
        apply_delta(partial, delta, profile["image"]["bytes"])
        verify(partial, profile["image"])
        partial.replace(image)
        log("Android 14 image verified against the lab-tested SHA-256.")
        return image
    except Exception:
        if partial.exists():
            partial.unlink()
        raise


def load_profile(bundle):
    return json.loads((Path(bundle) / "profile.json").read_text(encoding="utf-8"))
