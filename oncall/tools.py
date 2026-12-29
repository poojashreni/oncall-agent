"""What the agent can look at. Every answer is short, and secret values are removed."""

import json
import math
from datetime import UTC, datetime, timedelta
from typing import Literal

from oncall.access import Cluster
from oncall.redact import HIDDEN, SECRET_NAME, redact

SHOP = "/api/v1/namespaces/shop"
APPS = "/apis/apps/v1/namespaces/shop"
PROMETHEUS = "/api/v1/namespaces/monitoring/services/prometheus:9090/proxy"
JAEGER = "/api/v1/namespaces/monitoring/services/jaeger:16686/proxy"

MAX_LOG_CHARS = 8_000
MAX_EVENTS = 30
POINTS = 20
OLD_SECONDS = 90
SLOW = "0.5s"

Metric = Literal["requests_per_second", "error_share", "response_time_p95", "memory", "cpu"]
TraceKind = Literal["failed", "slow"]

_REQUESTS = "http_server_request_duration_seconds"
# metric -> (unit, query)
_QUERIES = {
    "requests_per_second": ("requests/s", f'sum(rate({_REQUESTS}_count{{job="%s"}}[1m]))'),
    "error_share": (
        "share of requests that failed with 5xx, 0 to 1",
        # "or 0 * ..." gives a real zero when there are requests but no errors.
        f'(sum(rate({_REQUESTS}_count{{job="%s",http_response_status_code=~"5.."}}[1m]))'
        f' or 0 * sum(rate({_REQUESTS}_count{{job="%s"}}[1m])))'
        f' / sum(rate({_REQUESTS}_count{{job="%s"}}[1m]))',
    ),
    "response_time_p95": (
        "seconds, estimated",
        f'histogram_quantile(0.95, sum by (le) (rate({_REQUESTS}_bucket{{job="%s"}}[1m])))',
    ),
    "memory": (
        "MiB, the copy that uses most",
        # max: the limit is per copy, and during a restart the old and the new one both count
        'max(container_memory_working_set_bytes{namespace="shop",container="%s"}) / 1048576',
    ),
    "cpu": (
        "CPU cores, the copy that uses most",
        "max(sum by (pod) "
        '(rate(container_cpu_usage_seconds_total{namespace="shop",container="%s"}[1m])))',
    ),
}


class ToolProblem(Exception):
    """A mistake in the question. The message tells the agent how to ask better."""


class Tools:
    def __init__(self, cluster: Cluster):
        self._cluster = cluster

    def list_services(self) -> dict:
        services = []
        for deployment in self._items(f"{APPS}/deployments"):
            name = deployment["metadata"]["name"]
            container = _container(deployment)
            wanted = deployment["spec"]["replicas"]
            pods = self._pods(name)
            services.append(
                {
                    "name": name,
                    "wanted": wanted,
                    "ready": deployment["status"].get("readyReplicas", 0),
                    "restarts": sum(_status(pod).get("restartCount", 0) for pod in pods),
                    "image": container["image"],
                    "problem": _problem(wanted, pods),
                }
            )
        return {"services": services}

    def get_service_details(self, service: str) -> dict:
        deployment = self._deployment(service)
        container = _container(deployment)
        pods = self._pods(service)
        status = _status(pods[0]) if pods else {}
        stopped = status.get("lastState", {}).get("terminated", {})
        network = self._cluster.get(f"{SHOP}/services/{service}")
        ports = network.json()["spec"]["ports"] if network.is_success else []
        resources = container.get("resources", {})
        limits, history = resources.get("limits", {}), self._history(service)
        images = (c["image"] for c in history if c["image"] != container["image"])
        earlier_limits: list[dict] = []
        for older in history:
            known = older.get("resources", {}).get("limits", {})
            if known not in (limits, *earlier_limits):
                earlier_limits.append(known)
        return {
            "name": service,
            "image": container["image"],
            "previous_image": next(images, None),
            "last_changed": _last_changed(deployment),
            "wanted": deployment["spec"]["replicas"],
            "ready": deployment["status"].get("readyReplicas", 0),
            "problem": _problem(deployment["spec"]["replicas"], pods),
            "restarts": status.get("restartCount", 0),
            "last_stop": {
                "reason": stopped.get("reason"),
                "exit_code": stopped.get("exitCode"),
                "at": stopped.get("finishedAt"),
            }
            if stopped
            else None,
            "command": redact(
                " ".join([*container.get("command", []), *container.get("args", [])])
            ),
            "settings": {e["name"]: _setting(e) for e in container.get("env", [])},
            "limits": limits,
            "earlier_limits": earlier_limits,
            "requests": resources.get("requests", {}),
            "container_ports": [p["containerPort"] for p in container.get("ports", [])],
            "service_ports": [
                {"port": p["port"], "goes_to": p.get("targetPort", p["port"])} for p in ports
            ],
            "health_checks": {
                kind: show_check(container[f"{kind}Probe"])
                for kind in ("startup", "readiness", "liveness")
                if f"{kind}Probe" in container
            },
        }

    def get_events(self, service: str | None = None, minutes: int = 15) -> dict:
        if service:
            self._deployment(service)
        since = datetime.now(UTC) - timedelta(minutes=minutes)
        found = []
        for event in self._items(f"{SHOP}/events"):
            at = event.get("lastTimestamp") or event.get("eventTime")
            target = event["involvedObject"]
            if not at or datetime.fromisoformat(at) < since:
                continue
            if (
                service
                and target["name"] != service
                and not target["name"].startswith(f"{service}-")
            ):
                continue
            found.append(
                {
                    "at": at,
                    "type": event.get("type"),
                    "reason": event.get("reason"),
                    "object": f"{target['kind']} {target['name']}",
                    "message": redact(event.get("message") or "")[:300],
                    "count": event.get("count") or 1,
                }
            )
        found.sort(key=lambda event: event["at"])
        return {"events": found[-MAX_EVENTS:], "minutes": minutes}

    def get_logs(self, service: str, lines: int = 50, before_restart: bool = False) -> dict:
        self._deployment(service)
        pods = self._pods(service)
        if not pods:
            return {"log": "", "note": f"{service} has no pod right now, so there is no log"}
        name = pods[0]["metadata"]["name"]
        params = {"container": service, "tailLines": lines, "previous": before_restart}
        response = self._cluster.get(f"{SHOP}/pods/{name}/log", **params)
        if response.is_error:
            return {"log": "", "note": redact(_message(response))}
        note = None
        if not before_restart and _status(pods[0]).get("restartCount", 0):
            note = "This pod has restarted. Use before_restart=true to see why it stopped."
        return {"log": redact(response.text)[-MAX_LOG_CHARS:], "note": note}

    def get_metrics(self, service: str, metric: Metric, minutes: int = 10) -> dict:
        deployment = self._deployment(service)
        unit, query = _QUERIES[metric]
        end = datetime.now(UTC).timestamp()
        response = self._cluster.get(
            f"{PROMETHEUS}/api/v1/query_range",
            query=query.replace("%s", service),
            start=end - minutes * 60,
            end=end,
            step=max(10, minutes * 60 // POINTS),
        )
        if response.is_error:
            raise ToolProblem(f"the metrics are not available: {_message(response)}")
        series = response.json()["data"]["result"]
        values = [
            (at, float(value))
            for at, value in (series[0]["values"] if series else [])
            if math.isfinite(float(value))
        ]
        points = [
            {"at": datetime.fromtimestamp(at, UTC).strftime("%H:%M:%S"), "value": round(value, 3)}
            for at, value in values
        ]
        answer = {"service": service, "metric": metric, "unit": unit, "points": points}
        limit = _container(deployment).get("resources", {}).get("limits", {}).get(metric)
        if limit:
            answer["limit"] = _mib(limit) if metric == "memory" else _cores(limit)
        if not points:
            answer["note"] = (
                "No data. This is not the same as zero: the service may be down, get no requests, "
                "or not report this metric."
            )
        elif end - values[-1][0] > OLD_SECONDS:
            answer["note"] = f"The last value is from {points[-1]['at']} UTC. Nothing newer exists."
        return answer

    def get_traces(
        self, kind: TraceKind, service: str = "storefront", minutes: int = 10, limit: int = 3
    ) -> dict:
        self._deployment(service)
        now = datetime.now(UTC)
        params = {
            "query.service_name": service,
            "query.start_time_min": _nano(now - timedelta(minutes=minutes)),
            "query.start_time_max": _nano(now),
            "query.num_traces": limit,
        }
        if kind == "failed":
            params["query.attributes"] = json.dumps({"error": "true"})
        else:
            params["query.duration_min"] = SLOW
        response = self._cluster.get(f"{JAEGER}/api/v3/traces", **params)
        if response.status_code == 404:
            return {"traces": [], "note": f"no {kind} requests in the last {minutes} minutes"}
        if response.is_error:
            raise ToolProblem(f"the traces are not available: {_message(response)}")
        return {"traces": _traces(response.json())}

    # --- helpers that read the cluster ---

    def _items(self, path: str, **params) -> list[dict]:
        response = self._cluster.get(path, **params)
        if response.is_error:
            raise ToolProblem(f"Kubernetes could not answer: {_message(response)}")
        return response.json()["items"]

    def _deployment(self, service: str) -> dict:
        deployments = {d["metadata"]["name"]: d for d in self._items(f"{APPS}/deployments")}
        if service not in deployments:
            raise ToolProblem(f"unknown service, choose one of: {', '.join(sorted(deployments))}")
        return deployments[service]

    def _pods(self, service: str) -> list[dict]:
        """Pods of a service, the newest first."""
        pods = self._items(f"{SHOP}/pods", labelSelector=f"app={service}")
        return sorted(pods, key=lambda p: p["metadata"]["creationTimestamp"], reverse=True)

    def _history(self, service: str) -> list[dict]:
        """The container as it was in every version still known, the newest first."""
        sets = self._items(f"{APPS}/replicasets", labelSelector=f"app={service}")
        return [_container(s) for s in newest_first(sets)]


def newest_first(replica_sets: list[dict]) -> list[dict]:
    """Sorted by revision. Not by age: going back to an old version reuses its old entry."""

    def revision(item: dict) -> int:
        notes = item["metadata"].get("annotations", {})
        return int(notes.get("deployment.kubernetes.io/revision", 0))

    return sorted(replica_sets, key=revision, reverse=True)


def _last_changed(deployment: dict) -> str | None:
    conditions = {c["type"]: c for c in deployment["status"].get("conditions", [])}
    return conditions.get("Progressing", {}).get("lastUpdateTime")


def _container(workload: dict) -> dict:
    return workload["spec"]["template"]["spec"]["containers"][0]


def _status(pod: dict) -> dict:
    return (pod["status"].get("containerStatuses") or [{}])[0]


def _problem(wanted: int, pods: list[dict]) -> str | None:
    if wanted == 0:
        return "no copy is wanted (scaled to 0)"
    if not pods:
        return "no pod exists"
    status = _status(pods[0])
    if status.get("ready"):
        return None
    waiting = status.get("state", {}).get("waiting", {}).get("reason")
    stopped = status.get("lastState", {}).get("terminated", {}).get("reason")
    problem = waiting or "running but not ready"
    return f"{problem}, last stopped because: {stopped}" if stopped else problem


def _setting(entry: dict) -> str:
    if "valueFrom" in entry:
        secret = entry["valueFrom"].get("secretKeyRef")
        return f"(from secret {secret['name']})" if secret else "(from the cluster)"
    if SECRET_NAME.search(entry["name"]):
        return HIDDEN
    return redact(entry.get("value", ""))


def show_check(probe: dict) -> str:
    if "httpGet" in probe:
        return f"GET {probe['httpGet'].get('path', '/')} on port {probe['httpGet']['port']}"
    if "exec" in probe:
        return redact(" ".join(probe["exec"]["command"]))
    return "other"


def _message(response) -> str:
    try:
        return str(response.json().get("message", response.status_code))[:300]
    except ValueError:
        return f"status {response.status_code}"


def _mib(quantity: str) -> float:
    units = {"Ki": 1 / 1024, "Mi": 1, "Gi": 1024}
    unit = quantity[-2:]
    if unit in units:
        return float(quantity[:-2]) * units[unit]
    return float(quantity) / 1048576


def _cores(quantity: str) -> float:
    return float(quantity[:-1]) / 1000 if quantity.endswith("m") else float(quantity)


def _nano(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _traces(answer: dict) -> list[dict]:
    """Turn OpenTelemetry's nested format into a few ordered steps per request."""
    by_trace: dict[str, dict[str, dict]] = {}
    for resource in answer.get("result", {}).get("resourceSpans", []):
        service = _attributes(resource["resource"]).get("service.name", "?")
        for scope in resource["scopeSpans"]:
            for span in scope["spans"]:
                span["service"] = service
                by_trace.setdefault(span["traceId"], {})[span["spanId"]] = span
    traces = []
    for trace_id, spans in by_trace.items():
        ordered = sorted(spans.values(), key=lambda s: int(s["startTimeUnixNano"]))
        steps = [_step(span, spans) for span in ordered if span.get("kind") != 1]  # 1: internal
        traces.append({"trace_id": trace_id, "steps": steps})
    return traces


def _step(span: dict, spans: dict[str, dict]) -> dict:
    values = _attributes(span)
    depth, parent = 0, span.get("parentSpanId")
    while parent in spans:
        depth, parent = depth + 1, spans[parent].get("parentSpanId")
    errors = [_attributes(e).get("exception.message") for e in span.get("events", [])]
    step = {
        "service": span["service"],
        "step": span["name"],
        "depth": depth,
        "ms": (int(span["endTimeUnixNano"]) - int(span["startTimeUnixNano"])) // 1_000_000,
        "calls": values.get("server.address"),
        "status": values.get("http.response.status_code"),
        "query": values.get("db.statement"),
        "error": redact(next(filter(None, errors), "") or span["status"].get("message", ""))[:300],
    }
    return {key: value for key, value in step.items() if value not in (None, "")}


def _attributes(thing: dict) -> dict[str, str]:
    return {a["key"]: str(next(iter(a["value"].values()))) for a in thing.get("attributes", [])}
