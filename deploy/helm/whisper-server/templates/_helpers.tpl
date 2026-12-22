{{/* Copyright 2026 Iblis Lin <iblis@apache.org> */}}
{{/* SPDX-License-Identifier: Apache-2.0 */}}

{{- define "ws.fullname" -}}
{{- if contains .Chart.Name .Release.Name -}}
{{- .Release.Name | trunc 40 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name .Chart.Name | trunc 40 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}

{{/* Labels of one component: include "ws.labels" (list . "gateway") */}}
{{- define "ws.selector" -}}
app.kubernetes.io/name: {{ (index . 0).Chart.Name }}
app.kubernetes.io/instance: {{ (index . 0).Release.Name }}
app.kubernetes.io/component: {{ index . 1 }}
{{- end -}}

{{- define "ws.labels" -}}
{{ include "ws.selector" . }}
app.kubernetes.io/version: {{ (index . 0).Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ (index . 0).Release.Service }}
helm.sh/chart: {{ printf "%s-%s" (index . 0).Chart.Name (index . 0).Chart.Version | replace "+" "_" }}
{{- end -}}

{{/* include "ws.image" (list . "whisper-server-gateway" "" "gateway") */}}
{{- define "ws.image" -}}
{{- $v := (index . 0).Values.image -}}
{{- $tag := $v.tag | default (index . 0).Chart.AppVersion -}}
{{- $ref := printf "%s%s:%s%s" $v.prefix (index . 1) $tag (index . 2) -}}
{{- with index $v.digests (index . 3) -}}
{{- $ref = printf "%s@%s" $ref . -}}
{{- end -}}
{{- $ref -}}
{{- end -}}

{{- define "ws.backendImage" -}}
{{- include "ws.image" (list . "whisper-server" (printf "-%s" .Values.image.variant) "backend") -}}
{{- end -}}

{{- define "ws.backendPort" -}}
{{- if eq .Values.image.variant "vulkan" }}8080{{ else }}8000{{ end -}}
{{- end -}}

{{- define "ws.gpuResource" -}}
{{- .Values.backend.gpu.resourceName | default "nvidia.com/gpu" -}}
{{- end -}}

{{- define "ws.keyStoreClaim" -}}
{{- .Values.keyStore.existingClaim | default (printf "%s-keys" (include "ws.fullname" .)) -}}
{{- end -}}

{{- define "ws.modelClaim" -}}
{{- .Values.modelCache.existingClaim | default (printf "%s-models" (include "ws.fullname" .)) -}}
{{- end -}}

{{- define "ws.pullSecrets" -}}
{{- with .Values.image.pullSecrets }}
imagePullSecrets:
{{- range . }}
  - name: {{ . | quote }}
{{- end }}
{{- end }}
{{- end -}}

{{/* Every pod of the chart: UID 10001, no service account token, no service environment
     variables (a release named `whispernib` would otherwise inject WHISPERNIB_* values). */}}
{{- define "ws.podDefaults" -}}
automountServiceAccountToken: false
enableServiceLinks: false
securityContext:
  runAsNonRoot: true
  runAsUser: 10001
  runAsGroup: 10001
  fsGroup: 10001
  fsGroupChangePolicy: OnRootMismatch
  seccompProfile:
    type: RuntimeDefault
{{- end -}}

{{- define "ws.readOnlySecurity" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities:
  drop: [ALL]
{{- end -}}

{{/* The backend: not read-only, as in the Compose project (the decoder writes beside itself). */}}
{{- define "ws.backendSecurity" -}}
allowPrivilegeEscalation: false
capabilities:
  drop: [ALL]
{{- end -}}

{{/* What the chart refuses to install, with the reason. */}}
{{- define "ws.validate" -}}
{{- $v := .Values -}}
{{- if not $v.backendKey.existingSecret -}}
{{- fail "backendKey.existingSecret is required: create the Secret with the backend key first (deploy/helm/README.md)" -}}
{{- end -}}
{{- if eq $v.image.variant "vulkan" -}}
{{- if $v.backend.allowCpu -}}{{- fail "backend.allowCpu is for the cuda image only" -}}{{- end -}}
{{- if $v.modelFetch.enabled -}}{{- fail "modelFetch is for the cuda image only; put the model on vulkan.modelsClaim" -}}{{- end -}}
{{- if or (not $v.backend.gpu.resourceName) (eq $v.backend.gpu.resourceName "nvidia.com/gpu") -}}
{{- fail "image.variant=vulkan needs backend.gpu.resourceName (amd.com/gpu or gpu.intel.com/i915)" -}}
{{- end -}}
{{- if not $v.vulkan.apiKeysSecret.existingSecret -}}{{- fail "vulkan.apiKeysSecret.existingSecret is required with image.variant=vulkan" -}}{{- end -}}
{{- if not $v.vulkan.modelsClaim -}}{{- fail "vulkan.modelsClaim is required with image.variant=vulkan" -}}{{- end -}}
{{- end -}}
{{- if $v.accounts.enabled -}}
{{- if not $v.accounts.publicUrl -}}{{- fail "accounts.publicUrl is required with accounts.enabled" -}}{{- end -}}
{{- if not $v.accounts.config.existingSecret -}}{{- fail "accounts.config.existingSecret is required with accounts.enabled" -}}{{- end -}}
{{- if not $v.accounts.sessionSecret.existingSecret -}}{{- fail "accounts.sessionSecret.existingSecret is required with accounts.enabled" -}}{{- end -}}
{{- if and $v.accounts.recheck.enabled (not $v.accounts.recheck.tokenKeySecret.existingSecret) -}}{{- fail "accounts.recheck.tokenKeySecret.existingSecret is required with accounts.recheck.enabled" -}}{{- end -}}
{{- end -}}
{{- if $v.ingress.enabled -}}
{{- if not $v.ingress.host -}}{{- fail "ingress.host is required with ingress.enabled" -}}{{- end -}}
{{- if not $v.ingress.tlsSecretName -}}{{- fail "ingress.tlsSecretName is required with ingress.enabled: the keys travel in every request, so the ingress serves HTTPS only" -}}{{- end -}}
{{- end -}}
{{- if $v.telemetry.enabled -}}
{{- if not $v.telemetry.exportEndpoint -}}{{- fail "telemetry.exportEndpoint is required with telemetry.enabled" -}}{{- end -}}
{{- if and (hasPrefix "http://" $v.telemetry.exportEndpoint) (not $v.telemetry.allowInsecureExport) (not (regexMatch "^http://(localhost|127\\.0\\.0\\.1|\\[::1\\])([:/]|$)" $v.telemetry.exportEndpoint)) -}}
{{- fail "telemetry.exportEndpoint is plaintext http:// to another host: use https://, or set telemetry.allowInsecureExport=true" -}}
{{- end -}}
{{- end -}}
{{- end -}}
