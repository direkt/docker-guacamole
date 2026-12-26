"""How the web application is served, and what is reachable from outside."""

import re

import pytest
import requests

from harness.containers import docker


@pytest.fixture(scope="module")
def page(guacamole):
    return requests.get(guacamole.url, timeout=30)


def test_login_page(page):
    assert page.status_code == 200
    assert "ng-app" in page.text


def test_all_scripts_and_styles_load(page, guacamole):
    assets = re.findall(r'(?:src|href)="([^":]+\.(?:js|css)[^"]*)"', page.text)
    assert assets
    for asset in assets:
        response = requests.get(f"{guacamole.url}/{asset}", timeout=30)
        assert response.status_code == 200, asset


def test_scripts_are_served_from_precompressed_copies(page, guacamole):
    script = re.search(r'src="(guacamole\.[^"]+\.js)', page.text).group(1)
    size = int(guacamole.sh(f"stat -c %s $CATALINA_HOME/webapps/ROOT/{script}.gz"))
    compressed = requests.get(f"{guacamole.url}/{script}", timeout=30)
    assert compressed.headers["Content-Encoding"] == "gzip"
    # Only a stored copy has a known length, which matches the file
    assert int(compressed.headers["Content-Length"]) == size

    plain = requests.get(f"{guacamole.url}/{script}", headers={"Accept-Encoding": "identity"}, timeout=30)
    assert "Content-Encoding" not in plain.headers
    assert plain.content == compressed.content


def test_api_responses_are_compressed(guacamole):
    response = requests.get(f"{guacamole.url}/api/patches", timeout=30)
    assert response.ok
    response = requests.get(f"{guacamole.url}/translations/en.json", timeout=30)
    assert response.headers["Content-Encoding"] == "gzip"


def test_guacd_and_postgres_are_not_exposed(guacamole, targets):
    address = guacamole.address
    probe = "timeout 5 bash -c ': < /dev/tcp/%s/%d' && echo open || echo closed"
    assert targets.sh(probe % (address, 8080)).split()[-1] == "open"
    for port in (4822, 5432):
        assert targets.sh(probe % (address, port)).split()[-1] == "closed", f"port {port}"


def test_only_8080_is_declared(image):
    assert docker("image", "inspect", "-f", "{{json .Config.ExposedPorts}}", image).strip() == '{"8080/tcp":{}}'
