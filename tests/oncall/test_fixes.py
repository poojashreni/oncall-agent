import json

import httpx
import pytest

from oncall.access import Cluster
from oncall.fixes import Fix, FixProblem, FixRunner


def container(image="oncall-shop:v1", env=(), memory="160Mi", ready="/readyz"):
    return {
        "ports": [{"containerPort": 8000}],
        "readinessProbe": {"httpGet": {"path": ready, "port": 8000}},
        "name": "orders",
        "image": image,
        "env": [{"name": k, "value": v} for k, v in env],
        "resources": {"limits": {"memory": memory, "cpu": "500m"}},
    }


def template(**changes):
    return {"spec": {"containers": [container(**changes)]}}


def old(revision, **changes):
    notes = {"deployment.kubernetes.io/revision": str(revision)}
    return {"metadata": {"annotations": notes}, "spec": {"template": template(**changes)}}


class Shop:
    """A pretend cluster that remembers what was sent to it."""

    def __init__(self, history=(), replicas=1, passwords=("right", "right"), target=8000, **now):
        ports = [{"port": 8000, "targetPort": target}]
        self.network = {"spec": {"ports": ports}}
        self.deployment = {"spec": {"replicas": replicas, "template": template(**now)}}
        self.history = list(history)
        self.passwords = dict(zip(("shop-db", "orders-db"), passwords, strict=True))
        self.patches = []
        client = httpx.Client(base_url="https://x", transport=httpx.MockTransport(self.answer))
        self.runner = FixRunner(Cluster(client))

    def answer(self, request):
        name = request.url.path.rsplit("/", 1)[-1]
        if request.method == "PATCH":
            self.patches.append((name, json.loads(request.content)))
            return httpx.Response(200, json={})
        if name == "replicasets":
            return httpx.Response(200, json={"items": self.history})
        if "/services/" in request.url.path:
            return httpx.Response(200, json=self.network)
        if name in self.passwords:
            return httpx.Response(200, json={"data": {"password": self.passwords[name]}})
        return httpx.Response(200, json=self.deployment)


def test_setting_comes_back_from_the_newest_version_that_had_it():
    url = "CATALOG_URL"
    history = [old(3, env=[(url, "http://old")]), old(5), old(4, env=[(url, "http://catalog")])]
    shop = Shop(history)
    change = shop.runner.prepare(Fix(kind="restore_setting", service="orders", setting=url))
    assert (change.before, change.after) == ("(missing)", "http://catalog")
    shop.runner.apply(change, "inc-1")
    ((name, patch),) = shop.patches
    assert name == "orders"
    sent = patch["spec"]["template"]["spec"]["containers"][0]
    assert sent == {"name": "orders", "env": [{"name": url, "value": "http://catalog"}]}


def test_setting_may_be_written_as_the_log_writes_it():
    shop = Shop([old(2), old(1, env=[("CATALOG_URL", "http://catalog")])])
    fix = Fix(kind="restore_setting", service="orders", setting="catalog_url")
    assert shop.runner.prepare(fix).what == "CATALOG_URL"


def test_rollback_names_both_versions():
    shop = Shop([old(1), old(2, image="oncall-shop:v2")], image="oncall-shop:v2")
    change = shop.runner.prepare(Fix(kind="roll_back_version", service="orders"))
    assert (change.before, change.after) == ("oncall-shop:v2", "oncall-shop:v1")


def test_port_is_corrected_to_the_one_the_program_listens_on():
    shop = Shop(target=8080)
    change = shop.runner.prepare(Fix(kind="correct_port", service="orders"))
    assert (change.before, change.after) == ("8080", "8000")
    shop.runner.apply(change, "inc-1")
    assert shop.patches == [("orders", {"spec": {"ports": [{"port": 8000, "targetPort": 8000}]}})]


def test_health_check_comes_back_from_the_newest_version_that_differs():
    shop = Shop([old(2, ready="/ready"), old(1)], ready="/ready")
    change = shop.runner.prepare(Fix(kind="restore_health_check", service="orders"))
    assert change.what == "readiness check"
    assert (change.before, change.after) == ("GET /ready on port 8000", "GET /readyz on port 8000")
    shop.runner.apply(change, "inc-1")
    ((_, patch),) = shop.patches
    (sent,) = patch["spec"]["template"]["spec"]["containers"]
    assert sent["readinessProbe"] == {"httpGet": {"path": "/readyz", "port": 8000}}


def test_password_is_never_shown():
    shop = Shop(passwords=("cmlnaHQ=", "d3Jvbmc="))
    change = shop.runner.prepare(Fix(kind="restore_password", service="orders"))
    assert "cmlnaHQ" not in str(change) and "d3Jvbmc" not in str(change)
    shop.runner.apply(change, "inc-1")
    assert shop.patches[0] == ("orders-db", {"data": {"password": "cmlnaHQ="}})
    assert shop.patches[1][0] == "orders"  # and a restart, because it is read only at start


@pytest.mark.parametrize(
    "fix, problem",
    [
        (Fix(kind="restart", service="db"), "storefront, catalog, orders"),
        (Fix(kind="restore_password", service="storefront"), "catalog, orders"),
        (Fix(kind="restore_password", service="orders"), "already"),
        (Fix(kind="restore_setting", service="orders"), "setting"),
        (Fix(kind="restore_setting", service="orders", setting="X"), "no earlier value"),
        (Fix(kind="restore_setting", service="orders", setting="DB_PASSWORD"), "restore_password"),
        (Fix(kind="roll_back_version", service="orders"), "no earlier version"),
        (Fix(kind="correct_port", service="orders"), "already"),
        (Fix(kind="restore_health_check", service="orders"), "no earlier health check"),
        (Fix(kind="set_replicas", service="orders", replicas=0), "1 to 3"),
        (Fix(kind="set_replicas", service="orders", replicas=50), "1 to 3"),
        (Fix(kind="set_replicas", service="orders", replicas=1), "already"),
        (Fix(kind="set_limit", service="orders", resource="memory", value="8Gi"), "64Mi to 512Mi"),
        (Fix(kind="set_limit", service="orders", resource="memory", value="lots"), "64Mi to 512Mi"),
        (Fix(kind="set_limit", service="orders", resource="cpu", value="20m"), "100m to 1000m"),
    ],
)
def test_impossible_fixes_are_refused_with_a_reason(fix, problem):
    shop = Shop()
    with pytest.raises(FixProblem, match=problem):
        shop.runner.prepare(fix)
    assert shop.patches == []


def test_nothing_happens_if_the_shop_changed_in_the_meantime():
    shop = Shop(memory="48Mi")
    fix = Fix(kind="set_limit", service="orders", resource="memory", value="160Mi")
    change = shop.runner.prepare(fix)
    shop.deployment["spec"]["template"] = template(memory="100Mi")
    with pytest.raises(FixProblem, match="changed"):
        shop.runner.apply(change, "inc-1")
    assert shop.patches == []


def test_running_a_repair_again_gives_the_same_result():
    shop = Shop()
    change = shop.runner.prepare(Fix(kind="restart", service="orders"))
    shop.runner.apply(change, "inc-1")
    shop.runner.apply(change, "inc-1")
    assert shop.patches[0] == shop.patches[1]  # the same note, so Kubernetes restarts only once
    shop.runner.apply(change, "inc-2")
    assert shop.patches[2] != shop.patches[0]


def test_a_finished_change_is_not_an_error():
    shop = Shop(memory="48Mi")
    fix = Fix(kind="set_limit", service="orders", resource="memory", value="160Mi")
    change = shop.runner.prepare(fix)
    shop.deployment["spec"]["template"] = template(memory="160Mi")
    shop.runner.apply(change, "inc-1")


def test_a_different_change_has_a_different_id():
    runner = Shop(memory="48Mi").runner
    ids = {
        runner.prepare(Fix(kind="set_limit", service="orders", resource="memory", value=value)).id
        for value in ("128Mi", "160Mi", "160Mi")
    }
    assert len(ids) == 2
