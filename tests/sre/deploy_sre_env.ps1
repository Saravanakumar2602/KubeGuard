# KubeGuard AI — Phase 34 Isolated Kind SRE Test Environment Setup Script
# Usage: .\tests\sre\deploy_sre_env.ps1

$ErrorActionPreference = "Stop"
$CLUSTER_NAME = "kubeguard-sre-e2e"
$NAMESPACE = "kubeguard-sre-test"

Write-Host "=======================================================" -ForegroundColor Cyan
Write-Host " KubeGuard AI — SRE Isolated Kind Cluster Deployer" -ForegroundColor Cyan
Write-Host "=======================================================" -ForegroundColor Cyan

# 1. Check Kind installation
if (-not (Get-Command kind -ErrorAction SilentlyContinue)) {
    Write-Host "[!] 'kind' CLI is not installed or not in PATH." -ForegroundColor Red
    exit 1
}

# 2. Check if cluster exists
$existing = kind get clusters | Select-String -Pattern "^$CLUSTER_NAME$"
if ($existing) {
    Write-Host "[+] Kind cluster '$CLUSTER_NAME' already exists." -ForegroundColor Yellow
} else {
    Write-Host "[+] Creating Kind cluster '$CLUSTER_NAME'..." -ForegroundColor Green
    kind create cluster --name $CLUSTER_NAME
}

# 3. Create Namespace & Deploy Helm Chart
Write-Host "[+] Creating test namespace '$NAMESPACE'..." -ForegroundColor Green
kubectl create namespace $NAMESPACE --dry-run=client -o yaml | kubectl apply -f -

Write-Host "[+] Installing KubeGuard Helm release into '$NAMESPACE'..." -ForegroundColor Green
helm upgrade --install kubeguard ./helm/kubeguard `
  --namespace $NAMESPACE `
  --set healing.enabled=false `
  --set healing.dryRun=true `
  --set fleet.enabled=false `
  --set rollout.autoPromotion=false

Write-Host "[✓] SRE Test Environment Deployment Complete!" -ForegroundColor Green
