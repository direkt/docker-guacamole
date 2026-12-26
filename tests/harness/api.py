"""A client for the REST API that the web interface uses."""

import requests


class Api:
    def __init__(self, url, username="guacadmin", password="guacadmin"):
        self.url = url
        response = requests.post(f"{url}/api/tokens", timeout=30,
                                 data={"username": username, "password": password})
        response.raise_for_status()
        self.login = response.json()
        self.token = self.login["authToken"]
        self.source = self.login["dataSource"]

    def request(self, method, path, **kwargs):
        response = requests.request(method, f"{self.url}/api/session/data/{self.source}/{path}", timeout=30,
                                    headers={"Guacamole-Token": self.token}, **kwargs)
        response.raise_for_status()
        return response.json() if response.content else None

    def get(self, path, **params):
        return self.request("GET", path, params=params)

    def post(self, path, body):
        return self.request("POST", path, json=body)

    def put(self, path, body):
        return self.request("PUT", path, json=body)

    def patch(self, path, body):
        return self.request("PATCH", path, json=body)

    def delete(self, path):
        return self.request("DELETE", path)

    def logout(self):
        requests.delete(f"{self.url}/api/session", timeout=30,
                        headers={"Guacamole-Token": self.token}).raise_for_status()

    def create_connection(self, name, protocol="vnc", parameters=None, parent="ROOT"):
        return self.post("connections", {
            "name": name, "protocol": protocol, "parentIdentifier": parent,
            "parameters": parameters or {}, "attributes": {},
        })["identifier"]

    def create_user(self, username, password):
        self.post("users", {"username": username, "password": password, "attributes": {}})

    def grant(self, username, connection, permission="READ"):
        self.patch(f"users/{username}/permissions", [
            {"op": "add", "path": f"/connectionPermissions/{connection}", "value": permission}])
