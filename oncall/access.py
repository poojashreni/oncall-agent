"""The only way to the cluster: "get" requests with the read-only account."""

import base64
import json
import ssl
from pathlib import Path

import httpx

ACCESS_FILE = Path(__file__).parents[1] / ".access" / "reader.json"
RENEW = "run scripts/reader-access.sh"


class AccessError(Exception):
    """The cluster cannot be reached or does not let us in."""


class Cluster:
    def __init__(self, client: httpx.Client):
        self._client = client

    def get(self, path: str, **params) -> httpx.Response:
        try:
            response = self._client.get(path, params=params)
        except httpx.HTTPError as error:
            raise AccessError(f"the cluster does not answer ({type(error).__name__})") from error
        if response.status_code in (401, 403):
            raise AccessError(f"access refused, perhaps it has expired: {RENEW}")
        return response


def connect() -> Cluster:
    if not ACCESS_FILE.exists():
        raise AccessError(f"no access file yet: {RENEW}")
    access = json.loads(ACCESS_FILE.read_text())
    client = httpx.Client(
        base_url=access["server"],
        headers={"Authorization": f"Bearer {access['token']}"},
        verify=ssl.create_default_context(cadata=base64.b64decode(access["ca"]).decode()),
        timeout=10,
    )
    return Cluster(client)
