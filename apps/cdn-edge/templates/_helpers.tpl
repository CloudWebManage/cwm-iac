{{/* The old host-network pod must release its ports before its replacement starts. */}}
{{- define "cdn-edge.daemonSetUpdates" -}}
{{- if not (kindIs "bool" .Values.rollingUpdates.enabled) -}}
{{- fail "rollingUpdates.enabled must be a boolean" -}}
{{- end -}}
{{- if .Values.rollingUpdates.enabled -}}
updateStrategy:
  type: RollingUpdate
  rollingUpdate:
    maxUnavailable: 1
    maxSurge: 0
{{- else -}}
updateStrategy:
  type: OnDelete
{{- end }}
{{- end }}

{{/* Delay only new pods. Raising minReadySeconds on opt-in can make all
     recently started pods unavailable and eligible for replacement together. */}}
{{- define "cdn-edge.readinessTiming" -}}
initialDelaySeconds: 5
periodSeconds: 2
successThreshold: 2
{{- end }}
