"""VNC support, and the changes to it in patches/guacamole-server.

These use a scripted server, so that both what it sends and what the browser
ends up showing are known exactly.
"""

import re

import pytest

from harness.client import Client
from harness.containers import wait_until

RAW, COPYRECT, HEXTILE, ZLIB, ZRLE = 0, 1, 5, 6, 16


@pytest.fixture
def connect(fake_vnc, api, name):
    """Connects to a new scripted server, returning both ends."""
    clients = []

    def connect(**parameters):
        server = fake_vnc()
        connection = api.create_connection(name, "vnc", {
            "hostname": "localhost", "port": str(server.port), **parameters})
        client = Client(api, connection)
        clients.append(client)
        client.wait_for(shows(server), message="the initial screen")
        return server, client

    yield connect
    for client in clients:
        client.close()


def shows(server):
    """Whether what is displayed matches the screen of the server exactly."""
    expected = server.screenshot()
    return lambda image: image.size == expected.size and image.convert("RGB").tobytes() == expected.tobytes()


def encodings(server, index=-1):
    """The actual encodings requested, without the many pseudo-encodings."""
    return [e for e in server.find("encodings")[index]["values"] if 0 <= e < 100]


def test_screen_is_updated(connect):
    server, client = connect()
    server.command("fill", rectangle=[100, 50, 200, 120], color=[200, 30, 60])
    client.wait_for(shows(server))
    server.command("fill", rectangle=[0, 0, 1, 1], color=[255, 255, 255])
    client.wait_for(shows(server))
    assert not server.find("unsupported")


def test_input_reaches_the_server(connect):
    server, client = connect()
    client.mouse(123, 45, 1)
    client.mouse(123, 45, 0)
    client.type("aB")
    wait_until(lambda: [(e["down"], e["key"]) for e in server.find("key")]
               == [(1, 97), (0, 97), (1, 66), (0, 66)], message="key events")
    assert (1, 123, 45) in [(e["mask"], e["x"], e["y"]) for e in server.find("pointer")]


def test_read_only(connect):
    server, client = connect(**{"read-only": "true"})
    client.type("a")
    client.mouse(1, 1, 1)
    server.command("fill", rectangle=[0, 0, 640, 480], color=[1, 2, 3])
    client.wait_for(shows(server))
    assert not server.find("key") and not server.find("pointer")


# 0014: frames that are known to be complete are not delayed

def test_finished_frames_are_sent_immediately(connect):
    server, client = connect()
    delays = []
    for i in range(30):
        frames = len(client.frame_times)
        sent = server.command("fill", rectangle=[0, 0, 32, 32], color=[i * 8, 0, 0])["started"]
        wait_until(lambda: len(client.frame_times) > frames, 5, 0.0005, "a frame")
        delays.append(client.frame_times[frames] - sent)
    # Without the patch, no frame can take less than 10 ms. The fastest one says
    # whether there is a fixed delay, however busy the machine is
    assert min(delays) < 0.009, sorted(delays)


# 0015: updates from a server on the same machine are not compressed

def test_local_server_is_asked_for_uncompressed_updates(connect, guacamole):
    server, _ = connect()
    assert encodings(server, 0) == [RAW, COPYRECT]
    assert re.search(r"Round trip time to VNC server is \d+ us\. Preferring uncompressed", guacamole.logs())


def test_slow_server_is_asked_for_compressed_updates(connect):
    server, client = connect()
    server.command("slow", seconds=1)
    server.wait_event("encodings", 2)
    assert encodings(server)[0] == ZRLE
    client.wait_for(shows(server))


def test_encodings_parameter_takes_precedence(connect):
    server, client = connect(encodings="zrle copyrect")
    assert encodings(server, 0)[:2] == [ZRLE, COPYRECT]
    server.command("slow", seconds=1)
    client.wait_for(shows(server))
    assert len(server.find("encodings")) == 1


def test_compress_level_is_applied(connect):
    server, _ = connect(**{"encodings": "zlib hextile", "compress-level": "3"})
    assert encodings(server, 0)[:2] == [ZLIB, HEXTILE]
    # Levels 0 to 9 are the pseudo-encodings -256 to -247
    assert -253 in server.find("encodings")[0]["values"]


# 0016: lossy regions become exact once they are still

def test_moving_regions_become_lossless(connect):
    server, client = connect()
    server.command("animate", rectangle=[64, 64, 512, 384], frames=30, interval=0.03)
    client.wait_for(shows(server), 15, "an exact copy of the screen")
    lossy = client.mimetypes["image/webp"] + client.mimetypes["image/jpeg"]
    assert lossy, f"Nothing was sent using lossy compression: {client.mimetypes}"


# 0017: updates that arrive together with a resize are not lost

@pytest.mark.parametrize("width, height", [(1000, 700), (320, 200)])
def test_update_sent_along_with_resize(connect, width, height):
    server, client = connect()
    server.command("resize", width=width, height=height)
    client.wait_for(shows(server), message="the entire resized screen")
    server.command("fill", rectangle=[width - 50, height - 50, 50, 50], color=[0, 255, 0])
    client.wait_for(shows(server))


def test_second_user_sees_the_current_screen(connect, api, name):
    server, client = connect()
    server.command("fill", rectangle=[10, 10, 300, 300], color=[9, 99, 199])
    client.wait_for(shows(server))

    connections = api.get("connections")
    session = next(i for i, a in api.get("activeConnections").items()
                   if connections[a["connectionIdentifier"]]["name"] == name)
    with Client(api, session, kind="a") as second:
        second.wait_for(shows(server))
        server.command("fill", rectangle=[200, 200, 300, 200], color=[99, 9, 199])
        for user in (client, second):
            user.wait_for(shows(server))
