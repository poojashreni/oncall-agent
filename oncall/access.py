"""The way to the cluster. The reader account can only look, the fixer can change a little."""

import base64
import json
import ssl
from pathlib import Path
from typing import Literal

import httpx

ACCESS_FOLDER = Path(__file__).parents[1] / ".access"
RENEW = "run scripts/agent-access.sh"


class AccessError(Exception):
    """The cluster cannot be reached or does not let us in."""


class Cluster:
    def __init__(self, client: httpx.Client):
        self._client = client

    def get(self, path: str, **params) -> httpx.Response:
        return self._send("GET", path, params=params)

    def patch(self, path: str, change: dict) -> httpx.Response:
        """Change only the named parts. Kubernetes refuses this for the reader account."""
        headers = {"Content-Type": "application/strategic-merge-patch+json"}
        return self._send("PATCH", path, headers=headers, content=json.dumps(change))

    def _send(self, method: str, path: str, **details) -> httpx.Response:
        try:
            response = self._client.request(method, path, **details)
        except httpx.HTTPError as error:
            raise AccessError(f"the cluster does not answer ({type(error).__name__})") from error
        if response.status_code in (401, 403):
            raise AccessError(f"access refused, perhaps it has expired: {RENEW}")
        return response


def connect(account: Literal["reader", "fixer"] = "reader") -> Cluster:
    file = ACCESS_FOLDER / f"{account}.json"
    if not file.exists():
        raise AccessError(f"no access file yet: {RENEW}")
    access = json.loads(file.read_text())
    client = httpx.Client(
        base_url=access["server"],
        headers={"Authorization": f"Bearer {access['token']}"},
        verify=ssl.create_default_context(cadata=base64.b64decode(access["ca"]).decode()),
        timeout=10,
    )
    return Cluster(client)
