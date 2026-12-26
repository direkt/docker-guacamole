import itertools
import os
from pathlib import Path

import pytest

from harness.api import Api
from harness.containers import Container, Guacamole, create_volume, docker, remove_everything
from harness.fakevnc import FakeVnc

TESTS = Path(__file__).parent


@pytest.fixture(scope="session")
def image():
    """The image to test."""
    name = os.environ.get("GUAC_IMAGE", "guacamole:test")
    try:
        docker("image", "inspect", name)
    except RuntimeError as e:
        pytest.exit(f"Cannot use image {name}, see tests/run.sh to build it.\n{e}", returncode=2)
    return name


@pytest.fixture(scope="session")
def version(image):
    return docker("run", "--rm", "--entrypoint", "printenv", image, "GUAC_VER").strip()


@pytest.fixture(scope="session", autouse=True)
def cleanup(request):
    yield
    if any(not item.get_closest_marker("static") for item in request.session.items):
        remove_everything()


@pytest.fixture(scope="session")
def guacamole(image):
    """A running container shared by all tests that do not restart or reconfigure it."""
    return Guacamole(image, create_volume()).wait_ready()


@pytest.fixture(scope="session")
def api(guacamole):
    return Api(guacamole.url)


@pytest.fixture
def launch(image):
    """Starts containers that belong to a single test."""
    started = []

    def launch(volume=None, image=image, **options):
        container = Guacamole(image, volume or create_volume(), **options)
        started.append(container)
        return container.wait_ready()

    yield launch
    for container in started:
        container.remove()


@pytest.fixture(scope="session")
def targets_image():
    docker("build", "--load", "-t", "guacamole-test-targets", str(TESTS / "targets"), timeout=900)
    return "guacamole-test-targets"


@pytest.fixture(scope="session")
def targets(targets_image):
    """SSH, telnet, RDP and VNC servers, reachable from guacd at targets.address."""
    container = Container(targets_image, "--init")
    ports = "22 23 3389 5901"
    container.sh(f"""
        for port in {ports}; do
          timeout 30 bash -c "until (: < /dev/tcp/127.0.0.1/$port) 2>/dev/null; do sleep 0.1; done" || exit 1
        done""")
    return container


@pytest.fixture
def fake_vnc(targets_image, guacamole):
    """Starts scripted VNC servers that are local to guacd."""
    started = []

    def start(**options):
        server = FakeVnc(targets_image, guacamole, next(start.ports), **options)
        started.append(server)
        return server

    start.ports = PORTS
    yield start
    for server in started:
        server.close()


PORTS = itertools.count(15900)


@pytest.fixture
def name(request):
    """A name for connections and users that no other test uses."""
    return request.node.name
