"""Sessions on real servers, from the login page to the remote desktop and back."""

import pytest
import requests

from harness.api import Api
from harness.client import Client
from harness.containers import wait_until
from harness.protocol import Parser

BACKGROUND = (0x33, 0x66, 0x99)


@pytest.fixture
def create(api, targets, name):
    def create(protocol, port, **parameters):
        parameters = {k.replace("_", "-"): v for k, v in parameters.items()}
        return api.create_connection(name, protocol, {"hostname": targets.address, "port": str(port), **parameters})

    return create


@pytest.fixture
def connect(api, create):
    clients = []

    def connect(*args, **parameters):
        clients.append(Client(api, create(*args, **parameters)))
        return clients[-1]

    yield connect
    for client in clients:
        client.close()


@pytest.fixture
def connection_error(api, create):
    """Connects to a server that should refuse it, returning the status code.

    guacd sends the reason only to users that have finished joining. If connecting
    fails before that, the session ends without one, which is rare. Try again then."""

    def connection_error(*args, **parameters):
        connection = create(*args, **parameters)
        for _ in range(3):
            with Client(api, connection) as client:
                wait_until(lambda: client.errors or client.closed, 60, message="the session to end")
                if client.errors:
                    return client.errors[0][1]
        pytest.fail("The session ended three times without giving a reason")

    return connection_error


def displays_something(image):
    return len(image.convert("RGB").getcolors(1 << 24)) > 2


def displays_desktop(image):
    return image.width > 700 and image.convert("RGB").getpixel((image.width - 100, image.height - 100)) == BACKGROUND


def assert_runs_commands(client, targets, name):
    """Types a command and looks for its effect on the server."""
    marker = "/tmp/" + "".join(c if c.isalnum() else "-" for c in name)
    client.type(f"id -un > {marker}\n")
    return wait_until(lambda: targets.sh(f"cat {marker}", check=False).strip()
                      if targets.sh(f"test -s {marker} && echo yes", check=False).strip() else None,
                      message="the typed command to run")


def test_ssh_with_password(connect, targets, name):
    client = connect("ssh", 22, username="tester", password="correct horse")
    client.wait_for(displays_something)
    assert assert_runs_commands(client, targets, name) == "tester"


@pytest.mark.parametrize("kind", ["ed25519", "rsa", "ecdsa"])
def test_ssh_with_key(connect, targets, name, kind):
    key = targets.sh(f"""
        rm -f /tmp/key-{kind}*
        ssh-keygen -q -t {kind} -N '' -f /tmp/key-{kind}
        install -d -m 700 -o tester -g tester ~tester/.ssh
        cat /tmp/key-{kind}.pub >> ~tester/.ssh/authorized_keys
        chown tester:tester ~tester/.ssh/authorized_keys
        chmod 600 ~tester/.ssh/authorized_keys
        cat /tmp/key-{kind}""")
    client = connect("ssh", 22, username="tester", private_key=key)
    client.wait_for(displays_something)
    assert assert_runs_commands(client, targets, name) == "tester"


def test_ssh_with_wrong_password(connection_error):
    assert connection_error("ssh", 22, username="tester", password="wrong") == 0x0301  # Unauthorized


def test_telnet(connect, targets, name):
    client = connect("telnet", 23)
    client.wait_for(displays_something)
    assert assert_runs_commands(client, targets, name) == "root"


@pytest.mark.parametrize("encodings", ["", "zrle copyrect", "tight copyrect"])
def test_vnc(connect, targets, name, encodings):
    client = connect("vnc", 5901, password="secret", encodings=encodings)
    client.wait_for(displays_desktop)
    client.mouse(100, 100)  # The terminal has focus while the pointer is over it
    assert assert_runs_commands(client, targets, name) == "root"


def test_vnc_with_wrong_password(connection_error):
    # guacd does not tell this apart from a server that can't be reached
    assert connection_error("vnc", 5901, password="wrong") == 0x0207


def test_rdp(connect, targets, name):
    client = connect("rdp", 3389, username="tester", password="correct horse", ignore_cert="true")
    client.wait_for(displays_desktop, 60)
    client.mouse(100, 100)
    assert assert_runs_commands(client, targets, name) == "tester"


@pytest.mark.parametrize("protocol", ["vnc", "rdp", "ssh"])
def test_unreachable_server(connection_error, protocol):
    status = connection_error(protocol, 9, username="x", password="x")  # Nothing listens on this port
    assert status in (0x0203, 0x0207, 0x0208)  # Upstream error, not found or unavailable


def test_unreachable_telnet_server(connect):
    # guacd ends these sessions without giving a reason
    client = connect("telnet", 9)
    wait_until(lambda: client.closed, message="the session to end")


def test_session_is_recorded_in_history(connect, api, name):
    client = connect("ssh", 22, username="tester", password="correct horse")
    client.wait_for(displays_something)
    connection = next(i for i, c in api.get("connections").items() if c["name"] == name)
    assert api.get("connections")[connection]["activeConnections"] == 1

    client.close()
    wait_until(lambda: api.get("connections")[connection]["activeConnections"] == 0, message="the session to end")
    history = api.get(f"connections/{connection}/history")
    assert len(history) == 1
    assert history[0]["username"] == "guacadmin" and history[0]["endDate"]
    assert api.get("connections")[connection]["lastActive"] == history[0]["startDate"]


def test_administrator_can_end_a_session(connect, api, name):
    client = connect("ssh", 22, username="tester", password="correct horse")
    client.wait_for(displays_something)
    active = [i for i, c in api.get("activeConnections").items()
              if api.get(f"connections/{c['connectionIdentifier']}")["name"] == name]
    assert len(active) == 1
    api.patch("activeConnections", [{"op": "remove", "path": f"/{active[0]}"}])
    wait_until(lambda: client.closed, message="the session to be closed")


def test_connection_requires_permission(guacamole, api, targets, name):
    connection = api.create_connection(name, "ssh", {"hostname": targets.address})
    api.create_user(name, "password")
    client = Client(Api(guacamole.url, name, "password"), connection)
    wait_until(lambda: client.closed or client.errors, message="the connection to be refused")
    assert client.screenshot() is None


def test_http_tunnel(api, targets, name):
    """The fallback for networks that do not allow WebSocket."""
    connection = api.create_connection(name, "ssh", {
        "hostname": targets.address, "username": "tester", "password": "correct horse"})
    tunnel = f"{api.url}/tunnel"
    response = requests.post(f"{tunnel}?connect", timeout=30, data={
        "token": api.token, "GUAC_DATA_SOURCE": api.source, "GUAC_ID": connection, "GUAC_TYPE": "c",
        "GUAC_WIDTH": 800, "GUAC_HEIGHT": 600, "GUAC_DPI": 96, "GUAC_IMAGE": "image/png"})
    response.raise_for_status()
    session = {"Guacamole-Tunnel-Token": response.headers["Guacamole-Tunnel-Token"]}
    parser, opcodes = Parser(), set()
    with requests.get(f"{tunnel}?read:{response.text}:0", headers=session, stream=True, timeout=30) as stream:
        stream.raise_for_status()
        stream.encoding = "utf-8"
        for chunk in stream.iter_content(None, decode_unicode=True):
            opcodes |= {i[0] for i in parser.feed(chunk)}
            if {"size", "img", "sync"} <= opcodes:
                break
    assert "error" not in opcodes
