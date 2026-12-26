"""Starting, stopping, crashing, reconfiguring and upgrading."""

import re

import pytest

from harness.api import Api
from harness.containers import create_volume, docker, wait_until


def enabled_extensions(guacamole):
    return set(guacamole.sh("ls /config/guacamole/extensions").split())


def test_first_start(guacamole, version):
    logs = guacamole.logs()
    for script in ("30-defaults.sh", "40-postgres.sh", "50-extensions.sh"):
        assert f"{script}: exited 0" in logs
    startup, ready, _ = logs.partition("Server startup in")  # Other tests cause errors on purpose
    assert ready
    assert not re.findall(r"^.*(?:ERROR|SEVERE|Permission denied|No such file).*$", startup, re.M)
    assert guacamole.sh("cat /config/.database-version").strip() == version
    assert enabled_extensions(guacamole) == {f"guacamole-auth-jdbc-postgresql-{version}.jar"}


def test_services_run_as_intended(guacamole):
    users = guacamole.sh("for p in /proc/[0-9]*; do echo \"$(cat $p/comm) $(stat -c %U $p)\"; done 2>/dev/null")
    processes = set(users.splitlines())
    assert {"postgres postgres", "guacd root", "java root"} <= processes
    assert "postgres root" not in processes


def test_restart_keeps_data_and_shuts_down_cleanly(launch):
    guacamole = launch()
    connection = Api(guacamole.url).create_connection("kept")

    # Docker kills whatever is still running after 10 seconds
    assert guacamole.stop() < 9
    assert "database system is shut down" in guacamole.logs()

    guacamole.start()
    guacamole.wait_ready()
    assert Api(guacamole.url).get("connections")[connection]["name"] == "kept"
    assert "was not properly shut down" not in guacamole.logs()


def test_recovers_from_being_killed(launch):
    guacamole = launch()
    connection = Api(guacamole.url).create_connection("kept")
    docker("kill", guacamole.id)
    guacamole.start()
    guacamole.wait_ready()
    assert connection in Api(guacamole.url).get("connections")


@pytest.mark.parametrize("service", ["guacd", "postgres", "java"])
def test_crashed_service_is_restarted(launch, service):
    guacamole = launch()
    before = guacamole.sh(f"pidof {service}").split()
    # The oldest is the main process, the others are its children
    guacamole.sh(f"kill -9 {min(before, key=int)}")
    wait_until(lambda: (pids := guacamole.sh(f"pidof {service}", check=False).split())
               and not set(pids) & set(before), message=f"{service} to restart")
    guacamole.wait_ready()
    wait_until(lambda: can_list(guacamole), message="the database to be usable")


def can_list(guacamole):
    try:
        return Api(guacamole.url).get("connections") is not None
    except OSError:
        return False


def test_recreating_the_container_keeps_data_and_settings(launch):
    volume = create_volume()
    first = launch(volume)
    api = Api(first.url)
    connection = api.create_connection("kept")
    api.create_user("someone", "password")
    first.sh("echo '# my setting' >> /config/guacamole/guacamole.properties")
    first.stop()
    first.remove()

    second = launch(volume)
    assert connection in Api(second.url).get("connections")
    Api(second.url, "someone", "password")
    assert "# my setting" in second.sh("cat /config/guacamole/guacamole.properties")


# These load without any settings. The others refuse to start until configured
LOADABLE = {
    "auth-ban": "ban", "auth-header": "header", "auth-quickconnect": "quickconnect",
    "auth-restrict": "restrict", "auth-totp": "totp", "history-recording-storage": "recording-storage",
}


def test_extensions_can_be_enabled_and_disabled(launch, version):
    volume = create_volume()
    database = f"guacamole-auth-jdbc-postgresql-{version}.jar"

    first = launch(volume, extensions=",".join(LOADABLE))
    assert enabled_extensions(first) == {database} | {f"guacamole-{e}-{version}.jar" for e in LOADABLE}
    logs = first.logs()
    for extension in LOADABLE.values():
        assert re.search(rf'Extension ".*" \([\w-]*{extension}[\w-]*\) loaded', logs), extension
    first.stop()
    first.remove()

    # Ones that are no longer listed must go, even though the volume still has them
    second = launch(volume, extensions="auth-ban")
    assert enabled_extensions(second) == {database, f"guacamole-auth-ban-{version}.jar"}
    second.stop()
    second.remove()

    third = launch(volume)
    assert enabled_extensions(third) == {database}


def test_unknown_extension_does_not_prevent_startup(launch, version):
    guacamole = launch(extensions="no-such-extension,auth-ban")
    assert f"guacamole-auth-ban-{version}.jar" in enabled_extensions(guacamole)
    Api(guacamole.url)


def test_own_extensions_are_left_alone(launch, version):
    volume = create_volume()
    first = launch(volume)
    # Extensions are jar files, any of the available ones will do
    first.sh(f"cp /app/guacamole/extensions-available/guacamole-auth-ban-{version}.jar "
             "/config/guacamole/extensions/my-extension.jar")
    first.stop()
    first.remove()
    assert "my-extension.jar" in enabled_extensions(launch(volume))


def test_unpatched_database_extension_is_replaced(launch, version):
    volume = create_volume()
    jar = f"extensions/guacamole-auth-jdbc-postgresql-{version}.jar"
    first = launch(volume)
    # An older image leaves a different file with the same name
    first.sh(f"echo old > /config/guacamole/{jar}")
    first.stop()
    first.remove()
    second = launch(volume)
    second.sh(f"cmp /app/guacamole/{jar} /config/guacamole/{jar}")
    Api(second.url)


@pytest.mark.upgrade
@pytest.mark.timeout(900)
def test_upgrade_from_1_5_5(launch, version):
    volume = create_volume()
    old = launch(volume, image="jwetzell/guacamole:1.5.5", extensions="auth-totp")
    old.stop()
    old.start()
    old.wait_ready()
    old.sql("INSERT INTO guacamole_connection (connection_name, protocol) VALUES ('kept', 'vnc')")
    old.stop()
    old.remove()

    new = launch(volume)
    assert new.sh("cat /config/.database-version").strip() == version
    assert enabled_extensions(new) == {f"guacamole-auth-jdbc-postgresql-{version}.jar"}
    api = Api(new.url)
    assert [c["name"] for c in api.get("connections").values()] == ["kept"]

    # Added to the schema in 1.6.0
    api.create_user("auditor", "password")
    api.patch("users/auditor/permissions", [{"op": "add", "path": "/systemPermissions", "value": "AUDIT"}])
    assert api.get("users/auditor/permissions")["systemPermissions"] == ["AUDIT"]
