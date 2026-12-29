from datetime import UTC, datetime, timedelta

import httpx
import pytest

from oncall.access import AccessError, Cluster
from oncall.redact import redact
from oncall.tools import ToolProblem, Tools

NOW = datetime.now(UTC)


def ago(minutes):
    return (NOW - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


DEPLOYMENT = {
    "metadata": {
        "name": "catalog",
        "annotations": {"kubectl.kubernetes.io/last-applied-configuration": "HEALTHY-SETTINGS"},
    },
    "spec": {
        "replicas": 1,
        "template": {
            "spec": {
                "containers": [
                    {
                        "name": "catalog",
                        "image": "oncall-shop:v2",
                        "ports": [{"containerPort": 8000}],
                        "env": [
                            {"name": "DB_HOST", "value": "db"},
                            {"name": "API_TOKEN", "value": "abc123"},
                            {
                                "name": "DB_PASSWORD",
                                "valueFrom": {"secretKeyRef": {"name": "catalog-db", "key": "p"}},
                            },
                        ],
                        "resources": {"limits": {"memory": "48Mi", "cpu": "500m"}},
                    }
                ]
            }
        },
    },
    "status": {},
}
POD = {
    "metadata": {"name": "catalog-1-a", "creationTimestamp": ago(3)},
    "spec": {},
    "status": {
        "phase": "Running",
        "containerStatuses": [
            {
                "ready": False,
                "restartCount": 4,
                "state": {"waiting": {"reason": "CrashLoopBackOff"}},
                "lastState": {"terminated": {"reason": "OOMKilled", "exitCode": 137}},
            }
        ],
    },
}
SERVICE = {"spec": {"ports": [{"port": 8000, "targetPort": 8000}]}}


def replica_set(image, revision, memory="48Mi"):
    container = {"image": image, "resources": {"limits": {"memory": memory, "cpu": "500m"}}}
    template = {"spec": {"containers": [container]}}
    return {
        "metadata": {"annotations": {"deployment.kubernetes.io/revision": str(revision)}},
        "spec": {"template": template},
    }


def event(name, minutes, reason="BackOff"):
    return {
        "involvedObject": {"kind": "Pod", "name": name},
        "lastTimestamp": ago(minutes),
        "type": "Warning",
        "reason": reason,
        "message": "m",
        "count": 2,
    }


def tools(**answers) -> Tools:
    """Tools on a fake cluster. Keys are the last part of the address."""
    known = {
        "deployments": {"items": [DEPLOYMENT]},
        "pods": {"items": [POD]},
        "catalog": SERVICE,
        "replicasets": {
            "items": [
                replica_set("oncall-shop:v0", 9),
                replica_set("oncall-shop:v1", 10),
                replica_set("oncall-shop:v2", 11),
            ]
        },
        "events": {"items": []},
    } | answers

    def handler(request):
        answer = known[request.url.path.rsplit("/", 1)[-1]]
        if isinstance(answer, httpx.Response):
            return answer
        return httpx.Response(200, **{"text" if isinstance(answer, str) else "json": answer})

    client = httpx.Client(base_url="https://cluster", transport=httpx.MockTransport(handler))
    return Tools(Cluster(client))


def test_list_services_shows_what_is_wrong():
    (service,) = tools().list_services()["services"]
    assert (service["name"], service["wanted"], service["ready"]) == ("catalog", 1, 0)
    assert service["restarts"] == 4
    assert service["problem"] == "CrashLoopBackOff, last stopped because: OOMKilled"


def test_service_switched_off_is_visible():
    off = DEPLOYMENT | {"spec": DEPLOYMENT["spec"] | {"replicas": 0}}
    fake = tools(deployments={"items": [off]}, pods={"items": []})
    assert fake.list_services()["services"][0]["problem"] == "no copy is wanted (scaled to 0)"
    assert fake.get_logs("catalog")["log"] == ""
    assert "no pod" in fake.get_logs("catalog")["note"]


def test_details_hide_secrets_and_the_healthy_settings():
    details = tools().get_service_details("catalog")
    settings = details["settings"]
    assert settings["DB_HOST"] == "db"
    assert settings["DB_PASSWORD"] == "(from secret catalog-db)"
    assert "abc123" not in str(details)
    assert "HEALTHY-SETTINGS" not in str(details)
    assert details["limits"]["memory"] == "48Mi"
    assert details["previous_image"] == "oncall-shop:v1"


def test_details_show_earlier_limits_the_newest_first():
    history = [replica_set("x", n, m) for n, m in enumerate(["160Mi", "64Mi", "160Mi", "48Mi"])]
    details = tools(replicasets={"items": history}).get_service_details("catalog")
    assert [limits["memory"] for limits in details["earlier_limits"]] == ["160Mi", "64Mi"]


def test_unknown_service_lists_the_right_names():
    with pytest.raises(ToolProblem, match="catalog"):
        tools().get_logs("payments")


def test_events_are_recent_and_for_one_service():
    items = [event("catalog-1-a", 2), event("catalog-0-z", 50), event("orders-1", 1)]
    found = tools(events={"items": items}).get_events("catalog", minutes=15)["events"]
    assert [e["object"] for e in found] == ["Pod catalog-1-a"]


def test_logs_are_limited_and_redacted():
    text = "x" * 20_000 + '\n{"password": "hunter2"} last line'
    log = tools(log=text).get_logs("catalog")["log"]
    assert len(log) <= 8_000
    assert log.endswith("last line")
    assert "hunter2" not in log


def test_pod_that_never_started_has_no_log_but_a_note():
    refused = httpx.Response(400, json={"message": "container is waiting to start: ErrImagePull"})
    answer = tools(log=refused).get_logs("catalog")
    assert answer["log"] == ""
    assert "ErrImagePull" in answer["note"]


def test_no_data_is_not_zero():
    empty = {"data": {"result": []}}
    answer = tools(query_range=empty).get_metrics("catalog", "error_share")
    assert answer["points"] == []
    assert "not the same as zero" in answer["note"]


def test_metrics_drop_invalid_numbers_and_show_the_limit():
    values = [[1_800_000_000, "NaN"], [1_800_000_030, "48"]]
    answer = tools(query_range={"data": {"result": [{"values": values}]}})
    memory = answer.get_metrics("catalog", "memory")
    assert [p["value"] for p in memory["points"]] == [48.0]
    assert (memory["unit"], memory["limit"]) == ("MiB, the copy that uses most", 48.0)


@pytest.mark.parametrize("age_seconds, old", [(5, False), (300, True)])
def test_old_numbers_are_marked_as_old(age_seconds, old):
    values = [[NOW.timestamp() - age_seconds, "1"]]
    fake = tools(query_range={"data": {"result": [{"values": values}]}})
    assert ("Nothing newer" in fake.get_metrics("catalog", "cpu").get("note", "")) is old


def span(id, parent, name, start, end, service_kind=2, **attributes):
    return {
        "traceId": "t1",
        "spanId": id,
        "parentSpanId": parent,
        "name": name,
        "kind": service_kind,
        "startTimeUnixNano": str(start * 1_000_000),
        "endTimeUnixNano": str(end * 1_000_000),
        "attributes": [{"key": k, "value": {"stringValue": str(v)}} for k, v in attributes.items()],
        "status": {},
    }


def test_traces_become_a_short_ordered_tree():
    def resource(service, *spans):
        name = [{"key": "service.name", "value": {"stringValue": service}}]
        return {"resource": {"attributes": name}, "scopeSpans": [{"spans": list(spans)}]}

    query = {"db.statement": "SELECT 1"}
    result = {
        "resourceSpans": [
            resource("catalog", span("c", "b", "SELECT", 10, 1900, 3, **query)),
            resource(
                "storefront",
                span("a", "", "GET /products", 0, 2000),
                span("b", "a", "GET", 5, 1950, 3),
                span("n", "a", "GET /products http send", 1960, 1961, 1),
            ),
        ]
    }
    (trace,) = tools(traces={"result": result}).get_traces("slow", "catalog")["traces"]
    assert [(s["service"], s["depth"], s["ms"]) for s in trace["steps"]] == [
        ("storefront", 0, 2000),
        ("storefront", 1, 1945),
        ("catalog", 2, 1890),
    ]
    assert trace["steps"][2]["query"] == "SELECT 1"


def test_no_traces_is_an_answer():
    not_found = httpx.Response(404, json={"error": "No traces found"})
    assert tools(traces=not_found).get_traces("failed", "catalog")["traces"] == []


@pytest.mark.parametrize("status", [401, 403])
def test_expired_access_says_what_to_do(status):
    with pytest.raises(AccessError, match="agent-access.sh"):
        tools(deployments=httpx.Response(status)).list_services()


@pytest.mark.parametrize(
    "text, secret",
    [
        ("password=hunter2 next", "hunter2"),
        ('{"db_password": "hunter2"}', "hunter2"),
        ("postgres://shop:hunter2@db:5432/shop", "hunter2"),
        ("Authorization: Bearer eyJhbGciOi.abc.def", "eyJhbGciOi"),
    ],
)
def test_redact(text, secret):
    assert secret not in redact(text)


def test_redact_keeps_the_evidence():
    text = 'FATAL:  password authentication failed for user "shop"'
    assert redact(text) == text
