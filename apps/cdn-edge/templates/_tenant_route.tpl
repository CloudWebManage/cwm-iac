{{/* Use the same native address check for HTTP and stream, including cached answers. */}}
{{- define "cdn-edge.serviceNetwork" -}}
{{- with .Values.tenantServiceCidr }}
{{- if not (regexMatch "^([0-9]{1,3}[.]){3}[0-9]{1,3}/([1-9]|[12][0-9]|3[0-2])$" .) }}
{{- fail "tenantServiceCidr must be an IPv4 CIDR" }}
{{- end }}
{{- range $part := splitList "." (first (splitList "/" .)) }}
{{- if or (gt (int $part) 255) (regexMatch "^0." $part) }}
{{- fail "tenantServiceCidr must be an IPv4 CIDR" }}
{{- end }}
{{- end }}
geo $tenant_ip $in_service_network {
    default 0;
    {{ . }} 1;
}
{{- end }}
{{- end }}

{{/* Shared by HTTP access and stream preread. Only the final, checked
     IPv4 literal is passed to nginx, so proxy_pass cannot resolve it again. */}}
{{- define "cdn-edge.tenantRoute" -}}
local function tenant_address(host, cache)
    local resolver_ip, port = ("__RESOLVER_IP__"):match("^([^:]+):(%d+)$")
    host = host:lower():gsub("%.$", "")
    if #host > 253 or not host:find("%.") or host:find("[^a-z0-9.%-]")
        or host:find("^%.") or host:find("%.%.") or host:find("%.$")
        or host:match("^[0-9.]+$") or host:match("%.cluster%.local$") then
        return nil
    end
    -- The legacy ACME forwarder must never authorize a tenant alias.
    local acme = {{ .Values.acmeHttp01.upstreamHost | lower | trimSuffix "." | quote }}
    if host == acme or host:sub(-#acme - 1) == "." .. acme then return nil end
    for label in host:gmatch("[^.]+") do
        if #label > 63 or label:match("^%-") or label:match("%-$") then return nil end
    end

    local function allowed(ip)
        -- Zonewriter points to internal Kubernetes ClusterIP services only.
        local second = tonumber(ip:match("^172%.(%d+)%."))
        return ip ~= ngx.var.server_addr and ip ~= resolver_ip
            and (ip:match("^10%.") or ip:match("^192%.168%.")
                 or (second and second >= 16 and second <= 31))
    end

    local cached = cache:get(host)
    if cached then return allowed(cached) and cached or nil end

    local dns = require "resty.dns.resolver"
    local resolver = dns:new({
        nameservers = { { resolver_ip, tonumber(port) } },
        retrans = 1, timeout = 1000,
    })
    if not resolver then return nil, 503 end
    local aliases = resolver:query(host, { qtype = dns.TYPE_CNAME })
    local alias = aliases and #aliases == 1 and aliases[1]
    if not alias or not alias.cname or alias.name:lower() ~= host
        or not alias.cname:match("^tenant%.[a-z0-9%-]+%.svc%.cluster%.local$") then
        resolver:destroy()
        if not aliases then return nil, 503 end
        return nil
    end
    local answers = resolver:query(alias.cname, { qtype = dns.TYPE_A })
    resolver:destroy()
    if not answers or #answers == 0 then return nil, 503 end
    for _, answer in ipairs(answers) do
        if answer.type == dns.TYPE_A and answer.name:lower() == alias.cname and allowed(answer.address) then
            local ttl = math.min(30, alias.ttl, answer.ttl)
            if ttl > 0 then cache:set(host, answer.address, ttl) end
            return answer.address
        end
    end
end
{{- end -}}
