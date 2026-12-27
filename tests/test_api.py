"""Users, permissions and connections, stored by the patched database extension."""

import pytest
import requests

from harness.api import Api
from harness.containers import wait_until


def test_default_user_is_administrator(api):
    assert api.login["username"] == "guacadmin"
    assert api.source == "postgresql"
    permissions = api.get("self/permissions")
    assert "ADMINISTER" in permissions["systemPermissions"]


@pytest.mark.parametrize("username, password", [("guacadmin", "wrong"), ("nobody", "guacadmin"), ("", "")])
def test_bad_credentials_are_refused(guacamole, username, password):
    response = requests.post(f"{guacamole.url}/api/tokens", data={"username": username, "password": password},
                             timeout=30)
    assert response.status_code == 403


def test_api_requires_a_token(guacamole):
    response = requests.get(f"{guacamole.url}/api/session/data/postgresql/users", timeout=30)
    assert response.status_code == 403


def test_token_is_invalid_after_logout(guacamole):
    session = Api(guacamole.url)
    session.get("users")
    session.logout()
    with pytest.raises(requests.HTTPError, match="403"):
        session.get("users")


def test_connection_lifecycle(api, name):
    group = api.post("connectionGroups", {"name": name, "type": "ORGANIZATIONAL", "parentIdentifier": "ROOT",
                                          "attributes": {}})["identifier"]
    connection = api.create_connection(name, "ssh", {"hostname": "example.invalid", "port": "22"}, parent=group)

    # Names must be unique within a group, which looks up connections by name
    with pytest.raises(requests.HTTPError, match="400"):
        api.create_connection(name, "ssh", parent=group)

    details = api.get(f"connections/{connection}")
    assert details["parentIdentifier"] == group
    assert api.get(f"connections/{connection}/parameters") == {"hostname": "example.invalid", "port": "22"}

    details["name"] = "renamed"
    details["parameters"] = {"hostname": "other.invalid"}
    api.put(f"connections/{connection}", details)
    assert api.get("connections")[connection]["name"] == "renamed"
    assert api.get(f"connections/{connection}/parameters") == {"hostname": "other.invalid"}

    tree = api.get(f"connectionGroups/{group}/tree")
    assert [c["identifier"] for c in tree["childConnections"]] == [connection]

    api.delete(f"connections/{connection}")
    assert connection not in api.get("connections")


def test_user_only_sees_granted_connections(guacamole, api, name):
    allowed, hidden = api.create_connection(f"{name}-a"), api.create_connection(f"{name}-b")
    api.create_user(name, "password")
    api.grant(name, allowed)

    user = Api(guacamole.url, name, "password")
    assert list(user.get("connections")) == [allowed]
    with pytest.raises(requests.HTTPError, match="40[34]"):
        user.get(f"connections/{hidden}")
    with pytest.raises(requests.HTTPError, match="403"):
        user.create_connection("not allowed")


def test_password_change(guacamole, api, name):
    api.create_user(name, "before")
    user = Api(guacamole.url, name, "before")
    api.patch(f"users/{name}/permissions", [{"op": "add", "path": f"/userPermissions/{name}", "value": "UPDATE"}])
    user.put(f"users/{name}/password", {"oldPassword": "before", "newPassword": "after"})
    Api(guacamole.url, name, "after")
    with pytest.raises(requests.HTTPError, match="403"):
        Api(guacamole.url, name, "before")


# The queries changed by patches/0001-last-active-subquery.patch

def add_connection_history(guacamole, connection, count=1):
    guacamole.sql(f"""
        INSERT INTO guacamole_connection_history (username, connection_id, connection_name, start_date, end_date)
        SELECT 'guacadmin', {connection}, 'x', to_timestamp(1000000000 + n), to_timestamp(1000000000 + n)
        FROM generate_series(1, {count}) n""")


def test_last_active_of_connections(guacamole, api, name):
    used, unused = api.create_connection(f"{name}-used"), api.create_connection(f"{name}-unused")
    add_connection_history(guacamole, used, 5)
    api.create_user(name, "password")
    api.grant(name, used)
    api.grant(name, unused)

    # Administrators and other users have queries of their own
    for session in (api, Api(guacamole.url, name, "password")):
        connections = session.get("connections")
        assert connections[used]["lastActive"] == 1000000005000
        assert connections[unused].get("lastActive") is None
    assert api.get(f"connections/{used}")["lastActive"] == 1000000005000


def test_last_active_of_users(guacamole, api, name):
    api.create_user(f"{name}-new", "password")
    api.create_user(name, "password")
    guacamole.sql(f"""
        INSERT INTO guacamole_user_history (user_id, username, start_date, end_date)
        SELECT user_id, name, to_timestamp(1000000000 + n), to_timestamp(1000000000 + n)
        FROM guacamole_user JOIN guacamole_entity USING (entity_id), generate_series(1, 5) n
        WHERE name = '{name}'""")
    users = api.get("users")
    assert users[name]["lastActive"] == 1000000005000
    assert users[f"{name}-new"].get("lastActive") is None
    assert api.get(f"users/{name}")["lastActive"] == 1000000005000


def test_listing_connections_does_not_read_the_entire_history(launch):
    rows = 20000
    guacamole = launch()
    api = Api(guacamole.url)
    connection = api.create_connection("busy")
    add_connection_history(guacamole, connection, rows)
    guacamole.sql("VACUUM ANALYZE guacamole_connection_history")

    def rows_read():
        return int(guacamole.sql("""
            SELECT seq_tup_read + (SELECT SUM(idx_tup_read) FROM pg_stat_user_indexes
                                   WHERE relname = 'guacamole_connection_history')
            FROM pg_stat_user_tables WHERE relname = 'guacamole_connection_history'"""))

    # Postgres only reports statistics at the end of a later query, so keep going
    before = rows_read()

    def list_connections():
        assert api.get("connections")[connection]["lastActive"] == (1000000000 + rows) * 1000
        return rows_read() - before

    assert wait_until(list_connections, interval=0.6, message="statistics") < rows / 10


# The queries changed by patches/0002-history-search.patch and 0003-identifier-lists.patch

@pytest.fixture(scope="module")
def history(guacamole, api):
    """More history than a search looks through before it turns to the indexes."""
    rare, common = api.create_connection("search-rare"), api.create_connection("search-common")
    api.create_connection("search-unused")
    for user in ("search-alice", "search-bob"):
        api.create_user(user, "password")
    guacamole.sql(f"""
        INSERT INTO guacamole_connection_history
            (user_id, username, connection_id, connection_name, start_date, end_date)
        SELECT user_id, name, CASE WHEN n % 1000 = 0 THEN {rare} ELSE {common} END, 'x',
               to_timestamp(1100000000 + n), to_timestamp(1100000000 + n)
        FROM generate_series(1, 12000) n
        JOIN guacamole_entity ON name = CASE WHEN n <= 3 THEN 'search-alice' ELSE 'search-bob' END
        JOIN guacamole_user USING (entity_id);
        INSERT INTO guacamole_user_history (user_id, username, start_date, end_date)
        SELECT user_id, name, to_timestamp(1100000000 + n), to_timestamp(1100000000 + n)
        FROM generate_series(1, 12000) n
        JOIN guacamole_entity ON name = CASE WHEN n <= 3 THEN 'search-alice' ELSE 'search-bob' END
        JOIN guacamole_user USING (entity_id);
        ANALYZE""")


def search(api, path, *terms, order="-startDate"):
    """Returns when each match started, in seconds after the first record of the history fixture."""
    records = api.get(path, contains=list(terms), order=order)
    return [r["startDate"] // 1000 - 1100000000 for r in records]


@pytest.mark.parametrize("terms, expected", [
    (["search-rare"], list(range(12000, 0, -1000))),
    (["search-common"], [n for n in range(12000, 0, -1) if n % 1000][:1000]),
    (["search-unused"], []),
    (["search-alice"], [3, 2, 1]),
    (["search-common", "search-alice"], [3, 2, 1]),
    (["search-rare", "search-alice"], []),
    (["2004-11-09", "search-rare"], list(range(12000, 0, -1000))),
    (["2004-11-10"], []),
])
def test_search_connection_history(api, history, terms, expected):
    assert search(api, "history/connections", *terms) == expected


def test_search_connection_history_oldest_first(api, history):
    assert search(api, "history/connections", "search-rare", order="startDate") == list(range(1000, 12001, 1000))


@pytest.mark.parametrize("terms, expected", [
    (["search-alice"], [3, 2, 1]),
    (["search-bob"], list(range(12000, 11000, -1))),
    (["search-nobody"], []),
    (["2004-11-09", "search-alice"], [3, 2, 1]),
])
def test_search_login_history(api, history, terms, expected):
    assert search(api, "history/users", *terms) == expected


def test_login_history_of_a_user(api, history):
    assert search(api, "users/search-alice/history") == [3, 2, 1]


def test_login_history_uses_the_index(guacamole, history):
    plan = guacamole.sql("EXPLAIN SELECT * FROM guacamole_user_history WHERE username = 'search-alice'")
    assert "guacamole_user_history_username_start_date" in plan


@pytest.mark.parametrize("path", ["connections", "connectionGroups"])
@pytest.mark.parametrize("identifier", ["1,2", "abc", "999999999", "{1}"])
def test_invalid_identifiers_are_not_found(api, path, identifier):
    with pytest.raises(requests.HTTPError, match="404"):
        api.get(f"{path}/{identifier}")
