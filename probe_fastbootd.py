"""ADB transport state lookup."""
import socket

import portal_adb_read as adb



def adb_states():
    with socket.create_connection(("127.0.0.1", 5037), timeout=5) as sock:
        adb._request(sock, "host:devices")
        result = adb._exact(sock, int(adb._exact(sock, 4), 16)).decode()
    return dict(line.split("\t", 1) for line in result.splitlines() if "\t" in line)
