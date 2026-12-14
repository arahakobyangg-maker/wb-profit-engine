#!/usr/bin/env bash
# ==============================================================================
# WB-Profit-Engine — Lab 4 & Lab 5 Automated Minikube Deployment Script
# Deploys:
#   - Namespace (`wb-profit-engine`), ConfigMap (`wb-config`), Secret (`wb-secrets`)
#   - PostgreSQL 16 (`PersistentVolumeClaim` + `Deployment` + `ClusterIP`)
#   - Redis 7 Cache (`Deployment` + `ClusterIP`)
#   - Apache Kafka 3.8.1 in KRaft Mode (`Deployment` + `ClusterIP`)
#   - Producer Service: `wb-api` (2 Replicas + `NodePort` + `HPA` + `Ingress`)
#   - Consumer Service: `wb-consumer` (`Deployment` + `ClusterIP`)
#   - Zero-Trust `NetworkPolicy`
# ==============================================================================
set -euo pipefail

NAMESPACE="wb-profit-engine"
IMAGE_NAME="wb-profit-engine:latest"

echo "========================================================================"
echo "  WB-PROFIT-ENGINE | KUBERNETES & MINIKUBE DEPLOYMENT (LAB 4 & LAB 5)"
echo "========================================================================"

for cmd in minikube kubectl docker; do
  if ! command -v "${cmd}" >/dev/null 2>&1; then
    echo "ERROR: Required command '${cmd}' is not installed." >&2
    exit 1
  fi
done

echo "[1/6] Ensuring Minikube cluster is running ..."
if ! minikube status >/dev/null 2>&1; then
  minikube start --cpus=2 --memory=4096 --driver=docker
else
  echo "  Minikube is already running."
fi

echo "[2/6] Building '${IMAGE_NAME}' inside Minikube's Docker daemon ..."
eval "$(minikube -p minikube docker-env)"
docker build -t "${IMAGE_NAME}" .

echo "[3/6] Applying Namespace, ConfigMap, and Cryptographic Kubernetes Secret ..."
kubectl apply -f k8s/00-namespace.yaml
kubectl apply -f k8s/01-configmap.yaml

if ! kubectl get secret wb-secrets -n "${NAMESPACE}" >/dev/null 2>&1; then
  DB_PASS="$(openssl rand -hex 16)"
  JWT_KEY="$(openssl rand -hex 32)"
  kubectl create secret generic wb-secrets \
    -n "${NAMESPACE}" \
    --from-literal=POSTGRES_USER="wb_admin" \
    --from-literal=POSTGRES_PASSWORD="${DB_PASS}" \
    --from-literal=JWT_SECRET_KEY="${JWT_KEY}"
else
  echo "  Secret 'wb-secrets' already exists in namespace '${NAMESPACE}'."
fi

echo "[4/6] Deploying Stateful & Messaging Infrastructure (PostgreSQL, Redis, Kafka KRaft) ..."
kubectl apply -f k8s/03-postgres.yaml
kubectl apply -f k8s/04-redis.yaml
kubectl apply -f k8s/05-kafka.yaml

echo "  Waiting for PostgreSQL, Redis, and Kafka pods to become Ready ..."
kubectl rollout status deployment/postgres-db -n "${NAMESPACE}" --timeout=120s
kubectl rollout status deployment/redis-cache -n "${NAMESPACE}" --timeout=120s
kubectl rollout status deployment/kafka-broker -n "${NAMESPACE}" --timeout=180s

echo "[5/6] Deploying Producer (wb-api x2) & Consumer (wb-consumer) Microservices + Policies ..."
kubectl apply -f k8s/06-wb-api-producer.yaml
kubectl apply -f k8s/07-wb-consumer.yaml
kubectl apply -f k8s/08-ingress-and-networkpolicy.yaml
kubectl apply -f k8s/09-hpa.yaml

kubectl rollout status deployment/wb-api -n "${NAMESPACE}" --timeout=120s
kubectl rollout status deployment/wb-consumer -n "${NAMESPACE}" --timeout=120s

echo "[6/6] Cluster Status in Namespace '${NAMESPACE}':"
kubectl get pods,svc,pvc,ingress,hpa -n "${NAMESPACE}"

echo ""
echo "========================================================================"
echo "  DEPLOYMENT READY!"
echo "  To expose API locally and run end-to-end verification (Lab 4 + Lab 5):"
echo "    kubectl port-forward svc/wb-api-service 8080:8000 -n ${NAMESPACE}"
echo "    BASE_URL=http://localhost:8080 ./scripts/cli_demo.sh"
echo "========================================================================"
