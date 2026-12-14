# Lab 4 & Lab 5 Implementation Plan

Ամբողջական տեխնիկական և ճարտարապետական պլանը ներկայացված է `specs/03-lab4-lab5-plan.md` նիշքում, իսկ Kubernetes օբյեկտները՝ `k8s/` թղթապանակում։

## Հակիրճ քայլերի ամփոփում

### Lab 4 — Kubernetes & Minikube
1. **`k8s/00-namespace.yaml`** — `wb-profit-engine` մեկուսացված տիրույթ (Namespace)։
2. **`k8s/01-configmap.yaml` և `k8s/02-credentials.yaml`** — միջավայրի փոփոխականների և գաղտնագրված տվյալների տարանջատում։
3. **`k8s/03-postgres.yaml` և `k8s/04-redis.yaml`** — տվյալների բազայի (`PersistentVolumeClaim` + `Deployment` + `ClusterIP`) և քեշավորման ծառայությունների տեղակայում։
4. **`k8s/05-kafka.yaml`** — Apache Kafka (KRaft ռեժիմով, առանց ZooKeeper-ի) հաղորդագրությունների բրոքերի տեղակայում։
5. **`k8s/06-wb-api-producer.yaml` և `k8s/09-hpa.yaml`** — հիմնական ծառայության (Producer) 2 օրինակով տեղակայում, `NodePort` բեռի բաշխում և ավտոմատ մասշտաբավորում (`HorizontalPodAutoscaler`)։
6. **`k8s/07-wb-consumer.yaml`** — առանձին սպառող (Consumer) միկրոծառայության տեղակայում։
7. **`k8s/08-ingress-and-networkpolicy.yaml`** — մուտքային երթուղավորում (`Ingress`) և ներքին ցանցային անվտանգություն (`NetworkPolicy`)։
8. **`scripts/minikube_deploy.sh`** — Minikube-ում ավտոմատ կառուցման և տեղակայման սկրիպտ։

### Lab 5 — Event-Driven Messaging (Kafka Producer & Consumer)
1. **Producer ծառայություն (`wb-api`)** — յուրաքանչյուր հաշվարկից հետո `aiokafka`-ի միջոցով ուղարկում է `CalculationCompletedEvent` հաղորդագրություն `wb.calculations.events` հոսքին։
2. **Consumer ծառայություն (`wb-consumer`, `app/consumer_main.py`)** — կարդում է հաղորդագրությունները, `PriceRiskAnalyzer`-ով գնահատում է վաճառողի վնասի և վերադարձի ռիսկերը (`CRITICAL_LOSS`, `RETURN_SENSITIVE`, `SUBOPTIMAL_ROI`, `TARGET_ROI_ACHIEVED`), պահպանում է ծանուցումները PostgreSQL-ի `wb_price_alerts` աղյուսակում (իդեմպոտենտ կերպով՝ ըստ `event_id`-ի) և թարմացնում է իրական ժամանակի վիճակագրությունը Redis-ում։
3. **Ստուգման վերջնակետեր** — `GET /api/v1/wb/alerts` և `GET /api/v1/wb/analytics/summary`։
