resource "kubernetes_manifest" "rke2-canal-helm-chart-config" {
  field_manager {
    force_conflicts = true
  }
  manifest = {
    apiVersion = "helm.cattle.io/v1"
    kind       = "HelmChartConfig"
    metadata = {
      name      = "rke2-canal"
      namespace = "kube-system"
    }
    spec = {
      valuesContent = <<-EOT
        flannel:
          backend: "vxlan"
          regexIface: "^(eth1|enp6s19)$"
        calico:
          felixDefaultEndpointToHostAction: ACCEPT
          # calico inbound failsafe ports. Empty string means defaults. Use 'none' to disable failsafe if you have your own rules.
          felixFailsafeInboundHostPorts: "none"
          # calico outbound failsafe ports. Empty string means defaults. Use 'none' to disable failsafe if you have your own rules.
          felixFailsafeOutboundHostPorts: "none"
          calicoKubeControllers: false
      EOT
    }
  }
}

resource "kubernetes_manifest" "rke2-coredns-helm-chart-config" {
  field_manager {
    force_conflicts = true
  }
  manifest = {
    apiVersion = "helm.cattle.io/v1"
    kind       = "HelmChartConfig"
    metadata = {
      name      = "rke2-coredns"
      namespace = "kube-system"
    }
    spec = {
      valuesContent = <<-EOT
        nodelocal:
          enabled: true
        tolerations:
          - key: "cwm-iac-worker-role"
            operator: "Equal"
            value: "system"
            effect: "NoExecute"
        autoscaler:
          tolerations:
          - key: "cwm-iac-worker-role"
            operator: "Equal"
            value: "system"
            effect: "NoExecute"
      EOT
    }
  }
}

resource "kubernetes_manifest" "rke2-metrics-server-helm-chart-config" {
  field_manager {
    force_conflicts = true
  }
  manifest = {
    apiVersion = "helm.cattle.io/v1"
    kind       = "HelmChartConfig"
    metadata = {
      name      = "rke2-metrics-server"
      namespace = "kube-system"
    }
    spec = {
      valuesContent = <<-EOT
        tolerations:
          - key: "cwm-iac-worker-role"
            operator: "Equal"
            value: "system"
            effect: "NoExecute"
      EOT
    }
  }
}

resource "kubernetes_manifest" "rke2-snapshot-controller-helm-chart-config" {
  field_manager {
    force_conflicts = true
  }
  manifest = {
    apiVersion = "helm.cattle.io/v1"
    kind       = "HelmChartConfig"
    metadata = {
      name      = "rke2-snapshot-controller"
      namespace = "kube-system"
    }
    spec = {
      valuesContent = <<-EOT
        controller:
          tolerations:
          - key: "cwm-iac-worker-role"
            operator: "Equal"
            value: "system"
            effect: "NoExecute"
      EOT
    }
  }
}

resource "kubernetes_manifest" "rke2-traefik-helm-chart-config" {
  field_manager {
    force_conflicts = true
  }
  manifest = {
    apiVersion = "helm.cattle.io/v1"
    kind       = "HelmChartConfig"
    metadata = {
      name      = "rke2-traefik"
      namespace = "kube-system"
    }
    spec = {
      valuesContent = <<-EOT
        tolerations:
          - key: "cwm-iac-worker-role"
            operator: "Equal"
            value: "system"
            effect: "NoExecute"
        resources:
          requests:
            cpu: 1000m
            memory: 800Mi
        providers:
          kubernetesIngress:
            enabled: false
          kubernetesIngressNGINX:
            enabled: true
            ingressClassByName: true
            migrationClass:
              enabled: false
            watchIngressWithoutClass: true
            publishService:
              enabled: true
        metrics:
          prometheus:
            buckets: "0.1,0.25,0.5,1,2.5,5,10,25,50,120,360"
          serviceMonitor:
            enabled: ${var.monitoring_enabled ? "true" : "false"}
            namespace: monitoring
            additionalLabels:
              release: monitoring
      EOT
    }
  }
}

resource "kubernetes_manifest" "rke2-common-helm-chart-configa" {
  for_each = toset(["runtimeclasses", "gateway-api-crd"])
  field_manager {
    force_conflicts = true
  }
  manifest = {
    apiVersion = "helm.cattle.io/v1"
    kind       = "HelmChartConfig"
    metadata = {
      name      = "rke2-${each.value}"
      namespace = "kube-system"
    }
    spec = {
      # see https://github.com/k3s-io/helm-controller/issues/367
      failurePolicy = "retry"
      forceConflicts = false
    }
  }
}
