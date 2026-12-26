"""Connects as a browser would, and draws what the browser would show."""

import base64
import io
import threading
import time
from collections import Counter
from urllib.parse import urlencode

import websocket
from PIL import Image, ImageChops

from .containers import wait_until
from .protocol import Parser, encode

IMAGE_TYPES = ("image/png", "image/jpeg", "image/webp")
ENTER = 0xFF0D


class Client:
    """A connection through the WebSocket tunnel, usable as a context manager.

    The kind is "c" for a connection, or "a" to join a session that is active."""

    def __init__(self, api, connection, width=1024, height=768, kind="c"):
        query = [("token", api.token), ("GUAC_DATA_SOURCE", api.source), ("GUAC_ID", connection),
                 ("GUAC_TYPE", kind), ("GUAC_WIDTH", width), ("GUAC_HEIGHT", height), ("GUAC_DPI", 96)]
        query += [("GUAC_IMAGE", mimetype) for mimetype in IMAGE_TYPES]

        self.layers = {}
        self.positions = {}
        self.streams = {}
        self.path = []
        self.opcodes = Counter()
        self.mimetypes = Counter()
        self.frame_times = []
        self.errors = []
        self.failure = None
        self.closed = False
        self.lock = threading.Lock()

        self.socket = websocket.create_connection(
            f"{api.url.replace('http', 'ws', 1)}/websocket-tunnel?{urlencode(query)}",
            subprotocols=["guacamole"], timeout=30)
        self.socket.settimeout(None)
        self.thread = threading.Thread(target=self._receive, daemon=True)
        self.thread.start()
        threading.Thread(target=self._keep_alive, daemon=True).start()

    def _keep_alive(self):
        """guacd gives up on users that it has not heard from for 15 seconds."""
        while not self.closed:
            try:
                self.send("nop")
            except (OSError, websocket.WebSocketException):
                return
            time.sleep(5)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        if not self.closed:
            try:
                self.send("disconnect")
            except (OSError, websocket.WebSocketException):
                pass
        self.socket.close()
        self.thread.join(10)

    def send(self, *elements):
        self.socket.send(encode(*elements))

    # Input

    def mouse(self, x, y, mask=0):
        self.send("mouse", x, y, mask)

    def key(self, keysym):
        self.send("key", keysym, 1)
        self.send("key", keysym, 0)

    def type(self, text):
        for character in text:
            self.key(ENTER if character == "\n" else ord(character))

    # Output

    def screenshot(self):
        with self.lock:
            if 0 not in self.layers:
                return None
            return self._flatten(0)

    def _flatten(self, index):
        """Draws the layers within the given layer on top of it, lowest first."""
        image = self.layers[index].copy()
        children = [(z, child, x, y) for child, (parent, x, y, z) in self.positions.items()
                    if parent == index and child in self.layers]
        for _, child, x, y in sorted(children):
            above = Image.new("RGBA", image.size)
            above.paste(self._flatten(child), (x, y))
            image = Image.alpha_composite(image, above)
        return image

    def wait_for(self, condition, timeout=30, message="the expected screen"):
        """Waits until condition(screenshot) holds for what is being displayed."""
        def check():
            self.check()
            image = self.screenshot()
            return image is not None and image.width and image.height and condition(image)
        wait_until(check, timeout, 0.02, message)

    def check(self):
        if self.failure:
            raise self.failure
        assert not self.errors, f"Connection failed: {self.errors}"

    def wait_error(self, timeout=60):
        """Waits for the connection to be refused, returning the status code."""
        return wait_until(lambda: self.errors, timeout, message="an error")[0][1]

    def _receive(self):
        parser = Parser()
        try:
            while data := self.socket.recv():
                for opcode, *args in parser.feed(data):
                    self.opcodes[opcode] += 1
                    handler = getattr(self, f"_on_{opcode}", None)
                    if handler:
                        with self.lock:
                            handler(*args)
        except (OSError, websocket.WebSocketException):
            pass
        except Exception as e:  # Reported to the test by check()
            self.failure = e
        finally:
            self.closed = True

    # Instructions. Buffers have negative indexes, and grow as needed

    def _layer(self, index, right=0, bottom=0):
        index = int(index)
        if index not in self.layers:
            self.layers[index] = Image.new("RGBA", (0, 0))
            if index > 0:
                self.positions.setdefault(index, (0, 0, 0, 0))
        layer = self.layers[index]
        if index < 0 and (right > layer.width or bottom > layer.height):
            layer = layer.crop((0, 0, max(right, layer.width), max(bottom, layer.height)))
            self.layers[index] = layer
        return layer

    def _draw(self, image, index, x, y, mask):
        layer = self._layer(index, x + image.width, y + image.height)
        operation = int(mask)
        under = layer.crop((x, y, x + image.width, y + image.height))
        if operation == 14:  # Draw over what is there
            image = Image.alpha_composite(under, image)
        elif operation == 2:  # Erase what is there
            under.putalpha(ImageChops.multiply(under.getchannel("A"), ImageChops.invert(image.getchannel("A"))))
            image = under
        elif operation == 9:  # Draw behind what is there, taking over the opacity
            alpha = image.getchannel("A")
            image.putalpha(255)
            image = Image.alpha_composite(image, under)
            image.putalpha(alpha)
        else:
            assert operation == 12, f"Composite operation {mask} is not supported by the tests"
        layer.paste(image, (x, y))

    def _on_size(self, index, width, height):
        self.layers[int(index)] = self._layer(index).crop((0, 0, int(width), int(height)))

    def _on_dispose(self, index):
        self.layers.pop(int(index), None)
        self.positions.pop(int(index), None)

    def _on_move(self, index, parent, x, y, z):
        self.positions[int(index)] = (int(parent), int(x), int(y), int(z))

    def _on_img(self, stream, mask, index, mimetype, x, y):
        self.streams[stream] = (mask, index, int(x), int(y), io.BytesIO())
        self.mimetypes[mimetype] += 1

    def _on_blob(self, stream, data):
        if stream in self.streams:
            self.streams[stream][-1].write(base64.b64decode(data))
            return
        self.send("ack", stream, "OK", 0)

    def _on_end(self, stream):
        if stream in self.streams:
            mask, index, x, y, data = self.streams.pop(stream)
            self._draw(Image.open(data).convert("RGBA"), index, x, y, mask)

    def _on_copy(self, source, x, y, width, height, mask, index, to_x, to_y):
        x, y = int(x), int(y)
        box = (x, y, x + int(width), y + int(height))
        self._draw(self._layer(source).crop(box), index, int(to_x), int(to_y), mask)

    def _on_rect(self, index, x, y, width, height):
        self.path.append((int(x), int(y), int(width), int(height)))

    def _on_cfill(self, mask, index, red, green, blue, alpha):
        for x, y, width, height in self.path:
            color = (int(red), int(green), int(blue), int(alpha))
            self._draw(Image.new("RGBA", (width, height), color), index, x, y, mask)
        self.path = []

    def _on_sync(self, timestamp, *_):
        self.frame_times.append(time.monotonic())
        self.send("sync", timestamp)

    def _on_error(self, message, status):
        self.errors.append((message, int(status)))
