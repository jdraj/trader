"""Runs the server for the desktop app: python -m trader.desktop

The desktop app starts this, waits for the line that names the port, and stops it by closing its input. That also
happens by itself if the desktop app crashes, so the server never stays behind.
"""
import json
import socket
import sys
import threading

import uvicorn

# The first ones are tried in order, because the browser side remembers its layout and drawings per port.
PORTS = (*range(8790, 8800), 0)


def listen() -> socket.socket:
    for port in PORTS:
        s = socket.socket()
        try:
            s.bind(("127.0.0.1", port))
            return s
        except OSError:
            s.close()
    raise SystemExit("No free port")


class Server(uvicorn.Server):
    async def startup(self, sockets=None):
        await super().startup(sockets)
        if self.started:
            print(json.dumps({"port": sockets[0].getsockname()[1]}), flush=True)


def main():
    server = Server(uvicorn.Config("trader.app:app", log_level="warning", timeout_graceful_shutdown=2))

    def wait_for_close():
        sys.stdin.buffer.read()
        server.should_exit = True
    threading.Thread(target=wait_for_close, daemon=True).start()
    server.run([listen()])


if __name__ == "__main__":
    main()
