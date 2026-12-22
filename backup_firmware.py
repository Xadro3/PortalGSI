"""Verified local backup transfer utilities."""
import hashlib
import json
from pathlib import Path
import shlex
import socket
import time

import portal_adb_read as adb



def file_hash(path):
    with Path(path).open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def save_json(path, data):
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def stream(serial, command, target, size, progress=None):
    """Write exclusively to .partial; caller must verify before publishing."""
    partial = target.with_suffix(target.suffix + ".partial")
    if partial.exists():
        raise RuntimeError(f"Incomplete previous copy exists; inspect/rename it first: {partial}")
    started = last_update = time.monotonic()
    total = 0
    digest = hashlib.sha256()
    with socket.create_connection(("127.0.0.1", 5037), timeout=60) as sock:
        adb._request(sock, f"host:transport:{serial}")
        adb._request(sock, "exec:su -c " + shlex.quote(command))
        with partial.open("xb") as output:
            while True:
                chunk = sock.recv(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > size:
                    raise RuntimeError(f"Extra data in backup stream for {target.name}")
                output.write(chunk)
                digest.update(chunk)
                now = time.monotonic()
                if now - last_update >= 10:
                    message = (f"  {target.name}: {total / size:.1%}, "
                               f"{total / (now - started) / 1024**2:.1f} MiB/s")
                    if progress is None:
                        print(message, flush=True)
                    else:
                        progress(message)
                    last_update = now
    if total != size:
        raise RuntimeError(f"Short backup for {target.name}: {total}/{size} bytes")
    return partial, digest.hexdigest()


def verify_and_publish(partial, target, size, expected):
    """Re-read the file from disk, check hash/size, then rename atomically."""
    if partial.stat().st_size != size or file_hash(partial) != expected:
        raise RuntimeError(f"Local backup verification failed: {partial}")
    if partial != target:
        if target.exists():
            raise RuntimeError(f"Refusing to overwrite: {target}")
        partial.rename(target)
