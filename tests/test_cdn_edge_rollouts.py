import subprocess
from hashlib import sha256
from pathlib import Path

import pytest
import yaml


CHART = Path(__file__).resolve().parents[1] / "apps/cdn-edge"


def render(**values):
    manifests = subprocess.check_output(
        ["helm", "template", "test", CHART, "--values", "-"],
        input=yaml.safe_dump(values), text=True,
    )
    return {doc["metadata"]["name"]: doc for doc in yaml.safe_load_all(manifests)
            if doc and doc["kind"] in {"ConfigMap", "DaemonSet"}}


def test_edge_replacement_is_manual_by_default():
    default = render()
    assert default == render(rollingUpdates={"enabled": False})
    for name in ("cdn-edge-nginx", "cdn-edge-coredns"):
        spec = default[name]["spec"]
        assert spec["updateStrategy"] == {"type": "OnDelete"}
        assert "checksum/config" not in spec["template"]["metadata"].get("annotations", {})


def test_quoted_false_cannot_enable_rolling_updates():
    result = subprocess.run(
        ["helm", "template", "test", CHART, "--set-string", "rollingUpdates.enabled=false"],
        capture_output=True, text=True,
    )
    assert result.returncode != 0
    assert "rollingUpdates.enabled" in result.stderr


def test_rolling_updates_wait_for_dns_then_replace_one_host_at_a_time():
    enabled = render(rollingUpdates={"enabled": True})
    dns = enabled["cdn-edge-coredns"]
    nginx = enabled["cdn-edge-nginx"]
    for daemon in (dns, nginx):
        spec = daemon["spec"]
        assert spec["updateStrategy"]["type"] == "RollingUpdate"
        strategy = spec["updateStrategy"]["rollingUpdate"]
        assert strategy["maxUnavailable"] == 1
        assert strategy.get("maxSurge", 0) == 0
        # Raising minReadySeconds during opt-in can mark every fresh pod
        # unavailable at once. Only the new pods should have to wait.
        assert spec.get("minReadySeconds", 0) == 0
        probe = spec["template"]["spec"]["containers"][0]["readinessProbe"]
        assert probe["initialDelaySeconds"] > 0
        assert probe["successThreshold"] >= 2
    probe = nginx["spec"]["template"]["spec"]["containers"][0]["readinessProbe"]
    assert probe["tcpSocket"]["port"] == 443
    wave = "argocd.argoproj.io/sync-wave"
    assert 0 < int(dns["metadata"]["annotations"][wave]) < int(nginx["metadata"]["annotations"][wave])
    assert enabled["cdn-edge-zonewriter"] == render()["cdn-edge-zonewriter"]


@pytest.mark.parametrize("name,filename", [
    ("cdn-edge-nginx", "nginx.conf"),
    ("cdn-edge-coredns", "Corefile"),
])
def test_pod_template_tracks_the_config_file_it_mounts(name, filename):
    edge = render(rollingUpdates={"enabled": True})
    contents = edge["cdn-edge"]["data"][filename]
    metadata = edge[name]["spec"]["template"]["metadata"]
    assert metadata.get("annotations", {}).get("checksum/config") == sha256(contents.encode()).hexdigest()


def test_changing_proxy_protocol_only_rolls_nginx():
    before = render(rollingUpdates={"enabled": True})
    after = render(rollingUpdates={"enabled": True}, trustedClientIp={"enabled": True})
    assert before["cdn-edge-nginx"]["spec"]["template"] != after["cdn-edge-nginx"]["spec"]["template"]
    assert before["cdn-edge-coredns"] == after["cdn-edge-coredns"]


def test_rolling_zonewriter_tracks_api_image_without_restarting_proxies():
    release = {"api": {"image": "ghcr.io/cloudwebmanage/cwm-cdn-api:release1"}}
    before = render(rollingUpdates={"enabled": True})
    after = render(rollingUpdates={"enabled": True}, cwmCdnApi=release)
    zonewriter = after["cdn-edge-zonewriter"]["spec"]["template"]["spec"]["containers"][0]
    assert zonewriter["image"] == release["api"]["image"]
    assert after["cdn-edge-coredns"] == before["cdn-edge-coredns"]
    assert after["cdn-edge-nginx"] == before["cdn-edge-nginx"]
    assert render(cwmCdnApi=release) == render()


def test_standalone_zonewriter_keeps_explicit_image():
    image = "example.com/zonewriter:custom"
    edge = render(rollingUpdates={"enabled": True}, cdnApiImage=image)
    zonewriter = edge["cdn-edge-zonewriter"]["spec"]["template"]["spec"]["containers"][0]
    assert zonewriter["image"] == image


def test_new_tenant_dns_misses_expire_before_positive_answers():
    corefile = render(rollingUpdates={"enabled": True})["cdn-edge"]["data"]["Corefile"]
    assert "cache 30 {" in corefile
    # CoreDNS defaults to a five-second minimum unless both bounds are set.
    assert "denial 9984 1 1" in corefile
