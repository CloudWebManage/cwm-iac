module "app" {
  source = "../argocd-app"
  name = "logging"
  create_namespace = false
  autosync = var.argocd_autosync
  versions = var.versions
  targetRevisionFromVersionByName = true
  tools = var.tools
  kubeconfig_path = var.kubeconfig_path
  values = merge(var.minio_init_image == null ? {} : { minioInitImage = var.minio_init_image }, {
    tenant = {
      ingress = {
        api = {
          enabled = true
          ingressClassName = "nginx"
          annotations = {
            "cert-manager.io/cluster-issuer" = "letsencrypt"
          }
          host = "logging-minio-tenant-api.${var.ingress_star_domain}"
          tls = [
            {
              hosts = ["logging-minio-tenant-api.${var.ingress_star_domain}"]
              secretName = "logging-minio-tenant-api-tls"
            }
          ]
        }
        console = {
          enabled = true
          ingressClassName = "nginx"
          annotations = {
            "cert-manager.io/cluster-issuer" = "letsencrypt"
          }
          host = "logging-minio-tenant-console.${var.ingress_star_domain}"
          tls = [
            {
              hosts = ["logging-minio-tenant-console.${var.ingress_star_domain}"]
              secretName = "logging-minio-tenant-console-tls"
            }
          ]
        }
      }
      tenant = {
        name = "logging"
        configSecret = {
          name = kubernetes_secret.tenant-env-config.metadata[0].name
          existingSecret = true
        }
        certificate = {
          requestAutoCert = false
        }
        pools = [
          {
            name             = "logging1"
            servers          = 1
            volumesPerServer = 1
            size       = var.minio_storage_size
            storageClassName = "directpv-min-io"
            tolerations = [
              {
                key      = "cwm-iac-worker-role"
                operator = "Equal"
                value    = "logging"
                effect   = "NoExecute"
              }
            ]
          }
        ]
      }
    }
    loki = {
      write = { persistence = { size = var.loki_write_storage_size } }
      loki = {
        storage = {
          s3 = {
            s3 = "http://${random_password.tenant-admin-user.result}:${random_password.tenant-admin-password.result}@minio.logging.svc.cluster.local"
          }
        }
      }
    }
  })
}
