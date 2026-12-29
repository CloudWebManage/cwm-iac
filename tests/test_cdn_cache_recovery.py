import os
from pathlib import Path
import subprocess

import pytest
import yaml

from tests.containers import container, docker


CHART = Path(__file__).resolve().parents[1] / "apps/cdn-cache"
CACHE_IMAGE = os.environ.get(
    "LOCAL_CDN_CACHE_IMAGE",
    "ghcr.io/cloudwebmanage/cwm-cdn-api-cache-nginx:a5ecfcf604884dafad1d4ea994807f21d72d8f43",
)


def test_legacy_cleanup_preserves_unrelated_files_and_links():
    manifest = subprocess.check_output([
        "helm", "template", "test", str(CHART), "--set", "cacheServers.shard.nodeName=test",
        "--set", "cacheAdmin.enabled=false", "--show-only", "templates/cache-deployment.yaml",
    ], text=True)
    pod = yaml.safe_load(manifest)["spec"]["template"]["spec"]
    init, = pod["initContainers"]
    assert init["image"] == pod["containers"][0]["image"]
    assert init["volumeMounts"] == [{"name": "cache", "mountPath": "/var/cache/nginx"}]
    command = init["command"] + init.get("args", [])
    options = ["--network", "none", "--volume", "/var/cache/nginx", "--entrypoint", "true"]
    with container(CACHE_IMAGE, options=options) as owner:
        docker("start", "-a", owner)

        def run(*args, readonly=False):
            return docker("run", "--pull=never", "--rm", "--network", "none", "--volumes-from",
                          owner + (":ro" if readonly else ""), "--entrypoint", args[0], CACHE_IMAGE, *args[1:])

        run(*command)  # Fresh shard.
        run("sh", "-ec", """
            cd /var/cache/nginx
            mkdir -p c/ab 4/de objects/6/45 objects/12
            echo journal > cwmcdn-purge-index.log
            echo new > objects/6/45/0123456789abcdef0123456789abc456
            echo keep > objects/12/0123456789abcdef0123456789abc123
            echo safe > objects/12/0123456789abcdef0123456789abc124
            ln -s objects 3
            ln -s ../objects/12 4/12
            touch c/ab/0123456789abcdef0123456789abcabc
            touch 4/de/0123456789abcdef0123456789abcde4
            touch 4/de/README 4/de/0123456789abcdef0123456789abcdef
            ln -s ../../cwmcdn-purge-index.log 4/de/fffffffffffffffffffffffffffffde4
        """)
        # A failed unlink must block startup so the pod can retry.
        with pytest.raises(subprocess.CalledProcessError):
            run(*command, readonly=True)
        run(*command)
        run(*command)
        run("sh", "-ec", """
            cd /var/cache/nginx
            test ! -e c
            test ! -e 4/de/0123456789abcdef0123456789abcde4
            test -f 4/de/README
            test -f 4/de/0123456789abcdef0123456789abcdef
            test -L 4/de/fffffffffffffffffffffffffffffde4
            test -L 3
            test -L 4/12
            test "$(cat cwmcdn-purge-index.log)" = journal
            test "$(cat objects/6/45/0123456789abcdef0123456789abc456)" = new
            test "$(cat objects/12/0123456789abcdef0123456789abc123)" = keep
            test "$(cat objects/12/0123456789abcdef0123456789abc124)" = safe
        """)


def test_generated_503_recovers_without_purge():
    manifest = subprocess.check_output([
        "helm", "template", "test", str(CHART), "--set", "cacheServers.shard.nodeName=test",
        "--set", "cacheStorage.minFreeMiB=1",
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
    options = ["--network", "none", "--volume", "/var/cache/nginx"]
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


def test_per_node_budget_and_floor():
    manifests = subprocess.check_output([
        "helm", "template", "test", str(CHART),
        "--set", "cacheServers.a.nodeName=one,cacheServers.b.nodeName=one,cacheServers.c.nodeName=two",
        "--show-only", "templates/cache-deployment.yaml",
    ], text=True)
    for deployment in yaml.safe_load_all(manifests):
        assert deployment["spec"]["replicas"] == 1
        assert deployment["spec"]["strategy"] == {"type": "Recreate"}
        pod = deployment["spec"]["template"]["spec"]
        init, = pod["initContainers"]
        assert init["name"] == "cleanup-legacy-cache"
        assert init["image"] == pod["containers"][0]["image"]
        assert init["volumeMounts"] == pod["containers"][0]["volumeMounts"]
        env = pod["containers"][0]["env"]
        config = next(item["value"] for item in env if item["name"] == "NGINX_HTTP_CONFIGS")
        share = 358400 if deployment["metadata"]["name"] == "c" else 179200
        assert "proxy_cache_path /var/cache/nginx/objects " in config
        assert f"max_size={share}m min_free=51200m use_temp_path=off;" in config
    for setting in ("minFreeMiB=0", "maxMiBPerNode=-1", "maxMiBPerNode=1g"):
        result = subprocess.run(["helm", "template", "test", str(CHART), "--set", "cacheStorage." + setting],
                                capture_output=True, text=True)
        assert result.returncode and "positive integer" in result.stderr


@pytest.mark.parametrize("pressure", ["size", "free-space"])
def test_cache_manager_evicts_old_files(pressure):
    # Trigger min_free without consuming filesystem space on the test host.
    limits = ("cacheStorage.maxMiBPerNode=1,cacheStorage.minFreeMiB=1" if pressure == "size" else
              "cacheStorage.maxMiBPerNode=100,cacheStorage.minFreeMiB=1073741824")
    manifest = subprocess.check_output([
        "helm", "template", "test", str(CHART), "--set", "cacheServers.shard.nodeName=test",
        "--set", limits,
        "--show-only", "templates/cache-deployment.yaml",
    ], text=True)
    env = yaml.safe_load(manifest)["spec"]["template"]["spec"]["containers"][0]["env"]
    options = ["--network", "none", "--volume", "/var/cache/nginx", "-e", "TENANT_PROXY_PASS_DOMAIN=127.0.0.1:8082"]
    for item in env:
        if "value" not in item:
            continue
        value = item["value"]
        if item["name"] == "NGINX_HTTP_CONFIGS":
            value += """
                server {
                    listen 127.0.0.1:8082;
                    location / { content_by_lua_block { ngx.print(string.rep("x", 400000)) } }
                }
            """
        options.extend(["-e", item["name"] + "=" + value])
    with container(CACHE_IMAGE, options=options) as identifier:
        docker("start", identifier)
        docker("exec", identifier, "sh", "-ec", r"""
            request() {
                curl -fsS --retry 4 --retry-connrefused --max-time 5 -o /dev/null \
                  -H 'X-Cwmcdn-Tenant-Name: test' -H 'X-Cwmcdn-Cache-Status-Header: X-Cache' \
                  -w '%header{x-cache}' "http://127.0.0.1/$1"
            }
            test "$(request first)" = MISS
            test "$(request first)" = HIT
            test "$(request second)" = MISS
            test "$(request third)" = MISS
            for i in $(seq 1 15); do
                sleep 1
                used=$(du -sk /var/cache/nginx | cut -f1)
                if [ "$1" = free-space ]; then
                    if [ "$used" -lt 400 ]; then
                        test "$(request first)" = MISS
                        exit 0
                    fi
                elif [ "$used" -lt 1024 ]; then
                    test "$(request third)" = HIT
                    test "$(request first)" = MISS
                    exit 0
                fi
            done
            exit 1
        """, "test", pressure)
