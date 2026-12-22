"""Minimal read-only inspection client for an already running local ADB server."""
import socket
import struct


def _exact(sock, size):
    data = bytearray()
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise ConnectionError("ADB server closed the connection")
        data.extend(chunk)
    return bytes(data)


def _request(sock, command):
    payload = command.encode()
    sock.sendall(f"{len(payload):04x}".encode() + payload)
    status = _exact(sock, 4)
    if status != b"OKAY":
        message = _exact(sock, int(_exact(sock, 4), 16)).decode(errors="replace")
        raise RuntimeError(f"ADB {status!r}: {message}")


def devices():
    with socket.create_connection(("127.0.0.1", 5037), timeout=20) as sock:
        _request(sock, "host:devices")
        result = _exact(sock, int(_exact(sock, 4), 16)).decode()
    return [line.split("\t")[0] for line in result.splitlines()
            if line.endswith("\tdevice")]


def shell(serial, command, *, timeout=20):
    with socket.create_connection(("127.0.0.1", 5037), timeout=timeout) as sock:
        _request(sock, f"host:transport:{serial}")
        _request(sock, f"shell:{command}")
        chunks = []
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            chunks.append(chunk)
    return b"".join(chunks).decode(errors="replace")


def pull(serial, remote, local):
    """Copy a readable device file locally using only the ADB sync RECV operation."""
    with socket.create_connection(("127.0.0.1", 5037), timeout=20) as sock:
        _request(sock, f"host:transport:{serial}")
        _request(sock, "sync:")
        path = remote.encode()
        sock.sendall(b"RECV" + struct.pack("<I", len(path)) + path)
        with open(local, "xb") as output:
            while True:
                kind = _exact(sock, 4)
                length = struct.unpack("<I", _exact(sock, 4))[0]
                if kind == b"DONE":
                    break
                if kind == b"FAIL":
                    raise RuntimeError(_exact(sock, length).decode(errors="replace"))
                if kind != b"DATA" or length > 65536:
                    raise RuntimeError(f"Unexpected ADB sync response: {kind!r} {length}")
                output.write(_exact(sock, length))


if __name__ == "__main__":
    print("Connected authorized devices:", devices())
