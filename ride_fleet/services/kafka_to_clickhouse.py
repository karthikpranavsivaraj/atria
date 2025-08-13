import os, time
import msgpack
from clickhouse_driver import Client as CHClient
from confluent_kafka import Consumer

KAFKA_BROKERS = os.getenv("KAFKA_BROKERS", "localhost:9092")
TOPIC_TELEM = os.getenv("TOPIC_TELEM", "ride.telemetry.v1")
GROUP_ID = os.getenv("GROUP_ID", "ch-sink-telemetry")

CH_HOST = os.getenv("CH_HOST", "localhost")
CH_USER = os.getenv("CH_USER", "default")
CH_PASS = os.getenv("CH_PASS", "")
CH_DB = os.getenv("CH_DB", "default")


def main():
    consumer = Consumer({
        "bootstrap.servers": KAFKA_BROKERS,
        "group.id": GROUP_ID,
        "auto.offset.reset": "earliest",
        "enable.auto.commit": False,
    })
    consumer.subscribe([TOPIC_TELEM])

    ch = CHClient(host=CH_HOST, user=CH_USER, password=CH_PASS, database=CH_DB)

    insert_sql = (
        "INSERT INTO telemetry_features_1s "
        "(ts, device_id, seq_no, accel_rms_mg, gyro_rms_mdps, jerk_rms_mg, "
        " psd_0_3, psd_3_7, psd_7_20, speed_kmph, lat, lon, hdop) VALUES"
    )

    batch = []
    last_commit = time.time()

    while True:
        msg = consumer.poll(0.2)
        if msg is None:
            pass
        elif msg.error():
            print("Kafka err:", msg.error())
        else:
            try:
                obj = msgpack.unpackb(msg.value(), raw=False)
                ts_ms = int(obj.get("device_ts_ms", time.time() * 1000))
                row = (
                    ts_ms / 1000.0,  # ClickHouse DateTime64(3) accepts float seconds
                    obj["device_id"],
                    int(obj.get("seq_no", 0)),
                    int(obj.get("accel_rms_mg", 0)),
                    int(obj.get("gyro_rms_mdps", 0)),
                    int(obj.get("jerk_rms_mg", 0)),
                    int(obj.get("psd_0_3", 0)),
                    int(obj.get("psd_3_7", 0)),
                    int(obj.get("psd_7_20", 0)),
                    float(obj.get("speed_kmph", 0.0)),
                    float(obj.get("lat", 0.0)),
                    float(obj.get("lon", 0.0)),
                    float(obj.get("hdop", 0.0)),
                )
                batch.append(row)
            except Exception as e:
                print("decode/prepare err:", e)
                continue

        if len(batch) >= 1000 or (batch and time.time() - last_commit > 1.5):
            ch.execute(insert_sql, batch)
            consumer.commit(asynchronous=True)
            batch.clear()
            last_commit = time.time()


if __name__ == "__main__":
    main()