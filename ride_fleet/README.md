# Ride Fleet Starter Kit (Self‑hosted/Hybrid)

This folder contains a minimal end‑to‑end implementation for a scalable Ride Quality Assessment data pipeline:

- ESP32 firmware with edge feature extraction and MessagePack framing
- Edge Collector (Python): serial → MQTT (real‑time), Parquet+ZSTD batch uploads
- MQTT→Kafka bridge (Python)
- Kafka→ClickHouse sink (Python)
- Infra via Docker Compose: EMQX (MQTT), Redpanda (Kafka), MinIO (S3), ClickHouse

---

## 1) Start core infrastructure

Prerequisites: Docker Desktop.

1. Open a terminal in this folder
2. Start services:
   - Windows PowerShell:
     - `docker compose -f infra/docker-compose.yml up -d`
3. After a minute, verify:
   - EMQX: http://localhost:18083 (management UI)
   - MinIO: http://localhost:9001 (console; user `minio`, pass `minio123`)
   - Redpanda: Kafka at `localhost:9092`
   - ClickHouse: HTTP `localhost:8123`

Create ClickHouse tables:
- `docker exec -i $(docker ps -qf "name=clickhouse") clickhouse-client -q "$(Get-Content infra/clickhouse_ddl.sql -Raw)"` (PowerShell)
  - Or open the ClickHouse UI/client and run `infra/clickhouse_ddl.sql`.

---

## 2) Flash ESP32 firmware (optional demo)

- File: `firmware/ride_node.ino`
- Libraries: Adafruit_MPU6050, Adafruit Unified Sensor, TinyGPSPlus, ArduinoJson
- Set pins per your board wiring. The sketch emits MessagePack frames over USB serial (115200).

---

## 3) Run Edge Collector (serial → MQTT + Parquet batches)

Prerequisites: Python 3.10+.

Install deps:
- `pip install -r edge/requirements.txt`

Environment (examples):
- `SERIAL_PORT=COM5` (Windows; Linux e.g. `/dev/ttyUSB0`)
- `MQTT_HOST=localhost` `MQTT_PORT=1883`
- `DEVICE_ID=veh-001`
- Batch upload (choose one):
  - `PRESIGNED_URL=...` (direct pre‑signed PUT)
  - or `PRESIGN_ENDPOINT=http://your-presign-service/presign` (returns `{ url: ... }`)

Run:
- `python edge/edge_collector.py`

Notes:
- The collector publishes real‑time telemetry/events to MQTT topics `ride/{device_id}/...`
- It also writes 60s Parquet+ZSTD micro‑batches to `edge/batches/` and uploads via pre‑signed URL if set.

---

## 4) Bridge MQTT → Kafka

Install deps:
- `pip install -r services/requirements.txt`

Run bridge:
- `python services/mqtt2kafka.py`

Env options:
- `MQTT_HOST=localhost` `MQTT_PORT=1883`
- `KAFKA_BROKERS=localhost:9092`

It subscribes to:
- `ride/+/telemetry` → topic `ride.telemetry.v1`
- `ride/+/event` → topic `ride.events.v1`
- `ride/+/batch` → topic `ride.batch.v1`

---

## 5) Sink Kafka → ClickHouse (hot analytics)

Run:
- `python services/kafka_to_clickhouse.py`

Env:
- `KAFKA_BROKERS=localhost:9092`
- `CH_HOST=localhost` `CH_USER=default` `CH_PASS=` `CH_DB=default`

This inserts rows into `telemetry_features_1s` with ~1–2s latency.

---

## 6) Observing data

- EMQX dashboard: live MQTT messages & connections
- ClickHouse: query `SELECT * FROM telemetry_features_1s ORDER BY ts DESC LIMIT 10;`
- MinIO: see uploaded batch files in the configured bucket (if using pre‑signed URLs)

---

## 7) Production notes

- Enable TLS/mTLS on EMQX and SASL/TLS on Kafka; rotate device certificates
- Use EMQX native bridge to Kafka for higher throughput (optional)
- Shard Kafka topics by hash(device_id); use multiple partitions
- Scale ClickHouse horizontally; set TTL to 7–14 days for hot data
- Store long‑term aggregates in Parquet on MinIO/S3 with ZSTD

---

## 8) Troubleshooting

- No data in ClickHouse: ensure mqtt2kafka is running; check Kafka topic creation; verify EMQX is receiving messages
- Edge serial parse errors: check baud rate and USB port; ensure firmware is running
- Presigned upload failures: verify URL validity and CORS; try `PRESIGNED_URL` first for a smoke test