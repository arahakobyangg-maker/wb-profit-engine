# WB-Profit-Engine — Lab 4 & Lab 5 Architecture & Implementation Plan (Spec-Kit 03)

## 1. Executive Baseline Audit (Previous Work: Labs 1–3)

Prior to Labs 4 and 5, `WB-Profit-Engine` implemented a **5-container Zero-Trust Docker Compose cluster**:
- **`nginx-lb` (`nginx:1.25-alpine`)**: Public entrypoint (`:80`), rate limiting (`10 req/s`), and upstream failover/load balancing across stateless FastAPI replicas.
- **`wb-api-1` & `wb-api-2` (Python 3.12 / FastAPI)**: Clean Architecture (`domain`, `application`, `infrastructure`, `presentation`, `core`) executing Wildberries unit-economics math across `90%`, `75%`, and `50%` buyout scenarios, JWT `HS256` + `bcrypt` seller authentication, non-root `UID 10001`, and `served_by_container` telemetry.
- **`postgres-db` (`postgres:16-alpine`)**: Async `SQLAlchemy 2.0` + `asyncpg` storing `users`, `wb_tariffs` (auto-seeded categories), and `calculations` on an internal-only bridge network.
- **`redis-cache` (`redis:7-alpine`)**: Async cache (`wb:product:{nm_id}`, `TTL=3600s`) buffering Wildberries Public Card API v2 lookups.

---

## 2. Lab 4 Plan — Kubernetes Orchestration & Minikube Deployment

### Objective
Translate the containerized Clean Architecture stack into declarative **Kubernetes objects** (`k8s/`) and automate local single-node cluster deployment on **Minikube**.

### Required Kubernetes Objects (`k8s/`)
1. **`00-namespace.yaml` (`Namespace`)**: Dedicated `wb-profit-engine` namespace isolating all workloads, secrets, and network policies.
2. **`01-configmap.yaml` (`ConfigMap` — `wb-config`)**: Externalizes non-sensitive environment configuration (PostgreSQL/Redis/Kafka service DNS hostnames, ports, topic names, and Wildberries tariff defaults).
3. **`02-credentials.yaml` (`Secret` — `wb-secrets`)**: Externalizes sensitive credentials (`POSTGRES_USER`, `POSTGRES_PASSWORD`, `JWT_SECRET_KEY`).
4. **`03-postgres.yaml` (`PersistentVolumeClaim` + `Deployment` + `ClusterIP Service`)**:
   - `postgres-pvc` (`1Gi`, `ReadWriteOnce`) ensuring stateful data durability across pod restarts.
   - `postgres-db` Deployment (`postgres:16-alpine`) with `pg_isready` liveness/readiness probes and internal `ClusterIP` Service (`:5432`).
5. **`04-redis.yaml` (`Deployment` + `ClusterIP Service`)**:
   - `redis-cache` Deployment (`redis:7-alpine`, `128mb` `allkeys-lru`) with `redis-cli ping` probes and internal `ClusterIP` Service (`:6379`).
6. **`05-kafka.yaml` (`Deployment` + `ClusterIP Service`)**:
   - `kafka-broker` Deployment (`apache/kafka:3.8.1` in single-node **KRaft** controller+broker mode — zero legacy ZooKeeper dependency) with internal `ClusterIP` Service (`:9092`).
7. **`06-wb-api-producer.yaml` (`Deployment` + `NodePort Service`)**:
   - `wb-api` Deployment (`replicas: 2`, `imagePullPolicy: IfNotPresent`, non-root `runAsUser: 10001`, `/api/v1/health` HTTP liveness/readiness probes).
   - `wb-api-service` (`NodePort` `:8000 -> 30080`) providing native Kubernetes round-robin service load balancing across API pods and instant host access via `minikube service`.
8. **`07-wb-consumer.yaml` (`Deployment` + `ClusterIP Service`)**:
   - `wb-consumer` Deployment executing `python -m app.consumer_main` with HTTP `/health` probes (`:8001`).
9. **`08-ingress-and-networkpolicy.yaml` (`Ingress` + `NetworkPolicy`)**:
   - `wb-ingress` (`networking.k8s.io/v1`, `nginx` class) routing external HTTP traffic to `wb-api-service:8000`.
   - `backend-zero-trust-policy` (`NetworkPolicy`) restricting ingress on `postgres-db` (`5432`), `redis-cache` (`6379`), and `kafka-broker` (`9092`) exclusively to `wb-api` and `wb-consumer` pods.
10. **`09-hpa.yaml` (`HorizontalPodAutoscaler`)**:
    - `wb-api-hpa` (`autoscaling/v2`) dynamically scaling `wb-api` between `2` and `5` pods at `70%` average CPU utilization.
11. **`scripts/minikube_deploy.sh`**:
    - End-to-end script starting Minikube, building `wb-profit-engine:latest` directly inside Minikube's Docker daemon (`eval $(minikube docker-env)`), applying `k8s/`, waiting for rollout readiness, and verifying pod health.

---

## 3. Lab 5 Plan — Event-Driven Messaging with Apache Kafka (Producer & Consumer)

### Objective
Decouple synchronous unit-economics calculation from asynchronous **SKU Margin Risk & Price-Alert Analytics** using **Apache Kafka** with dedicated **Producer** and **Consumer** microservices.

### Event-Driven Architecture Flow
```text
[ Seller Request: POST /api/v1/wb/calculate ]
                     │
                     ▼
     ┌───────────────────────────────┐
     │  SERVICE 1: PRODUCER (wb-api) │  ──► Sync HTTP 200 (3 Buyout Scenarios + event_id)
     └───────────────┬───────────────┘
                     │ Publishes JSON Event (key = nm_id)
                     ▼
     ┌───────────────────────────────┐
     │   APACHE KAFKA (KRaft Mode)   │
     │ Topic: wb.calculations.events │
     └───────────────┬───────────────┘
                     │ Async Stream (Group: wb-profit-analytics-group)
                     ▼
     ┌───────────────────────────────┐
     │ SERVICE 2: CONSUMER           │
     │ (wb-consumer microservice)    │
     └───────┬───────────────┬───────┘
             │               │
             ▼               ▼
   [ PostgreSQL ]         [ Redis ]
  wb_price_alerts     wb:analytics:user:{id}
 (Idempotent Alerts)  (Real-Time KPI Counters)
```

### Microservice Responsibilities
1. **Producer Service (`wb-api` — `app/infrastructure/kafka_producer.py` & `CalculateUnitEconomicsUseCase`)**:
   - Uses `aiokafka.AIOKafkaProducer` to emit `CalculationCompletedEvent` messages to topic `wb.calculations.events` partitioned by `nm_id`.
   - Implements resilient non-blocking fallback: if Kafka is offline or disabled, synchronous calculation still succeeds (`kafka_published: false`).
2. **Consumer Service (`wb-consumer` — `app/consumer_main.py` & `ProcessCalculationEventUseCase`)**:
   - Standalone microservice subscribing to `wb.calculations.events` (`AIOKafkaConsumer`, manual offset commit after successful persistence).
   - Executes pure domain `PriceRiskAnalyzer` classifying each SKU calculation into:
     - `CRITICAL_LOSS` (`CRITICAL`): Negative net profit at realistic `75%` buyout; computes exact price increase needed for `100%` ROI.
     - `RETURN_SENSITIVE` (`WARNING`): Profitable at `75%` buyout, but negative at `50%` buyout due to reverse logistics burden.
     - `SUBOPTIMAL_ROI` (`INFO`): Positive profit across all buyout tiers, but realistic ROI `< 100%`.
     - `TARGET_ROI_ACHIEVED` (`OPTIMAL`): Realistic ROI `>= 100%`.
   - Persists alerts **idempotently** (keyed by unique `event_id`) to PostgreSQL table `wb_price_alerts` and updates real-time seller counters in Redis (`wb:analytics:user:{user_id}`).
   - Exposes `/health` and `/metrics` on `:8001` for Kubernetes/Docker health checks.
3. **Verification APIs & CLI Demo**:
   - `GET /api/v1/wb/alerts`: Lists asynchronous price/margin alerts generated by the Consumer service.
   - `GET /api/v1/wb/analytics/summary`: Returns aggregated real-time event metrics processed by the Consumer service.
   - `scripts/cli_demo.sh`: Automated end-to-end verification of Auth, Calculation, Kafka Producer -> Consumer processing, and Load Balancing.
