import os, time
import paho.mqtt.client as mqtt
from confluent_kafka import Producer

MQTT_HOST = os.getenv("MQTT_HOST", "localhost")
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
MQTT_USER = os.getenv("MQTT_USER", "")
MQTT_PASS = os.getenv("MQTT_PASS", "")
MQTT_PREFIX = os.getenv("MQTT_PREFIX", "ride")

KAFKA_BROKERS = os.getenv("KAFKA_BROKERS", "localhost:9092")
TOPIC_TELEM = os.getenv("TOPIC_TELEM", "ride.telemetry.v1")
TOPIC_EVENT = os.getenv("TOPIC_EVENT", "ride.events.v1")
TOPIC_BATCH = os.getenv("TOPIC_BATCH", "ride.batch.v1")

producer = Producer({"bootstrap.servers": KAFKA_BROKERS, "compression.type": "lz4"})


def on_connect(client, userdata, flags, rc):
    subs = [
        (f"{MQTT_PREFIX}/+/telemetry", 1),
        (f"{MQTT_PREFIX}/+/event", 1),
        (f"{MQTT_PREFIX}/+/batch", 1),
    ]
    for t, q in subs:
        client.subscribe(t, qos=q)


def on_message(client, userdata, msg):
    try:
        if msg.topic.endswith("/telemetry"):
            producer.produce(TOPIC_TELEM, value=msg.payload)
        elif msg.topic.endswith("/event"):
            producer.produce(TOPIC_EVENT, value=msg.payload)
        elif msg.topic.endswith("/batch"):
            producer.produce(TOPIC_BATCH, value=msg.payload)
        producer.poll(0)
    except Exception as e:
        print("produce error:", e)


def main():
    c = mqtt.Client(client_id="mqtt2kafka", clean_session=True)
    if MQTT_USER:
        c.username_pw_set(MQTT_USER, MQTT_PASS)
    c.on_connect = on_connect
    c.on_message = on_message
    c.connect(MQTT_HOST, MQTT_PORT, keepalive=60)
    c.loop_start()
    try:
        while True:
            producer.flush(0.1)
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        producer.flush(2)


if __name__ == "__main__":
    main()