from pathlib import Path
import subprocess

import yaml

from tests.containers import container, docker


CHART = Path(__file__).resolve().parents[1] / "apps/cdn-cache"
CACHE_IMAGE = "ghcr.io/cloudwebmanage/cwm-cdn-api-cache-nginx:a5ecfcf604884dafad1d4ea994807f21d72d8f43"


def test_generated_503_recovers_without_purge():
    manifest = subprocess.check_output([
        "helm", "template", "test", str(CHART), "--set", "cacheServers.shard.nodeName=test",
        "--show-only", "templates/cache-deployment.yaml",
    ], text=True)
    shard = yaml.safe_load(manifest)["spec"]["template"]["spec"]["containers"][0]
    env = {item["name"]: item["value"] for item in shard["env"] if "value" in item}
    env["TENANT_PROXY_PASS_DOMAIN"] = "127.0.0.1:8082"
    # Stand in for the tenant proxy that generates a 503 while all origins are down.
    env["NGINX_HTTP_CONFIGS"] += """
        server {
            listen 127.0.0.1:8082;
            location = /ready { return 200; }
            location / {
                if (!-f /tmp/origin-healthy) { return 503; }
                return 200 "recovered";
            }
        }
    """
    options = ["--network", "none"]
    for name, value in env.items():
        options.extend(["-e", f"{name}={value}"])
    with container(CACHE_IMAGE, options=options) as shard_id:
        docker("start", shard_id)
        docker("exec", shard_id, "curl", "-fsS", "--retry", "5", "--retry-connrefused",
               "--retry-max-time", "10", "http://127.0.0.1:8082/ready")

        def request():
            return docker(
                "exec", shard_id, "curl", "-sS", "--max-time", "5",
                "-H", "X-Cwmcdn-Tenant-Name: test",
                "-H", "X-Cwmcdn-Cache-Status-Header: X-Cache",
                "-w", "\\n%{http_code} %header{x-cache}", "http://127.0.0.1/asset",
                text=True,
            ).stdout.rsplit("\n", 1)

        assert request()[1] == "503 MISS"
        docker("exec", shard_id, "touch", "/tmp/origin-healthy")
        assert request() == ["recovered", "200 MISS"]
        assert request() == ["recovered", "200 HIT"]
