"""Starts, inspects and removes the containers used by the tests."""

import subprocess
import time
import uuid

import requests

# Everything the tests create carries this label, so cleaning up can never touch
# any other container or volume on the machine
LABEL = "guacamole-tests"
RUN_ID = uuid.uuid4().hex[:12]
LABEL_ARGS = ["--label", f"{LABEL}={RUN_ID}"]


def docker(*args, check=True, timeout=120, input=None):
    """Runs a docker command and returns its output, stderr included."""
    result = subprocess.run(["docker", *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, errors="replace", timeout=timeout, input=input)
    if check and result.returncode:
        raise RuntimeError(f"docker {' '.join(args)} exited {result.returncode}:\n{result.stdout}")
    return result.stdout


def wait_until(condition, timeout=30, interval=0.1, message="condition"):
    """Returns the first truthy result of condition(), or fails after the timeout."""
    deadline = time.monotonic() + timeout
    while True:
        result = condition()
        if result:
            return result
        if time.monotonic() > deadline:
            raise AssertionError(f"Timed out after {timeout}s waiting for {message}")
        time.sleep(interval)


def create_volume():
    return docker("volume", "create", *LABEL_ARGS).strip()


def remove_everything():
    selector = ["--filter", f"label={LABEL}={RUN_ID}"]
    for listing, removal in (
        (["ps", "-aq"], ["rm", "-fv"]),
        (["volume", "ls", "-q"], ["volume", "rm", "-f"]),
    ):
        found = docker(*listing, *selector).split()
        if found:
            docker(*removal, *found, check=False)


class Container:
    def __init__(self, image, *options, command=()):
        self.id = docker("run", "-d", *LABEL_ARGS, *options, image, *command, timeout=900).split()[-1]

    def sh(self, script, *options, check=True, timeout=120):
        return docker("exec", *options, self.id, "sh", "-c", script, check=check, timeout=timeout)

    def logs(self):
        return docker("logs", self.id)

    def inspect(self, template):
        return docker("inspect", "-f", template, self.id).strip()

    @property
    def address(self):
        """Where other containers can reach this one. All share the default network,
        as machines with many networks may have no room for another."""
        return self.inspect("{{.NetworkSettings.Networks.bridge.IPAddress}}")

    def running(self):
        return self.inspect("{{.State.Running}}") == "true"

    def stop(self):
        """Stops the container as `docker compose` would, returning the seconds taken."""
        start = time.monotonic()
        docker("stop", self.id)
        return time.monotonic() - start

    def start(self):
        docker("start", self.id)

    def remove(self):
        docker("rm", "-fv", self.id, check=False)


class Guacamole(Container):
    def __init__(self, image, volume, *options, extensions=None):
        if extensions is not None:
            options = (*options, "-e", f"EXTENSIONS={extensions}")
        self.volume = volume
        super().__init__(image, "-p", "127.0.0.1::8080", "-v", f"{volume}:/config", *options)

    @property
    def url(self):
        # The port changes whenever the container is restarted
        return "http://" + docker("port", self.id, "8080/tcp").split()[0]

    def wait_ready(self, timeout=120):
        def ready():
            if not self.running():
                raise AssertionError(f"Container exited:\n{self.logs()[-4000:]}")
            try:
                return requests.get(f"{self.url}/api/languages", timeout=5).ok
            except (requests.RequestException, RuntimeError):
                return False
        try:
            wait_until(ready, timeout, message="Guacamole to start")
        except AssertionError as e:
            raise AssertionError(f"{e}\n{self.logs()[-4000:]}") from None
        return self

    def sql(self, query):
        return docker("exec", "-i", self.id, "psql", "-U", "postgres", "-d", "guacamole_db",
                      "-v", "ON_ERROR_STOP=1", "-qAt", "-f", "-", input=query).strip()
