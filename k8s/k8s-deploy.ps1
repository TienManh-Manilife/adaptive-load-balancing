# PowerShell Deployment script for Kubernetes
param(
    [string]$Context = "",
    [string]$Namespace = "adaptive-orchestrator"
)

Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host " Deploying Adaptive Orchestrator to Kubernetes Cluster " -ForegroundColor Cyan
Write-Host "==========================================================" -ForegroundColor Cyan

if ($Context -ne "") {
    Write-Host "Switching context to $Context..."
    kubectl config use-context $Context
}

# Build image if docker command exists
if (Get-Command docker -ErrorAction SilentlyContinue) {
    Write-Host "0. Building Docker image adaptive-orchestrator:latest..." -ForegroundColor Cyan
    docker build -t adaptive-orchestrator:latest .
}

Write-Host "1. Applying Namespace..." -ForegroundColor Yellow
kubectl apply -f k8s/00-namespace.yaml

Write-Host "2. Applying Resource Quotas & LimitRange..." -ForegroundColor Yellow
kubectl apply -f k8s/01-resource-quota.yaml

Write-Host "3. Applying ConfigMap..." -ForegroundColor Yellow
kubectl apply -f k8s/02-configmap.yaml

Write-Host "4. Deploying Server A (Small/Eco: Max 2GiB RAM, 1 Core)..." -ForegroundColor Yellow
kubectl apply -f k8s/03-backend-a.yaml

Write-Host "5. Deploying Server B (Medium/Std: Max 4GiB RAM, 2 Cores)..." -ForegroundColor Yellow
kubectl apply -f k8s/04-backend-b.yaml

Write-Host "6. Deploying Server C (Large/Perf: Max 8GiB RAM, 4 Cores)..." -ForegroundColor Yellow
kubectl apply -f k8s/05-backend-c.yaml

Write-Host "7. Deploying Gateway (NodePort 30080)..." -ForegroundColor Yellow
kubectl apply -f k8s/06-gateway.yaml

Write-Host "8. Applying AI Controller RBAC..." -ForegroundColor Yellow
kubectl apply -f k8s/07-ai-controller-rbac.yaml

Write-Host "`nWaiting for deployments to be ready..." -ForegroundColor Cyan
kubectl rollout status deployment/backend-a -n $Namespace --timeout=60s
kubectl rollout status deployment/backend-b -n $Namespace --timeout=60s
kubectl rollout status deployment/backend-c -n $Namespace --timeout=60s
kubectl rollout status deployment/gateway -n $Namespace --timeout=60s

Write-Host "`nAll pods status:" -ForegroundColor Green
kubectl get pods -n $Namespace -o wide

Write-Host "`nService Access:" -ForegroundColor Green
kubectl get svc -n $Namespace

Write-Host "`nTo access Gateway locally, run:" -ForegroundColor White
Write-Host "  kubectl port-forward svc/gateway 8000:8000 -n $Namespace" -ForegroundColor Yellow
Write-Host "Or open http://localhost:30080 if using NodePort/Minikube" -ForegroundColor Yellow
