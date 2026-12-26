"""Checks on the contents of the image, without starting its services."""

import base64
import io
import zipfile

import pytest

from harness.containers import docker


@pytest.fixture(scope="module")
def sh(image):
    return lambda script: docker("run", "--rm", "--entrypoint", "sh", image, "-c", script).strip()


def test_platform(image):
    assert docker("image", "inspect", "-f", "{{.Os}}/{{.Architecture}}", image).strip() == "linux/amd64"


def test_is_based_on_ubuntu(sh):
    assert "ID=ubuntu" in sh("cat /etc/os-release").splitlines()


def test_guacd_version(sh, version):
    assert f"version {version}" in sh("guacd -v")


def test_guacd_supports_all_protocols(sh):
    libraries = sh("ls /usr/local/lib").split()
    for protocol in ("rdp", "ssh", "telnet", "vnc"):
        assert f"libguac-client-{protocol}.so" in libraries


def test_no_library_is_missing(sh):
    assert sh("find /usr/local/sbin/guacd /usr/local/lib /usr/local/pgsql/bin /usr/lib/*/freerdp2 -type f "
              "\\( -name '*.so*' -o -path '*bin/*' \\) -exec ldd {} + 2>/dev/null | grep 'not found' || true") == ""


def test_contains_no_build_tools(sh):
    assert sh("command -v gcc make cc || true") == ""
    assert sh("find /usr/local/include /usr/local/lib /usr/local/pgsql "
              "-name '*.a' -o -name '*.la' -o -name '*.h' -path '*guacamole*'") == ""


def test_ghostscript_is_available_for_rdp_printing(sh):
    assert sh("gs --version")


def test_monospace_font_is_available_for_terminals(sh):
    assert "Mono" in sh("fc-match monospace")


def test_static_files_are_precompressed(sh):
    listing = "cd $CATALINA_HOME/webapps/ROOT; find . -path ./WEB-INF -prune -o -name '*.%s' -print"
    scripts = sh(listing % "js").split() + sh(listing % "css").split()
    compressed = sh(listing % "gz").split()
    assert scripts
    assert sorted(f"{s}.gz" for s in scripts) == sorted(compressed)


def test_database_extension_is_patched(sh, version):
    jar = f"/app/guacamole/extensions/guacamole-auth-jdbc-postgresql-{version}.jar"
    path = "org/apache/guacamole/auth/jdbc"
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(sh(f"base64 {jar}")))) as archive:
        queries = "".join(archive.read(f"{path}/{mapper}.xml").decode()
                          for mapper in ("connection/ConnectionMapper", "user/UserMapper"))
    # Three queries for connections and three for users
    assert queries.count("SELECT MAX(") == 6
    assert "MAX(start_date) AS last_active" not in queries


def test_only_the_web_application_is_deployed(sh):
    assert sh("ls $CATALINA_HOME/webapps") == "ROOT"
