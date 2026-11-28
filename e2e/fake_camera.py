"""Stand-in camera: answers RTSP OPTIONS on 554 and HTTP on 80 with its site name."""

import os
import socketserver
import threading

SITE = os.environ.get("SITE", "unknown").encode()


class Rtsp(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.recv(1024)
        self.request.sendall(b"RTSP/1.0 200 OK\r\nCSeq: 1\r\nX-Site: " + SITE + b"\r\n\r\n")


class Http(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.recv(1024)
        self.request.sendall(b"HTTP/1.0 200 OK\r\nContent-Length: %d\r\n\r\n%s" % (len(SITE), SITE))


socketserver.ThreadingTCPServer.allow_reuse_address = True
http = socketserver.ThreadingTCPServer(("0.0.0.0", 80), Http)
threading.Thread(target=http.serve_forever, daemon=True).start()
socketserver.ThreadingTCPServer(("0.0.0.0", 554), Rtsp).serve_forever()
