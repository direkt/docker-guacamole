"""Controls targets/fake_vnc.py, a VNC server that does exactly as it is told."""

import base64
import json
import subprocess
import threading
import zlib

from PIL import Image

from .containers import LABEL_ARGS, wait_until


class FakeVnc:
    """Runs next to guacd, in the same network namespace, so that it is a local server."""

    def __init__(self, image, guacamole, port, width=640, height=480):
        self.port = port
        self.events = []
        self.process = subprocess.Popen(
            ["docker", "run", "--rm", "-i", "--init", *LABEL_ARGS, "--network", f"container:{guacamole.id}",
             image, "python3", "-u", "/fake_vnc.py", str(port), str(width), str(height)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()
        self.wait_event("listening")

    def _read(self):
        for line in self.process.stdout:
            self.events.append(json.loads(line))

    def find(self, name):
        return [e for e in list(self.events) if e["event"] == name]

    def wait_event(self, name, count=1, timeout=30):
        """Waits until an event has happened this many times in total, returning the last."""
        def found():
            assert self.process.poll() is None, "The fake VNC server exited"
            return len(self.find(name)) >= count
        wait_until(found, timeout, 0.005, f"VNC server event {name!r}")
        return self.find(name)[count - 1]

    def command(self, name, **arguments):
        """Runs a command, returning once the resulting update has been sent."""
        done = len(self.find("done"))
        self.process.stdin.write(json.dumps({"command": name, **arguments}) + "\n")
        self.process.stdin.flush()
        return self.wait_event("done", done + 1, timeout=60)

    def screenshot(self):
        self.command("snapshot")
        event = self.find("snapshot")[-1]
        data = zlib.decompress(base64.b64decode(event["data"]))
        return Image.frombytes("RGB", (event["width"], event["height"]), data, "raw", "BGRX")

    def close(self):
        self.process.stdin.close()
        self.process.wait(20)
