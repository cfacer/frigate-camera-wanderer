"""Plays Frigate: asks the VIP which site answers, over RTSP (554) and HTTP (80)."""

import socket
import sys

vip = sys.argv[1]


def ask(port, payload):
    try:
        with socket.create_connection((vip, port), timeout=3) as s:
            s.sendall(payload)
            return s.recv(1024).decode(errors="replace")
    except OSError as exc:
        return f"ERROR {exc}"


rtsp = ask(554, b"OPTIONS rtsp://x/ RTSP/1.0\r\nCSeq: 1\r\n\r\n")
site = next((ln.split(": ", 1)[1] for ln in rtsp.splitlines() if ln.startswith("X-Site")), rtsp)
http = ask(80, b"GET / HTTP/1.0\r\n\r\n").rsplit("\r\n", 1)[-1]
print(f"rtsp={site} http={http}")
