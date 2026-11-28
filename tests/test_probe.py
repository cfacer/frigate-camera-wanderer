import ipaddress
import socket
import threading

from frigate_camera_wanderer.probe import probe

LOCAL = ipaddress.IPv4Address("127.0.0.1")


def _server(reply: bytes):
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen()

    def serve():
        conn, _ = srv.accept()
        with conn:
            conn.recv(1024)
            conn.sendall(reply)
        srv.close()

    threading.Thread(target=serve, daemon=True).start()
    return srv.getsockname()[1]


def test_rtsp_server_answers():
    port = _server(b"RTSP/1.0 401 Unauthorized\r\nCSeq: 1\r\n\r\n")
    assert probe(LOCAL, port, timeout=2)


def test_non_rtsp_service_rejected():
    port = _server(b"HTTP/1.1 200 OK\r\n\r\n")
    assert not probe(LOCAL, port, timeout=2)


def test_non_rtsp_service_accepted_without_rtsp_check():
    port = _server(b"HTTP/1.1 200 OK\r\n\r\n")
    assert probe(LOCAL, port, timeout=2, rtsp_check=False)


def test_closed_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    assert not probe(LOCAL, port, timeout=1)
