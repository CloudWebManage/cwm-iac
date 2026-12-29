"""Run with CDN_LOCAL_FIXTURES=1. All requests stay inside an internal network."""
import os
import subprocess
import time
import uuid
from contextlib import contextmanager

import pytest

from .containers import container, copy_files, docker
from .test_cdn_edge_rollouts import render


OPENRESTY = "ghcr.io/cloudwebmanage/cwm-iac-openresty:dce0f2eba53aedfe44104f7a2facc0bf21181a47"
pytestmark = pytest.mark.skipif(os.getenv("CDN_LOCAL_FIXTURES") != "1", reason="requires local Docker images")


@contextmanager
def network():
    name = "edge-routing-" + uuid.uuid4().hex
    docker("network", "create", "--internal", name)
    try:
        yield name
    finally:
        docker("network", "rm", name)


def start(identifier):
    docker("start", identifier)
    return docker("inspect", "-f", "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}",
                  identifier, text=True).stdout.strip()


ZONE = """$ORIGIN example.test.
$TTL 60
@ IN SOA ns1.example.test. hostmaster.example.test. (1 120 60 1209600 60)
@ IN NS ns1.example.test.
ns1 IN A 127.0.0.1
www IN CNAME tenant.good.svc.cluster.local.
short 1 IN CNAME tenant.good.svc.cluster.local.
outside IN CNAME tenant.outside.svc.cluster.local.
gone IN CNAME tenant.gone.svc.cluster.local.
self IN CNAME tenant.self.svc.cluster.local.
public IN CNAME tenant.public.svc.cluster.local.
other IN CNAME admin.good.svc.cluster.local.
direct IN A 127.0.0.1
"""


@pytest.mark.parametrize("trusted", [False, True])
def test_tenant_only_routing(tmp_path, trusted):
    cert, key = tmp_path / "cert", tmp_path / "key"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                    "-subj", "/CN=www.example.test", "-addext", "subjectAltName=DNS:www.example.test",
                    "-keyout", key, "-out", cert], check=True, capture_output=True)
    manifests = render(trustedClientIp={"enabled": trusted}, acmeHttp01={"upstreamHost": "primary.test"})
    dns_image = manifests["cdn-edge-coredns"]["spec"]["template"]["spec"]["containers"][0]["image"]
    backend = """
    events {}
    http {
      server {
        listen 80;
        listen 443 ssl PROTOCOL;
        ssl_certificate /cert;
        ssl_certificate_key /key;
        return 200 "$host|$ssl_server_name|$proxy_protocol_addr|$http_x_forwarded_for|$http_x_cwmcdn_acme_hop";
      }
    }""".replace("PROTOCOL", "proxy_protocol" if trusted else "")
    with network() as net:
        options = ("--network", net, "--pull=never", "--entrypoint", "nginx")
        with container(OPENRESTY, ("-c", "/backend.conf", "-g", "daemon off;"),
                       {"cert": cert.read_text(), "key": key.read_text(), "backend.conf": backend},
                       options) as tenant, container(
                OPENRESTY, ("360",), {"cert": cert.read_text()},
                ("--network", net, "--pull=never", "--entrypoint", "sleep")) as edge:
            tenant_ip, edge_ip = start(tenant), start(edge)
            data = render(trustedClientIp={"enabled": trusted}, acmeHttp01={"upstreamHost": "primary.test"},
                          tenantServiceCidr=tenant_ip + "/32")["cdn-edge"]["data"]
            # Emulate node-local DNS. A public CNAME would be dangerous even
            # when its target looks exactly like a tenant service.
            corefile = data["Corefile"].replace("169.254.20.10", "127.0.0.1") + f"""
.:53 {{
    template IN CNAME external.test {{
        answer "{{{{ .Name }}}} 60 IN CNAME tenant.good.svc.cluster.local."
    }}
    hosts {{
        {tenant_ip} tenant.good.svc.cluster.local admin.good.svc.cluster.local primary.test
        {edge_ip} tenant.self.svc.cluster.local
        192.0.2.1 tenant.public.svc.cluster.local
        10.200.0.10 tenant.outside.svc.cluster.local
    }}
}}
"""
            conf = data["nginx.conf"].replace("__RESOLVER_IP__", edge_ip + ":5353").replace("169.254.20.10", "127.0.0.1")
            copy_files(edge, {"edge.conf": conf})
            with container(dns_image, ("-conf", "/Corefile"),
                           {"Corefile": corefile, "data/zones/example.test.db": ZONE},
                           ("--network", "container:" + edge, "--pull=never")) as dns:
                docker("start", dns)
                try:
                    docker("exec", edge, "nginx", "-c", "/edge.conf")
                    result = subprocess.run(["docker", "exec", edge, "python3", "-c", CHECK,
                                             edge_ip, str(int(trusted))], text=True, capture_output=True, timeout=25)
                    assert result.returncode == 0, result.stderr
                    # Stop only this fixture's resolver. Fail closed on a cold
                    # name while the previously checked route is still valid.
                    docker("stop", "-t", "1", dns)
                    time.sleep(1.1)  # A short-lived route may no longer be used.
                    for name, status in [("cold.example.test", "503"), ("short.example.test", "503"),
                                         ("www.example.test", "200")]:
                        probe = docker("exec", edge, "curl", "-s", "--max-time", "3", "-o", "/dev/null",
                                       "-w", "%{http_code}", "-H", f"Host: {name}", "http://" + edge_ip, text=True)
                        assert probe.stdout == status, name
                except Exception:
                    for identifier in (dns, edge, tenant):
                        logs = docker("logs", "--tail", "15", identifier, text=True)
                        print(logs.stdout, logs.stderr)
                    raise


CHECK = r"""
import http.client, socket, ssl, sys, time
edge, trusted = sys.argv[1], int(sys.argv[2])
ctx = ssl.create_default_context(cafile="/cert")
def request(host, path="/", tls=False, hop=""):
    conn = http.client.HTTPConnection(edge, timeout=3)
    if tls:
        conn.sock = ctx.wrap_socket(socket.create_connection((edge, 443), 3), server_hostname=host)
    conn.request("GET", path, headers={"Host": host, "X-Forwarded-For": "192.0.2.99", "X-CWMCDN-ACME-Hop": hop})
    res = conn.getresponse()
    body = res.read().decode()
    conn.close()
    return res.status, body

for _ in range(30):
    try:
        result = request("www.example.test")
        if result[0] == 200: break
    except OSError:
        pass
    time.sleep(.1)
assert result == (200, "www.example.test|||" + (edge if trusted else "192.0.2.99, " + edge) + "|"), result
assert request("WWW.example.test:80") == result
assert request("www.example.test", tls=True) == (200, "www.example.test|www.example.test|" + (edge if trusted else "") + "|192.0.2.99|")
assert request("gone.example.test")[0] == 503
for name in ["outside.example.test", "external.test", "primary.test", "missing.example.test", "self.example.test", "public.example.test",
             "direct.example.test", "other.example.test", "tenant.good.svc.cluster.local", edge, "127.0.0.1"]:
    assert request(name)[0] == 421, name
    try:
        with socket.create_connection((edge, 443), 3) as s:
            with ctx.wrap_socket(s, server_hostname=name):
                raise AssertionError(name)
    except (ssl.SSLEOFError, ConnectionResetError):
        pass
path = "/.well-known/acme-challenge/test"
result = request("external.test", path)
assert result[1].endswith("|1"), result
assert request("external.test", path, hop="1")[1].endswith("|2")
assert request("external.test", path, hop="2")[0] == 502
assert request("www.example.test")[0] == 200

# Confirm the stream log phase counts both passed and refused sessions,
# without echoing the names handled by the routing preread phase.
for _ in range(20):
    with socket.create_connection((edge, 9999), 3) as sock:
        sock.sendall(b"GET /metrics HTTP/1.1\r\nHost: localhost\r\n")
        time.sleep(.02)
        sock.sendall(b"Connection: close\r\n\r\n")
        res = http.client.HTTPResponse(sock)
        res.begin()
        assert res.status == 200
        body = res.read().decode()
    lines = [line for line in body.splitlines() if line.startswith("nginx_stream_connections_total{")]
    if len(lines) == 2:
        break
    time.sleep(.1)
assert {line.split()[0] for line in lines} == {
    'nginx_stream_connections_total{sni="present"}', 'nginx_stream_connections_total{sni="absent"}'
}, lines
assert all(float(line.split()[1]) > 0 for line in lines), lines
assert "example.test" not in body
assert request("short.example.test")[0] == 200
"""


@pytest.mark.parametrize("cidr", ["10.0.1.0/33", "10.0.300.0/16", "10.0.0.0/8; include x"])
def test_invalid_service_network(cidr):
    with pytest.raises(subprocess.CalledProcessError):
        render(tenantServiceCidr=cidr)
