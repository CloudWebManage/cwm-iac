locals {
  edge_openresty_source = var.versions["cwm-cdn-edge-openresty"] == "latest" ? "config/auto-updated" : var.versions["cwm-cdn-edge-openresty"]
  edge_openresty_config_files = startswith(local.edge_openresty_source, "config/") ? [
    "${local.edge_openresty_source}/cwm-iac/openresty.yaml"
  ] : []
  cdn_edge_config_files = concat(
    local.edge_openresty_config_files,
    var.cdn_edge_rolling_updates ? local.cdn_api_config_files : []
  )

  cdn_edge_values = merge(
    {
      trustedClientIp = { enabled = local.trusted_client_ip_enabled }
      acmeHttp01 = {
        upstreamScheme = "http"
        upstreamHost   = var.is_primary ? "acme-ingress-upstream.kube-system.svc.cluster.local" : "edge.${var.allowed_primary_cluster_name}.${var.zone_domain}"
        upstreamPort   = 80
      }
    },
    var.cdn_edge_rolling_updates ? { rollingUpdates = { enabled = true } } : {},
    var.cdn_edge_rolling_updates ? local.cdn_api_image_values : {},
    length(local.edge_openresty_config_files) > 0 ? {} : {
      cwmIac = {
        openresty = {
          image = "ghcr.io/cloudwebmanage/cwm-iac-openresty:${local.edge_openresty_source}"
        }
      }
    }
  )
}

module "edge-app" {
  source           = "../argocd-app"
  name             = "cdn-edge"
  create_namespace = false
  tools            = var.tools
  versions         = var.versions
  kubeconfig_path  = var.kubeconfig_path
  values           = local.cdn_edge_values
  configSource     = var.argocdConfigSource
  configValueFiles = length(local.cdn_edge_config_files) > 0 ? local.cdn_edge_config_files : null

  autosync                        = var.argocd_autosync
  targetRevisionFromVersionByName = true
}
