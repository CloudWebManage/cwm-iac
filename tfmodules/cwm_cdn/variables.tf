variable "name_prefix" {
  type = string
}

variable "zone_id" {
  type = string
}

variable "zone_domain" {
  type = string
}

variable "edge_server_public_ips" {
  type = list(string)
}

variable "vault_mount" {
  type = string
}

variable "vault_path" {
  type = string
}

variable "tools" {
  type = any
}

variable "kubeconfig_path" {
  type = string
}

variable "data_path" {
  type = string
}

variable "versions" {
  type = any
}

variable "geolocation_routing_policies" {
  type    = any
  default = {}
}

variable "geolocation_set_identifier" {
  type    = string
  default = ""
}

variable "is_primary" {
  type    = bool
  default = false
}

variable "allowed_primary_cluster_name" {
  type    = string
  default = ""
}

variable "secondaries" {
  type = map(object({
    cluster_name = string
  }))
  default = {}
}

variable "argocdConfigSource" {
  type    = any
  default = {}
}

variable "geo_prefix" {
  type    = string
  default = "geo"
}

variable "additional_geo_prefixes" {
  type    = any
  default = {}
}

variable "vmagentRemoteWriteConfig" {
  type    = any
  default = {}
}

variable "cdn_operator_log_level" {
  type    = string
  default = "1"
}

variable "argocd_autosync" {
  type    = bool
  default = false
}

variable "cdn_edge_rolling_updates" {
  description = "Roll edge Nginx and CoreDNS pods when their image or configuration changes."
  type        = bool
  default     = false
  nullable    = false
}

variable "tenant_certs_letsencrypt_email" {
  type = string
}

variable "cache_servers" {
  type = map(object({
    nodeName = string
  }))
  default = {
    cache1 = { nodeName = "cdn1" }
    cache2 = { nodeName = "cdn1" }
    cache3 = { nodeName = "cdn1" }
  }
}

variable "cache_storage" {
  type = object({
    maxMiBPerNode = number
    minFreeMiB = number
  })
  default = {
    maxMiBPerNode = 358400
    minFreeMiB    = 51200
  }
  description = <<EOT
Cache storage configuration for all cache nodes.
- maxMiBPerNode: Maximum disk space in MiB to use for cache storage on each cache node.
- minFreeMiB: Minimum free disk space in MiB to maintain on each cache node. The cache will stop caching new content if free space falls below this threshold.
EOT
}

variable "cache_admin_enabled" {
  type    = bool
  default = true
}

variable "cache_admin_port" {
  type    = number
  default = 8081
}

variable "cache_admin_token_secret_name" {
  type    = string
  default = "cwm-cdn-cache-admin"
}

variable "cache_admin_token_secret_key" {
  type    = string
  default = "token"
}

variable "cache_admin_network_policy_enabled" {
  type    = bool
  default = true
}

variable "pop_id" {
  type    = string
  default = ""
}

variable "cdn_policy_enabled" {
  type    = bool
  default = false
}

variable "cdn_trusted_proxy_cidrs" {
  description = "Trusted edge proxy networks. A nonempty list enables trusted client IP."
  type        = list(string)
  default     = []
  nullable    = false

  validation {
    condition     = alltrue([for cidr in var.cdn_trusted_proxy_cidrs : can(cidrhost(cidr, 0))])
    error_message = "Each trusted edge proxy network must be a valid CIDR."
  }
}

locals {
  trusted_client_ip_enabled = length(var.cdn_trusted_proxy_cidrs) > 0
}

variable "cdn_captcha_egress_enabled" {
  type    = bool
  default = false
}

variable "cdn_structured_logs_enabled" {
  type    = bool
  default = true
}

variable "cdn_platform_logs_enabled" {
  type    = bool
  default = false
}

variable "cdn_pop_health_enabled" {
  type    = bool
  default = true
}

variable "route53_pop_health_dns_automation_enabled" {
  type    = bool
  default = false

  validation {
    condition     = var.route53_pop_health_dns_automation_enabled == false
    error_message = "Automatic Route53 POP health DNS writes are intentionally disabled until a follow-up approved plan enables them."
  }
}

variable "route53_pop_health_dns_dry_run_enabled" {
  type    = bool
  default = false
}
