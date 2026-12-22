"""Native DSU installation and space checks."""
import re
import shlex
import socket
import threading
import time

import portal_adb_read as adb

USERDATA_BYTES = 8 * 1024**3
IMAGE_BYTES = 2059816960
MIN_FREE_PERCENT = 40

def checked_shell(serial, command, timeout=90):
    script = command.rstrip() + '\nportal_rc=$?\nprintf "\\n__PORTAL_RC__:%s\\n" "$portal_rc"'
    output = adb.shell(serial, "su -c " + shlex.quote(script), timeout=timeout)
    match = re.search(r"\n__PORTAL_RC__:(\d+)\s*$", output)
    if not match or int(match.group(1)) != 0:
        raise RuntimeError("Device command failed: " + output[-1000:])
    return output[:match.start()].strip()


def status_lines(text):
    return tuple(line.strip() for line in text.splitlines() if line.strip())


def space_requirements(total_blocks, available_blocks, block_bytes, *, image_bytes=IMAGE_BYTES):
    if total_blocks <= 0 or not 0 <= available_blocks <= total_blocks or block_bytes <= 0:
        raise ValueError("Invalid filesystem space statistics")
    available = available_blocks * block_bytes
    minimum_blocks = (total_blocks * MIN_FREE_PERCENT + 99) // 100
    byte_budget = image_bytes + USERDATA_BYTES + 4 * 1024**3
    required = max(minimum_blocks * block_bytes, byte_budget)
    return dict(total_filesystem_bytes=total_blocks * block_bytes,
                free_bytes=available, free_percent=100 * available_blocks / total_blocks,
                minimum_free_percent=MIN_FREE_PERCENT, required_free_bytes=required,
                additional_bytes_needed=max(0, required - available),
                eligible=available_blocks >= minimum_blocks and available >= byte_budget)


def install_command(size, *, expected_size=IMAGE_BYTES):
    if size != expected_size:
        raise ValueError("Unexpected image size")
    install = (f"/system/bin/gsi_tool install --no-reboot --gsi-size {size} "
               f"--userdata-size {USERDATA_BYTES}")
    # Disable in the same remote shell, minimizing any armed-boot window even
    # if the host connection is interrupted after the image has been received.
    return (install + '; portal_install_rc=$?; if [ "$portal_install_rc" -eq 0 ]; then '
            '/system/bin/gsi_tool disable; portal_disable_rc=$?; else portal_disable_rc=125; fi; '
            'printf "\\n__PORTAL_INSTALL_RC__:%s\\n__PORTAL_DISABLE_RC__:%s\\n" '
            '"$portal_install_rc" "$portal_disable_rc"; exit "$portal_install_rc"')


def completion_codes(data):
    matches = re.findall(rb"\n__PORTAL_INSTALL_RC__:(\d+)\r?\n__PORTAL_DISABLE_RC__:(\d+)\r?\n", data)
    if len(matches) != 1:
        raise RuntimeError("Missing or ambiguous native completion markers")
    return tuple(int(value) for value in matches[0])


def stream_install(serial, image, log_path, *, expected_size=IMAGE_BYTES, progress=None):
    result = bytearray()
    reader_errors = []
    deadline = time.monotonic() + 1200
    size = image.stat().st_size
    with socket.create_connection(("127.0.0.1", 5037), timeout=60) as sock:
        adb._request(sock, "host:transport:" + serial)
        adb._request(sock, "exec:su -c " + shlex.quote(install_command(size, expected_size=expected_size)))

        def receive():
            try:
                with log_path.open("xb") as log:
                    while time.monotonic() < deadline:
                        try:
                            chunk = sock.recv(65536)
                        except socket.timeout:
                            continue
                        if not chunk:
                            return
                        log.write(chunk)
                        log.flush()
                        if len(result) + len(chunk) > 2 * 1024**2:
                            raise RuntimeError("Native output exceeded size limit")
                        result.extend(chunk)
                    raise TimeoutError("DSU staging time limit exceeded")
            except Exception as exc:
                reader_errors.append(str(exc))
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

        worker = threading.Thread(target=receive, daemon=True)
        worker.start()
        sent = 0
        last_update = time.monotonic()
        try:
            with image.open("rb") as source:
                while True:
                    chunk = source.read(1024**2)
                    if not chunk:
                        break
                    if reader_errors or not worker.is_alive():
                        try:
                            codes = completion_codes(result)
                        except RuntimeError:
                            raise RuntimeError("DSU installer stopped before receiving the image; inspect native log")
                        raise RuntimeError(f"Native installer exited before transfer completed: install={codes[0]}, disable={codes[1]}")
                    sock.sendall(chunk)
                    sent += len(chunk)
                    now = time.monotonic()
                    if now - last_update >= 10:
                        message = f"Guest image transfer: {sent / size:.1%}"
                        if progress is None:
                            print(message, flush=True)
                        else:
                            progress(message)
                        last_update = now
            if sent != size:
                raise RuntimeError("Short guest image transfer")
            # No shutdown(SHUT_WR): installer reads the declared byte count.
            # Keep the raw duplex channel open for native finalization/disable.
            while worker.is_alive() and time.monotonic() < deadline:
                worker.join(timeout=5)
                if worker.is_alive() and time.monotonic() - last_update >= 10:
                    message = "Waiting for native DSU finalization and guest-boot disable..."
                    if progress is None:
                        print(message, flush=True)
                    else:
                        progress(message)
                    last_update = time.monotonic()
            if worker.is_alive():
                raise TimeoutError("DSU finalization time limit exceeded")
            if reader_errors:
                raise RuntimeError("Native output error: " + "; ".join(reader_errors))
        finally:
            if worker.is_alive():
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                worker.join(timeout=5)
    codes = completion_codes(result)
    if codes != (0, 0):
        raise RuntimeError(f"Native install/disable exit codes: {codes}; inspect {log_path}")
    return dict(bytes_sent=sent, install_exit_code=codes[0], disable_exit_code=codes[1])


def check_empty_dsu(serial, image_bytes):
    status = checked_shell(serial, "/system/bin/gsi_tool status")
    if status_lines(status) != ("normal",):
        raise RuntimeError("An existing DSU state is present; inspect it first: " + status)
    existing = checked_shell(serial, "list_dsu() { for dir in /data/gsi/dsu /metadata/gsi/dsu; do "
                             'test ! -L "$dir" || return 1; if test -e "$dir"; then '
                             'test -d "$dir" && find "$dir" -mindepth 1 -maxdepth 1 -print || return 1; '
                             "fi; done; }; list_dsu")
    if existing:
        raise RuntimeError("DSU directories are not empty; inspect existing state first")
    total, free, block = map(int, checked_shell(serial, "stat -f -c '%b %a %S' /data").split())
    space = space_requirements(total, free, block, image_bytes=image_bytes)
    if not space["eligible"]:
        extra = space["additional_bytes_needed"] / 1024**3
        raise RuntimeError(f"Native DSU needs at least {MIN_FREE_PERCENT}% free space plus its byte budget; "
                           f"current {space['free_percent']:.1f}%, free another {extra:.2f} GiB before staging")
    return space
