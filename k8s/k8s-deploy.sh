#!/usr/bin/env bash
set -e

NAMESPACE="adaptive-orchestrator"

echo "=========================================================="
echo " Deploying Adaptive Orchestrator to Kubernetes Cluster "
echo "=========================================================="

if command -v docker &> /dev/null; then
    echo "0. Building Docker image adaptive-orchestrator:latest..."
    docker build -t adaptive-orchestrator:latest .
fi

echo "1. Applying Namespace..."
kubectl apply -f k8s/00-namespace.yaml

echo "2. Applying Resource Quotas & LimitRange..."
kubectl apply -f k8s/01-resource-quota.yaml

echo "3. Applying ConfigMap..."
kubectl apply -f k8s/02-configmap.yaml

echo "4. Deploying Server A (Small/Eco: Max 2GiB RAM, 1 Core)..."
kubectl apply -f k8s/03-backend-a.yaml

echo "5. Deploying Server B (Medium/Std: Max 4GiB RAM, 2 Cores)..."
kubectl apply -f k8s/04-backend-b.yaml

echo "6. Deploying Server C (Large/Perf: Max 8GiB RAM, 4 Cores)..."
kubectl apply -f k8s/05-backend-c.yaml

echo "7. Deploying Gateway (NodePort 30080)..."
kubectl apply -f k8s/06-gateway.yaml

echo "8. Applying AI Controller RBAC..."
kubectl apply -f k8s/07-ai-controller-rbac.yaml

echo "Waiting for deployments to roll out..."
kubectl rollout status deployment/backend-a -n "$NAMESPACE" --timeout=60s
kubectl rollout status deployment/backend-b -n "$NAMESPACE" --timeout=60s
kubectl rollout status deployment/backend-c -n "$NAMESPACE" --timeout=60s
kubectl rollout status deployment/gateway -n "$NAMESPACE" --timeout=60s

echo "Pod Status:"
kubectl get pods -n "$NAMESPACE" -o wide

echo "Service Access:"
kubectl get svc -n "$NAMESPACE"
echo "To access Gateway, run: kubectl port-forward svc/gateway 8000:8000 -n $NAMESPACE"
