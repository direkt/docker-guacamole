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


def test_scripts_of_another_version_are_never_reused(page, guacamole):
    build = re.search(r'<meta name="build" content="(\d+)"', page.text).group(1)
    assets = re.findall(r'(?:src|href)="([^":]+\.(?:js|css)[^"]*)"', page.text)
    assert any(asset.startswith("guacamole-common-js/all.min.js") for asset in assets)
    for asset in assets:
        # The address changes with the version
        assert asset.endswith(f"?b={build}"), asset
        # The browser checks for changes, also if it has a copy already
        url = f"{guacamole.url}/{asset}"
        response = requests.get(url, timeout=30)
        assert re.search(r"no-cache|max-age=0", response.headers.get("Cache-Control", "")), asset
        if "ETag" in response.headers:
            again = requests.get(url, headers={"If-None-Match": response.headers["ETag"]}, timeout=30)
            assert again.status_code == 304, asset
            assert re.search(r"no-cache|max-age=0", again.headers.get("Cache-Control", "")), asset


def test_api_responses_are_compressed(guacamole):
    response = requests.get(f"{guacamole.url}/api/patches", timeout=30)
    assert response.ok
    response = requests.get(f"{guacamole.url}/translations/en.json", timeout=30)
    assert response.headers["Content-Encoding"] == "gzip"


def test_guacd_and_postgres_are_not_exposed(guacamole, targets):
    address = guacamole.address
    probe = "timeout 5 bash -c ': < /dev/tcp/%s/%d' 2> /dev/null && echo open || echo closed"
    assert targets.sh(probe % (address, 8080)).strip() == "open"
    for port in (4822, 5432):
        assert targets.sh(probe % (address, port)).strip() == "closed", f"port {port}"


def test_only_8080_is_declared(image):
    assert docker("image", "inspect", "-f", "{{json .Config.ExposedPorts}}", image).strip() == '{"8080/tcp":{}}'
