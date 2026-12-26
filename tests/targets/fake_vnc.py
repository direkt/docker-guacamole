"""A VNC server with a scripted screen, for tests that depend on what is sent when.

Commands are read as lines of JSON from stdin, events are written to stdout. Uses
raw updates only, and one client at a time.
"""

import base64
import json
import random
import socket
import struct
import sys
import threading
import time
import zlib

DESKTOP_SIZE = -223


def emit(event, **values):
    print(json.dumps({"event": event, **values}), flush=True)


class Server:
    def __init__(self, port, width, height):
        self.width, self.height = width, height
        self.pixels = bytearray(b"\x40\x40\x40\x00" * (width * height))
        self.requested = threading.Condition()
        self.requests = 0
        self.connection = None
        self.listener = socket.create_server(("127.0.0.1", port))
        threading.Thread(target=self.accept, daemon=True).start()
        emit("listening")

    # Client to server

    def accept(self):
        while True:
            connection, _ = self.listener.accept()
            connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            try:
                self.serve(connection)
            except (ConnectionError, EOFError):
                pass
            with self.requested:
                self.connection, self.requests = None, 0
            emit("disconnected")

    def serve(self, connection):
        def read(length):
            data = b""
            while len(data) < length:
                chunk = connection.recv(length - len(data))
                if not chunk:
                    raise EOFError
                data += chunk
            return data

        connection.sendall(b"RFB 003.008\n")
        read(12)
        connection.sendall(b"\x01\x01")  # Only offer "no authentication"
        read(1)
        connection.sendall(struct.pack(">I", 0))
        read(1)
        # 32 bits per pixel, stored as blue, green, red, unused
        connection.sendall(struct.pack(">HHBBBBHHHBBB3xI", self.width, self.height,
                                       32, 24, 0, 1, 255, 255, 255, 16, 8, 0, 4) + b"fake")

        while True:
            kind = read(1)[0]
            if kind == 0:
                pixel_format = struct.unpack(">BBBBHHHBBB", read(19)[3:16])
                if pixel_format[0] != 32 or pixel_format[2] or pixel_format[7:] != (16, 8, 0):
                    emit("unsupported", pixel_format=pixel_format)
            elif kind == 2:
                count = struct.unpack(">xH", read(3))[0]
                emit("encodings", values=struct.unpack(f">{count}i", read(4 * count)))
            elif kind == 3:
                incremental = read(9)[0]
                if not incremental:
                    self.send(connection, [(0, 0, self.width, self.height)])
                    continue
                with self.requested:
                    self.connection = connection
                    self.requests += 1
                    self.requested.notify_all()
            elif kind == 4:
                down, key = struct.unpack(">B2xI", read(7))
                emit("key", down=down, key=key)
            elif kind == 5:
                mask, x, y = struct.unpack(">BHH", read(5))
                emit("pointer", mask=mask, x=x, y=y)
            elif kind == 6:
                text = read(struct.unpack(">3xI", read(7))[0])
                emit("clipboard", text=text.decode("latin-1"))
            else:
                emit("unsupported", message=kind)
                raise EOFError

    # Server to client

    def crop(self, x, y, width, height):
        stride = self.width * 4
        return b"".join(self.pixels[row * stride + x * 4:row * stride + (x + width) * 4]
                        for row in range(y, y + height))

    def send(self, connection, rectangles, resize=False, seconds=0):
        message = struct.pack(">BxH", 0, len(rectangles) + resize)
        if resize:
            message += struct.pack(">HHHHi", 0, 0, self.width, self.height, DESKTOP_SIZE)
        for rectangle in rectangles:
            message += struct.pack(">HHHHi", *rectangle, 0) + self.crop(*rectangle)
        if not seconds:
            connection.sendall(message)
            return
        steps = 50
        size = len(message) // steps + 1
        for i in range(steps):
            connection.sendall(message[i * size:(i + 1) * size])
            time.sleep(seconds / steps)

    def update(self, rectangles, **options):
        """Sends an update as soon as the client has asked for one."""
        with self.requested:
            if not self.requested.wait_for(lambda: self.requests and self.connection, 30):
                emit("unsupported", reason="no update was requested")
                return
            self.requests = 0
            connection = self.connection
        self.send(connection, rectangles, **options)

    # Commands

    def draw_fill(self, x, y, width, height, color):
        row = bytes((*reversed(color), 0)) * width
        for i in range(y, y + height):
            start = (i * self.width + x) * 4
            self.pixels[start:start + len(row)] = row

    def draw_photo(self, x, y, width, height, seed):
        """Draws a noisy gradient, which only lossy formats compress well."""
        noise = random.Random(seed)
        gradient = bytes(v for i in range(width * 2) for v in (i * 200 // (width * 2),) * 3 + (0,))
        mask = int.from_bytes(b"\x1f\x1f\x1f\x00" * width, "big")
        for i in range(height):
            offset = (i * 3 + seed * 37) % width * 4
            row = int.from_bytes(gradient[offset:offset + width * 4], "big")
            row += noise.getrandbits(width * 32) & mask
            start = ((y + i) * self.width + x) * 4
            self.pixels[start:start + width * 4] = row.to_bytes(width * 4, "big")

    def do_fill(self, rectangle, color):
        self.draw_fill(*rectangle, color)
        self.update([rectangle])

    def do_animate(self, rectangle, frames, interval):
        for seed in range(frames):
            self.draw_photo(*rectangle, seed)
            self.update([rectangle])
            time.sleep(interval)

    def do_resize(self, width, height):
        """Resizes and draws within a single message, as TigerVNC may do."""
        self.width, self.height = width, height
        self.pixels = bytearray(width * height * 4)
        self.draw_photo(0, 0, width, height, 1)
        self.update([(0, 0, width, height)], resize=True)

    def do_slow(self, seconds):
        self.draw_photo(0, 0, self.width, self.height, 2)
        self.update([(0, 0, self.width, self.height)], seconds=seconds)

    def do_snapshot(self):
        emit("snapshot", width=self.width, height=self.height,
             data=base64.b64encode(zlib.compress(self.pixels, 1)).decode())


def main():
    server = Server(*map(int, sys.argv[1:]))
    for line in sys.stdin:
        arguments = json.loads(line)
        started = time.monotonic()
        getattr(server, "do_" + arguments.pop("command"))(**arguments)
        emit("done", started=started, finished=time.monotonic())


main()
