"""Exercise rendered CDN telemetry with local, network-isolated containers."""
import json
import re
import subprocess
import time

import pytest
import yaml

from tests.containers import container, docker
from tests.test_cdn_cache_recovery import CHART
from tests.test_objstore_monitoring import render, resource, env
from tests.test_objstore_campaign import promtool

OPENRESTY = "ghcr.io/cloudwebmanage/cwm-iac-openresty:dce0f2eba53aedfe44104f7a2facc0bf21181a47"
VICTORIA = "victoriametrics/victoria-metrics@sha256:da8a90ac0912f16589be2b96a6441a2fca4bca415c83783d972d92e3b5b66970"


def configs(tmp_path):
    docs = render(tmp_path, "cdn-api", {"vmagent": {"clusterLabel": "synthetic"}})
    vm = resource(docs, "ConfigMap", "vmagent-config")["data"]
    agent = resource(docs, "Deployment", "vmagent")["spec"]["template"]["spec"]["containers"][0]
    prom = next(doc["data"] for doc in docs if "prometheus.yml" in doc.get("data", {}))
    return vm, agent, prom


def test_rendered_metrics(tmp_path):
    vm, agent, prom = configs(tmp_path)
    files = {"etc/config/" + name: prom[name] for name in ["prometheus.yml", "alerting_rules.yml"]}
    promtool(files, "check", "config", "--syntax-only", "/etc/config/prometheus.yml")
    promtool(files, "check", "rules", "/etc/config/alerting_rules.yml")
    assert "-remoteWrite.streamAggr.dropInput=true" in agent["args"]
    with container(agent["image"], [*agent["args"], "-dryRun"],
                   {"etc/vmagent/config/" + k: v for k, v in vm.items()}, ["--network", "none"]) as c:
        result = subprocess.run(["docker", "start", "-a", c], text=True, capture_output=True)
        assert result.returncode == 0, result.stderr
    scrape = yaml.safe_load(vm["promscrape.yaml"])["scrape_configs"][0]
    assert scrape["honor_labels"] and not any(r.get("action") == "labeldrop" for r in scrape["metric_relabel_configs"])
    dashboard = resource(render(tmp_path, "vmaggregator", {}), "ConfigMap", "grafana-dashboard-cdn-nginx")
    data = dashboard["data"]["nginx-analytics.json"]
    assert "2m_rate_sum" not in data and "1h_rate_sum" in data
    expressions = [target["expr"] for panel in json.loads(data)["panels"] for target in panel["targets"]]
    assert any("1h_increase" in expr for expr in expressions)
    rules = [{"record": f"panel_{i}", "expr": re.sub(r"\$[a-z_]+", "demo", expr)}
             for i, expr in enumerate(expressions)]
    promtool({"tmp/panels.yaml": yaml.safe_dump({"groups": [{"name": "panels", "rules": rules}]})},
             "check", "rules", "/tmp/panels.yaml")


def test_inventory_detects_missing_and_duplicate_healthy_targets(tmp_path):
    _, _, prom = configs(tmp_path)
    groups = yaml.safe_load(prom["alerting_rules.yml"])["groups"]
    rule = next(r for group in groups for r in group["rules"] if r["alert"] == "CdnCacheShardScrapeMismatch")
    inputs = [{"series": f'cdn_cache_shard_expected{{job="cache-router",shard="{name}"}}', "values": "1"}
              for name in ("ok", "missing", "down", "duplicate")]
    for shard, instance, up in (("ok", "a", 1), ("down", "b", 0), ("duplicate", "c", 1), ("duplicate", "d", 1)):
        inputs.append({"series": f'up{{job="cache",shard="{shard}",instance="{instance}"}}', "values": str(up)})
    check = {
        "expr": rule["expr"], "eval_time": "0m",
        "exp_samples": [{"labels": f'{{shard="{name}"}}', "value": 1} for name in ("missing", "down", "duplicate")],
    }
    tests = {"tests": [{"input_series": inputs, "promql_expr_test": [check]}]}
    promtool({"tmp/inventory.yaml": yaml.safe_dump(tests)}, "test", "rules", "/tmp/inventory.yaml")


@pytest.mark.parametrize("admin", [False, True])
def test_discover_named_shard_port(tmp_path, admin):
    _, _, prom = configs(tmp_path)
    jobs = yaml.safe_load(prom["prometheus.yml"])["scrape_configs"]
    rules = next(job for job in jobs if job["job_name"] == "cache")["relabel_configs"]
    shards = {f"cdn{i}": {"nodeName": f"node{i}"} for i in range(1, 5)}
    docs = render(tmp_path, "cdn-cache", {"cacheServers": shards, "cacheAdmin": {"enabled": admin}})
    selected = []
    for d in docs:
        if d["kind"] != "Deployment":
            continue
        pod = d["spec"]["template"]
        for c in pod["spec"]["containers"]:
            for port in c.get("ports", [{}]):
                labels = dict(namespace="cdn-cache", pod_label_app=pod["metadata"]["labels"]["app"],
                              pod_phase="Running", pod_container_name=c["name"],
                              pod_container_port_name=port.get("name", ""))
                if all(re.fullmatch(r["regex"], ";".join(labels[k.removeprefix("__meta_kubernetes_")]
                                                         for k in r["source_labels"]))
                       for r in rules if r.get("action") == "keep"):
                    assert port["containerPort"] == 9999
                    assert "metrics_server.conf" in env(c)["NGINX_HTTP_CONFIGS"]
                    selected.append(d["metadata"]["name"])
    assert sorted(selected) == sorted(shards)
    router = resource(docs, "Deployment", "router")["spec"]["template"]["spec"]["containers"][0]
    config = env(router)["NGINX_HTTP_CONFIGS"]
    assert sorted(re.findall(r'expected:set\(1, \{ "(.*?)" \}\)', config)) == sorted(shards)


@pytest.mark.parametrize("port", ["80", "9999", "09999", "65536"])
def test_admin_cannot_share_public_or_scrape_port(port):
    result = subprocess.run(["helm", "template", "test", CHART, "--set-string", f"cacheAdmin.port={port}"],
                            capture_output=True, text=True)
    assert result.returncode and "cacheAdmin.port must be" in result.stderr


@pytest.mark.parametrize("admin", [False, True])
def test_admin_remains_restricted_when_metrics_allowed(tmp_path, admin):
    docs = render(tmp_path, "cdn-cache", {"cacheServers": {"shard": {"nodeName": "node"}},
                                         "cacheAdmin": {"enabled": admin}})
    rules = resource(docs, "NetworkPolicy", "shard-cache-admin")["spec"]["ingress"]
    sources = {r["ports"][0]["port"]: r["from"] for r in rules}
    namespace = {"matchLabels": {"kubernetes.io/metadata.name": "cdn-api"}}
    assert sources[9999] == [{"namespaceSelector": namespace}]
    assert sources[80] == [{"podSelector": {"matchLabels": {"app": "router"}}}]
    if admin:
        assert sources[8081] == [{"namespaceSelector": namespace, "podSelector": {"matchLabels": {"app": "cdn-api"}}}]
    else:
        assert 8081 not in sources


def test_hourly_aggregation_with_accelerated_clock(tmp_path):
    # Compress windows only. Keep the rendered grouping, inputs and output renaming.
    vm, agent, _ = configs(tmp_path)
    rules = vm["streamAggr.yaml"].replace("1h", "5s")
    with container(VICTORIA, ["-search.latencyOffset=0s"], options=["--network", "none"]) as db:
        docker("start", db)
        network = ["--network", "container:" + db]
        with container(agent["image"], ["-remoteWrite.url=http://127.0.0.1:8428/api/v1/write",
                                        "-remoteWrite.streamAggr.dropInput=true",
                                        "-remoteWrite.streamAggr.config=/rules.yaml"],
                       {"rules.yaml": rules}, network) as c, container(
                OPENRESTY, ["60"], options=[*network, "--entrypoint", "sleep"]) as client:
            docker("start", c, client)
            def curl(*args):
                return docker("exec", client, "curl", "-fsS", "--max-time", "3", *args, text=True).stdout

            def send(a, b):
                rows = []
                for i, n in enumerate((a, b)):
                    labels = f'cluster="pop",namespace="demo",job="tenant",instance="{i}",host="demo{i}.invalid"'
                    dims = 'layer="front",status="200",cache_status="HIT"'
                    rows.extend([f'cdn_http_requests_total{{{labels},{dims}}} {n}',
                                 f'cdn_http_response_bytes_total{{{labels},{dims}}} {10*n}',
                                 f'nginx_http_requests_total{{{labels},status="200"}} {n}',
                                 f'up{{{labels}}} {1-i}', f'cdn_metrics_ready{{{labels}}} 1', 'unrelated 7'])
                curl("--data-binary", "\n".join(rows) + "\n", "http://127.0.0.1:8429/api/v1/import/prometheus")

            time.sleep(1)
            time.sleep(5 - time.time() % 5 + .2)
            send(100, 70)
            time.sleep(1)
            send(2, 75)  # independent restart, +2 and +5
            time.sleep(1)
            send(5, 80)  # +3 and +5
            deadline = time.monotonic() + 25
            while True:
                result = curl("-G", "--data-urlencode", 'match[]={__name__!=""}', "http://127.0.0.1:8428/api/v1/export")
                rows = [json.loads(row) for row in result.splitlines()]
                if len(rows) >= 7 or time.monotonic() >= deadline:
                    break
                time.sleep(1)
            values = {row["metric"]["__name__"]: row["values"][-1] for row in rows}
            assert values.get("cdn_http_requests_total:5s_increase") == 15, rows
            assert values["cdn_http_response_bytes_total:5s_increase"] == 150
            assert values["cdn_metrics_ready:5s_sum_samples"] == 6
            assert values["cdn_scrape:5s_count_series"] == 2
            assert values["cdn_scrape:5s_count_samples"] == 6
            assert values["cdn_scrape:5s_sum_samples"] == 3
            assert "nginx_http_requests_total:5s_rate_sum" in values
            query = '{namespace="demo",job="tenant",cluster=~"pop|other",layer=~"front|"}[3600s]'
            matrix = json.loads(curl("-G", "--data-urlencode", "query=" + query,
                                     "http://127.0.0.1:8428/api/v1/query"))["data"]
            assert matrix["resultType"] == "matrix"
            assert {x["metric"]["__name__"] for x in matrix["result"]} == set(values)
            assert "unrelated" not in values and "host" not in result and "instance" not in result
            # No synthetic zero for a missing region or a complete hour for a partial window.
            assert {row["metric"]["cluster"] for row in rows} == {"pop"}
            assert values["cdn_scrape:5s_sum_samples"] < 5 * values["cdn_scrape:5s_count_series"]
            for row in rows:
                if row["metric"]["__name__"].startswith("cdn_http_"):
                    assert row["metric"]["status"] == "200"


@pytest.mark.parametrize("primary", [False, True])
def test_api_does_not_mount_analytics_credentials(tmp_path, primary):
    docs = render(tmp_path, "cdn-api", {"isPrimary": primary})
    pod = resource(docs, "Deployment", "cdn-api")["spec"]["template"]["spec"]
    assert "CWM_METRICS_PANEL_CONFIG" not in env(pod["containers"][0])
    assert all(v["name"] != "panel" for v in pod.get("volumes", []))
