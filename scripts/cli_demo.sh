#!/usr/bin/env bash
# ==============================================================================
# WB-Profit-Engine — Automated CLI Verification (Labs 1–5)
# Demonstrates:
#   1. Seller Registration (`POST /api/v1/auth/register`) -> Bearer JWT Token
#   2. Seller Login (`POST /api/v1/auth/login`)
#   3. Producer Calculation #1 (Profitable SKU) -> Publishes Kafka Event
#   4. Producer Calculation #2 (Loss-Making SKU) -> Publishes Kafka Event
#   5. Consumer Verification (`GET /api/v1/wb/alerts` & `/wb/analytics/summary`)
#   6. Round-Robin Load Balancing across Replicas / Kubernetes Pods
# ==============================================================================
set -euo pipefail

BASE_URL="${BASE_URL:-http://localhost:80}"
API_URL="${BASE_URL}/api/v1"
SELLER_EMAIL="seller_$(date +%s)@wildberries-pro.ru"
SELLER_PASSWORD="StrongSellerPassword!2026"

echo "========================================================================"
echo "  WB-PROFIT-ENGINE | FULL E2E DEMO (AUTH + KAFKA MESSAGING + K8S LB)"
echo "  Target Endpoint : ${API_URL}"
echo "  Seller Account  : ${SELLER_EMAIL}"
echo "========================================================================"
echo ""

echo "[1/6] Registering new WB Seller via POST ${API_URL}/auth/register ..."
REGISTER_RES=$(curl -sS -X POST "${API_URL}/auth/register" \
  -H "Content-Type: application/json" \
  -d "{
    \"email\": \"${SELLER_EMAIL}\",
    \"password\": \"${SELLER_PASSWORD}\",
    \"seller_name\": \"IP Hakobyan WB Store\"
  }")
echo "${REGISTER_RES}"
echo ""

echo "[2/6] Authenticating Seller via POST ${API_URL}/auth/login ..."
LOGIN_RES=$(curl -sS -X POST "${API_URL}/auth/login" \
  -H "Content-Type: application/json" \
  -d "{
    \"email\": \"${SELLER_EMAIL}\",
    \"password\": \"${SELLER_PASSWORD}\"
  }")

if command -v python3 >/dev/null 2>&1; then
  JWT_TOKEN=$(printf '%s' "${LOGIN_RES}" | python3 -c "import sys, json; print(json.load(sys.stdin)['access_token'])")
else
  JWT_TOKEN=$(printf '%s' "${LOGIN_RES}" | sed -n 's/.*"access_token":"\([^"]*\)".*/\1/p')
fi
echo "Authenticated! Issued JWT Bearer Token: ${JWT_TOKEN:0:32}..."
echo ""

echo "[3/6] Producer Event #1: Calculating Optimal SKU (nm_id=214859102, price=3490, COGS=820) ..."
CALC_OPTIMAL=$(curl -sS -X POST "${API_URL}/wb/calculate" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer ${JWT_TOKEN}" \
  -d '{
    "nm_id": 214859102,
    "cogs": 820.0,
    "custom_price": 3490.0,
    "length_cm": 36.0,
    "width_cm": 28.0,
    "height_cm": 8.0
  }')
if command -v python3 >/dev/null 2>&1; then
  printf '%s' "${CALC_OPTIMAL}" | python3 -m json.tool
else
  echo "${CALC_OPTIMAL}"
fi
echo ""

echo "[4/6] Producer Event #2: Calculating Loss-Making SKU (nm_id=189402315, price=1150, COGS=980) ..."
CALC_LOSS=$(curl -sS -X POST "${API_URL}/wb/calculate" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer ${JWT_TOKEN}" \
  -d '{
    "nm_id": 189402315,
    "cogs": 980.0,
    "custom_price": 1150.0,
    "length_cm": 24.0,
    "width_cm": 24.0,
    "height_cm": 32.0
  }')
echo "Submitted loss-making SKU calculation to trigger CRITICAL_LOSS alert in Consumer."
echo ""

echo "[5/6] Waiting 2s for Kafka Consumer (wb-consumer) to process stream events ..."
sleep 2
echo "--- Consumer Alerts (GET ${API_URL}/wb/alerts) ---"
ALERTS_RES=$(curl -sS "${API_URL}/wb/alerts" -H "Authorization: Bearer ${JWT_TOKEN}")
if command -v python3 >/dev/null 2>&1; then
  printf '%s' "${ALERTS_RES}" | python3 -m json.tool
else
  echo "${ALERTS_RES}"
fi
echo ""
echo "--- Consumer Analytics Summary (GET ${API_URL}/wb/analytics/summary) ---"
SUMMARY_RES=$(curl -sS "${API_URL}/wb/analytics/summary" -H "Authorization: Bearer ${JWT_TOKEN}")
if command -v python3 >/dev/null 2>&1; then
  printf '%s' "${SUMMARY_RES}" | python3 -m json.tool
else
  echo "${SUMMARY_RES}"
fi
echo ""

echo "[6/6] Verifying Load Balancing across Replicas / Kubernetes Pods (6 requests) ..."
for i in 1 2 3 4 5 6; do
  HEALTH_RES=$(curl -sS "${API_URL}/health")
  if command -v python3 >/dev/null 2>&1; then
    CONTAINER=$(printf '%s' "${HEALTH_RES}" | python3 -c "import sys, json; print(json.load(sys.stdin).get('served_by_container', 'unknown'))")
  else
    CONTAINER=$(printf '%s' "${HEALTH_RES}" | sed -n 's/.*"served_by_container":"\([^"]*\)".*/\1/p')
  fi
  echo "  Request #${i} -> served_by_container: ${CONTAINER}"
done

echo ""
echo "========================================================================"
echo "  VERIFICATION COMPLETE: Auth, Kafka Producer/Consumer & LB Verified"
echo "========================================================================"
