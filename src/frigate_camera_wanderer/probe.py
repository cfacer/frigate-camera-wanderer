"""Reachability probes for cameras."""

from __future__ import annotations

import ipaddress
import socket


def probe(
    address: ipaddress.IPv4Address, port: int, timeout: float, rtsp_check: bool = True
) -> bool:
    """Return True if the address answers on the port (and speaks RTSP, if asked).

    An RTSP OPTIONS request is answered by cameras without authentication, or
    with a 401 - either way the status line starts with "RTSP/1.0", which is
    enough to tell a camera apart from some other device holding that IP.
    """
    try:
        with socket.create_connection((str(address), port), timeout=timeout) as sock:
            if not rtsp_check:
                return True
            sock.settimeout(timeout)
            request = f"OPTIONS rtsp://{address}:{port}/ RTSP/1.0\r\nCSeq: 1\r\n\r\n"
            sock.sendall(request.encode("ascii"))
            response = sock.recv(64)
            return response.startswith(b"RTSP/1.0")
    except OSError:
        return False
