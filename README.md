# WB-Profit-Engine 🚀

[![Docker Image CI/CD](https://github.com/arahakobyangg-maker/wb-profit-engine/actions/workflows/docker-publish.yml/badge.svg)](https://github.com/arahakobyangg-maker/wb-profit-engine/actions/workflows/docker-publish.yml)
![Python](https://img.shields.io/badge/Python-3.12-blue.svg)
![FastAPI](https://img.shields.io/badge/FastAPI-Clean_Architecture-009688.svg)
![Kubernetes](https://img.shields.io/badge/Kubernetes-Minikube_Ready-326CE5.svg)
![Apache Kafka](https://img.shields.io/badge/Apache_Kafka-KRaft_Event_Streaming-231F20.svg)
![Docker](https://img.shields.io/badge/Docker-7--Container_Cluster-2496ED.svg)

Production-grade, containerized & Kubernetes-orchestrated **Event-Driven Clean Architecture** platform for **Wildberries (WB) Sellers** to calculate unit-economics, marketplace deductions, net profit margins, target selling prices for **100% ROI** across buyout scenarios (`90%`, `75%`, `50%`), and asynchronously evaluate **SKU margin & return-logistics risk alerts** via **Apache Kafka**.

---

## 🏗 System Architecture (Labs 1–5: Docker, Kubernetes & Apache Kafka)

```text
                        [ Seller Client / CLI / Ingress ]
                                        │
                            (Nginx LB :80 / K8s NodePort :30080)
                                        ▼
┌───────────────────── PRODUCER TIER (Stateless Replicas) ────────────────────┐
│                                                                             │
│            [ wb-api Replica #1 ]             [ wb-api Replica #2 ]          │
│         (FastAPI + AIOKafkaProducer)      (FastAPI + AIOKafkaProducer)      │
│                                                                             │
└──────────────────┬────────────────────┬────────────────────┬────────────────┘
                   │                    │                    │
                   │ Sync SQL/Cache     │                    │ Async Event Stream
                   ▼                    ▼                    ▼
         [ PostgreSQL 16 ]       [ Redis 7 LRU ]    [ Apache Kafka 3.8 KRaft ]
          (PVC Storage)          (TTL: 3600s)       (Topic: wb.calculations.events)
                   ▲                    ▲                    │
                   │ Idempotent Alerts  │ Live Snapshot      │ Consumer Group:
                   │ (wb_price_alerts)  │                    │ wb-profit-analytics-group
                   └──────────┬─────────┴──────────┬─────────┘
                              │                    ▼
                       [ wb-consumer Microservice (:8001) ]
                     (AIOKafkaConsumer + PriceRiskAnalyzer)
```

### Clean Architecture Layers (`app/`)
- **`domain/`** — Pure mathematical unit-economics calculator (`calculator.py`), immutable entities (`entities.py`), domain events, and deterministic `PriceRiskAnalyzer` (`events.py`) with zero framework dependencies.
- **`application/`** — Use-case orchestration for both the **Producer Service** (`CalculateUnitEconomicsUseCase`) and the **Consumer Service** (`ProcessCalculationEventUseCase`).
- **`infrastructure/`** — Async SQLAlchemy + `asyncpg` repositories (`users`, `wb_tariffs`, `calculations`, `wb_price_alerts`), `RedisCache`, resilient `WBClient`, and `KafkaEventProducer` (`aiokafka`).
- **`presentation/`** — FastAPI REST routers (`api_router.py`), JWT `HS256` authentication, and Pydantic v2 DTOs.
- **`consumer_main.py`** — Standalone **Kafka Consumer Microservice** subscribing to `wb.calculations.events`, persisting idempotent price/risk alerts, and exposing `/health` & `/metrics` probes on port `8001`.

---

## ☸️ Lab 4 — Kubernetes Objects & Minikube Deployment (`k8s/`)

All declarative Kubernetes manifests reside in `k8s/` inside the isolated `wb-profit-engine` namespace:

| File | Kubernetes Object(s) | Purpose |
| :--- | :--- | :--- |
| `k8s/00-namespace.yaml` | `Namespace` | Isolates all cluster workloads under `wb-profit-engine` |
| `k8s/01-configmap.yaml` | `ConfigMap` (`wb-config`) | Non-sensitive service DNS hosts, Kafka topic/group, and WB coefficients |
| `k8s/02-credentials.yaml` | `Secret` (`wb-secrets`) | Database credentials and JWT signing secret |
| `k8s/03-postgres.yaml` | `PersistentVolumeClaim`, `Deployment`, `Service` | Stateful PostgreSQL 16 (`1Gi` PVC, `ClusterIP:5432`) |
| `k8s/04-redis.yaml` | `Deployment`, `Service` | Redis 7 LRU cache (`ClusterIP:6379`) |
| `k8s/05-kafka.yaml` | `Deployment`, `Service` | Apache Kafka 3.8.1 in single-node KRaft mode (`ClusterIP:9092`) |
| `k8s/06-wb-api-producer.yaml` | `Deployment` (`replicas: 2`), `Service` (`NodePort`) | Hardened non-root FastAPI Producer replicas (`:8000 -> 30080`) |
| `k8s/07-wb-consumer.yaml` | `Deployment`, `Service` (`ClusterIP`) | Dedicated Kafka Consumer microservice (`:8001/health`) |
| `k8s/08-ingress-and-networkpolicy.yaml` | `Ingress`, `NetworkPolicy` | Nginx Ingress routing (`10 rps` limit) & Zero-Trust backend isolation |
| `k8s/09-hpa.yaml` | `HorizontalPodAutoscaler` | Auto-scales `wb-api` between `2` and `5` pods at `70%` CPU |

### One-Command Minikube Deployment
```bash
chmod +x scripts/minikube_deploy.sh scripts/cli_demo.sh
./scripts/minikube_deploy.sh

# Forward service port and run end-to-end verification:
kubectl port-forward svc/wb-api-service 8080:8000 -n wb-profit-engine
BASE_URL=http://localhost:8080 ./scripts/cli_demo.sh
```

---

## 📨 Lab 5 — Event-Driven Messaging with Apache Kafka (Producer & Consumer)

1. **Producer Service (`wb-api`)**:
   - On every `POST /api/v1/wb/calculate` request, computes WB unit-economics across `90%`, `75%`, and `50%` buyout scenarios and publishes a `CalculationCompletedEvent` JSON message (partitioned by `nm_id`) to Kafka topic `wb.calculations.events`.
   - Returns `event_id` and `kafka_published: true` in the synchronous HTTP response (with resilient fallback if Kafka is offline).
2. **Consumer Service (`wb-consumer`)**:
   - Reads events asynchronously in consumer group `wb-profit-analytics-group` (`enable_auto_commit=False` with manual offset commit after DB persistence).
   - Evaluates SKU margin health via `PriceRiskAnalyzer` across four tiers:
     - `CRITICAL_LOSS` (`CRITICAL`): Negative net profit at `75%` buyout; computes exact RUB price increase required for `100%` ROI.
     - `RETURN_SENSITIVE` (`WARNING`): Profitable at `75%` buyout, but negative at `50%` buyout due to reverse logistics burden.
     - `SUBOPTIMAL_ROI` (`INFO`): Profitable across all scenarios, but realistic ROI `< 100%`.
     - `TARGET_ROI_ACHIEVED` (`OPTIMAL`): Realistic ROI `>= 100%`.
   - Persists alerts **idempotently** by `event_id` into PostgreSQL (`wb_price_alerts`) and updates live seller KPI snapshots in Redis (`wb:analytics:user:{id}`).

---

## 🐳 Docker Compose Deployment (7-Container Stack)

```bash
cp .env.example .env
sed -i "s/REPLACE_WITH_64_HEX_CHARACTER_CRYPTOGRAPHIC_SECRET/$(openssl rand -hex 32)/" .env
sed -i "s/REPLACE_WITH_32_CHAR_RANDOM_DB_PASSWORD/$(openssl rand -hex 16)/" .env

docker compose up -d --build
docker compose ps

BASE_URL=http://localhost:80 ./scripts/cli_demo.sh
```

---

## 🔌 REST API Endpoints

| Method | Endpoint | Auth | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/health` | Public | Healthcheck, Redis/Kafka Producer status & active pod/container ID |
| `POST` | `/api/v1/auth/register` | Public | Register a new WB Seller account |
| `POST` | `/api/v1/auth/login` | Public | Authenticate and obtain JWT Bearer token |
| `POST` | `/api/v1/wb/calculate` | Bearer JWT | Compute WB unit-economics & publish `CalculationCompletedEvent` to Kafka |
| `GET` | `/api/v1/wb/history` | Bearer JWT | Retrieve seller's synchronous calculation history from PostgreSQL |
| `GET` | `/api/v1/wb/alerts` | Bearer JWT | Retrieve asynchronous SKU risk & target-price alerts generated by `wb-consumer` |
| `GET` | `/api/v1/wb/analytics/summary` | Bearer JWT | Retrieve aggregated event-driven ROI & risk metrics from PostgreSQL + Redis |
| `GET` | `/docs` | Public | Interactive OpenAPI / Swagger UI documentation |
