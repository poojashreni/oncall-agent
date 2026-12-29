"""The fix runner: a short list of repairs, done only after a person has approved.

The agent asks for a Fix. prepare() turns it into one exact Change, which a person can read and
approve. apply() does exactly that change, or nothing if the shop is different by then.
"""

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from typing import Literal

from pydantic import BaseModel, Field

from oncall.access import Cluster
from oncall.redact import SECRET_NAME
from oncall.tools import APPS, SHOP, newest_first, show_check

SERVICES = ("storefront", "catalog", "orders")
WITH_PASSWORD = ("catalog", "orders")
MISSING = "(missing)"
# resource -> (smallest, largest, unit)
CHECKS = ("startup", "readiness", "liveness")
LIMITS = {"memory": (64, 512, "Mi"), "cpu": (100, 1000, "m")}

Kind = Literal[
    "restore_password",
    "restore_setting",
    "roll_back_version",
    "correct_port",
    "restore_health_check",
    "set_replicas",
    "set_limit",
    "restart",
]


class Fix(BaseModel):
    """One repair. Give only the extra fields that the kind needs."""

    kind: Kind
    service: str
    setting: str | None = Field(None, description="restore_setting: name of the setting")
    replicas: int | None = Field(None, description="set_replicas: number of copies, 1 to 3")
    resource: Literal["memory", "cpu"] | None = Field(None, description="set_limit only")
    value: str | None = Field(
        None,
        description="set_limit: for example 160Mi or 500m. Take the earlier limit that worked. "
        "If none is known, at least 1.5 times the normal use",
    )


class FixProblem(Exception):
    """The fix is not possible. The message says why, for the agent and for people."""


@dataclass(frozen=True)
class Change:
    kind: str
    service: str
    what: str
    before: str
    after: str

    @property
    def id(self) -> str:
        """Belongs to exactly this change. A person approves this id and nothing else."""
        return hashlib.sha256(json.dumps(asdict(self)).encode()).hexdigest()[:8]

    def __str__(self) -> str:
        return f"{self.service}: {self.what}, from {self.before} to {self.after}"


class FixRunner:
    def __init__(self, cluster: Cluster):
        self._cluster = cluster

    def prepare(self, fix: Fix) -> Change:
        """Changes nothing. Raises FixProblem if the fix makes no sense."""
        if fix.service not in SERVICES:
            raise FixProblem(f"only these services can be changed: {', '.join(SERVICES)}")
        what, after = getattr(self, f"_{fix.kind}")(fix)
        before = self._now(fix.kind, fix.service, what)
        if before == after:
            raise FixProblem(f"{what} of {fix.service} is already {after}")
        return Change(fix.kind, fix.service, what, before, after)

    def apply(self, change: Change, incident: str) -> None:
        """Safe to run twice: every step sets a value, and a second time it is the same value."""
        now = self._now(change.kind, change.service, change.what)
        if now not in (change.before, change.after):
            raise FixProblem(f"the shop has changed since: {change.what} is now {now}")
        inside: dict = {"name": change.service}
        if change.kind == "restore_password":
            secret = {"data": {"password": self._password("shop-db")}}
            self._patch(f"{SHOP}/secrets/{change.service}-db", secret)
        elif change.kind == "set_replicas":
            self._patch_service(change.service, {"replicas": int(change.after)})
            return
        elif change.kind == "correct_port":
            ports = [{"port": self._entry(change.service)["port"], "targetPort": int(change.after)}]
            self._patch(f"{SHOP}/services/{change.service}", {"spec": {"ports": ports}})
            return
        elif change.kind == "restore_health_check":
            path, port = re.fullmatch(r"GET (\S+) on port (\d+)", change.after).groups()
            check = {"httpGet": {"path": path, "port": int(port)}}
            inside[f"{change.what.split()[0]}Probe"] = check
        elif change.kind == "restore_setting":
            inside["env"] = [{"name": change.what, "value": change.after}]
        elif change.kind == "roll_back_version":
            inside["image"] = change.after
        elif change.kind == "set_limit":
            inside["resources"] = {"limits": {change.what.split()[0]: change.after}}
        template: dict = {"spec": {"containers": [inside]}}
        if change.kind in ("restart", "restore_password"):
            # A new note makes Kubernetes restart the service. The same note does nothing.
            template = {"metadata": {"annotations": {"restarted-for": f"{incident}-{change.id}"}}}
        self._patch_service(change.service, {"template": template})

    # --- one function per kind: what is changed, and to which value ---

    def _restore_password(self, fix: Fix) -> tuple[str, str]:
        if fix.service not in WITH_PASSWORD:
            raise FixProblem(f"only these have a database password: {', '.join(WITH_PASSWORD)}")
        return "database password", "the correct one"

    def _restore_setting(self, fix: Fix) -> tuple[str, str]:
        if not fix.setting:
            raise FixProblem("say which setting to restore")
        if SECRET_NAME.search(fix.setting):
            raise FixProblem("for a password use restore_password")
        current, history = self._container(fix.service), self._history(fix.service)
        # Logs often write catalog_url for the setting CATALOG_URL.
        names = {e["name"] for c in (current, *history) for e in c.get("env", [])}
        same = (n for n in sorted(names) if n.lower() == fix.setting.lower())
        name = fix.setting if fix.setting in names else next(same, fix.setting)
        now = self._setting(current, name)
        for older in history:
            value = self._setting(older, name)
            if value not in (MISSING, now):
                return name, value
        raise FixProblem(f"no earlier value of {fix.setting} is known")

    def _roll_back_version(self, fix: Fix) -> tuple[str, str]:
        now = self._container(fix.service)["image"]
        for older in self._history(fix.service):
            if older["image"] != now:
                return "version", older["image"]
        raise FixProblem(f"no earlier version of {fix.service} is known")

    def _correct_port(self, fix: Fix) -> tuple[str, str]:
        ports = self._container(fix.service).get("ports", [])
        if len(ports) != 1:
            raise FixProblem(f"it is not clear on which port {fix.service} listens")
        return "port that gets the requests", str(ports[0]["containerPort"])

    def _restore_health_check(self, fix: Fix) -> tuple[str, str]:
        now = self._container(fix.service)
        for older in self._history(fix.service):
            for kind in CHECKS:
                before, after = (self._check(c, kind) for c in (now, older))
                if before != after and after.startswith("GET"):
                    return f"{kind} check", after
        raise FixProblem(f"no earlier health check of {fix.service} is different")

    def _set_replicas(self, fix: Fix) -> tuple[str, str]:
        if fix.replicas is None or not 1 <= fix.replicas <= 3:
            raise FixProblem("the number of copies must be 1 to 3")
        return "number of copies", str(fix.replicas)

    def _set_limit(self, fix: Fix) -> tuple[str, str]:
        if fix.resource is None:
            raise FixProblem("say which limit to change: memory or cpu")
        smallest, largest, unit = LIMITS[fix.resource]
        number = (fix.value or "").removesuffix(unit)
        if not number.isdecimal() or not smallest <= int(number) <= largest:
            raise FixProblem(f"{fix.resource} must be {smallest}{unit} to {largest}{unit}")
        return f"{fix.resource} limit", f"{int(number)}{unit}"

    def _restart(self, fix: Fix) -> tuple[str, str]:
        return "run", "restarted"

    # --- reading and writing ---

    def _now(self, kind: str, service: str, what: str) -> str:
        if kind == "restart":
            return "running"
        if kind == "restore_password":
            right = self._password(f"{service}-db") == self._password("shop-db")
            return "the correct one" if right else "a wrong one"
        if kind == "set_replicas":
            return str(self._deployment(service)["spec"]["replicas"])
        if kind == "correct_port":
            entry = self._entry(service)
            return str(entry.get("targetPort", entry["port"]))
        container = self._container(service)
        if kind == "restore_health_check":
            return self._check(container, what.split()[0])
        if kind == "restore_setting":
            return self._setting(container, what)
        if kind == "roll_back_version":
            return container["image"]
        return container.get("resources", {}).get("limits", {}).get(what.split()[0], MISSING)

    def _deployment(self, service: str) -> dict:
        return self._read(f"{APPS}/deployments/{service}")

    def _entry(self, service: str) -> dict:
        """The port under which other services reach this one."""
        return self._read(f"{SHOP}/services/{service}")["spec"]["ports"][0]

    @staticmethod
    def _check(container: dict, kind: str) -> str:
        probe = container.get(f"{kind}Probe")
        return show_check(probe) if probe else MISSING

    def _container(self, service: str) -> dict:
        return self._deployment(service)["spec"]["template"]["spec"]["containers"][0]

    def _history(self, service: str) -> list[dict]:
        sets = self._read(f"{APPS}/replicasets", labelSelector=f"app={service}")["items"]
        return [s["spec"]["template"]["spec"]["containers"][0] for s in newest_first(sets)]

    def _password(self, secret: str) -> str:
        return self._read(f"{SHOP}/secrets/{secret}")["data"]["password"]

    @staticmethod
    def _setting(container: dict, name: str) -> str:
        values = {e["name"]: e.get("value", MISSING) for e in container.get("env", [])}
        return values.get(name, MISSING)

    def _read(self, path: str, **params) -> dict:
        response = self._cluster.get(path, **params)
        if response.is_error:
            raise FixProblem(f"Kubernetes could not answer: status {response.status_code}")
        return response.json()

    def _patch_service(self, service: str, spec: dict) -> None:
        self._patch(f"{APPS}/deployments/{service}", {"spec": spec})

    def _patch(self, path: str, change: dict) -> None:
        response = self._cluster.patch(path, change)
        if response.is_error:
            raise FixProblem(f"Kubernetes refused the change: status {response.status_code}")
