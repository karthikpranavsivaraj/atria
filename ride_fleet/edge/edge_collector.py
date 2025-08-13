import os, time, struct, threading, queue, json, tempfile
import serial
import msgpack
import pyarrow as pa
import pyarrow.parquet as pq
from datetime import datetime, timezone
import paho.mqtt.client as mqtt
import requests

SERIAL_PORT = os.getenv("SERIAL_PORT", "COM5")  # e.g., /dev/ttyUSB0 on Linux
SERIAL_BAUD = int(os.getenv("SERIAL_BAUD", "115200"))

MQTT_HOST = os.getenv("MQTT_HOST", "localhost")
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
MQTT_USER = os.getenv("MQTT_USER", "")
MQTT_PASS = os.getenv("MQTT_PASS", "")
MQTT_PREFIX = os.getenv("MQTT_PREFIX", "ride")

DEVICE_ID = os.getenv("DEVICE_ID", "veh-001")

# Batch settings
BATCH_SECONDS = int(os.getenv("BATCH_SECONDS", "60"))
LOCAL_BATCH_DIR = os.getenv("LOCAL_BATCH_DIR", "./batches")
os.makedirs(LOCAL_BATCH_DIR, exist_ok=True)

# Pre-signed upload (option A: direct presigned URL provided via env or REST)
PRESIGN_ENDPOINT = os.getenv("PRESIGN_ENDPOINT", "")  # optional service to get URLs
PRESIGNED_URL = os.getenv("PRESIGNED_URL", "")        # static for demo

# Message queues
telemetry_q = queue.Queue()
snippet_q = queue.Queue()


def mqtt_client():
    client = mqtt.Client(client_id=f"edge-{DEVICE_ID}", clean_session=False)
    if MQTT_USER:
        client.username_pw_set(MQTT_USER, MQTT_PASS)
    client.connect(MQTT_HOST, MQTT_PORT, keepalive=60)
    client.loop_start()
    return client


def publish_mqtt(client, topic, payload: bytes, props=None):
    client.publish(topic, payload, qos=1)


def read_frames():
    ser = serial.Serial(SERIAL_PORT, SERIAL_BAUD, timeout=1)
    MAGIC = b"RIDE"
    buf = bytearray()
    while True:
        chunk = ser.read(256)
        if not chunk:
            continue
        buf.extend(chunk)
        while True:
            idx = buf.find(MAGIC)
            if idx < 0 or len(buf) < idx + 6:
                break
            # strip leading noise
            if idx > 0:
                del buf[:idx]
            # length
            if len(buf) < 6:
                break
            length = buf[4] | (buf[5] << 8)
            if len(buf) < 6 + length:
                break
            payload = bytes(buf[6:6 + length])
            del buf[:6 + length]
            try:
                obj = msgpack.unpackb(payload, raw=False)
                t = obj.get("type")
                if t == "telemetry_features":
                    telemetry_q.put(obj)
                elif t == "event_snippet_chunk":
                    snippet_q.put(obj)
            except Exception as e:
                print("msgpack decode error:", e)


def uploader_upload(path: str, content_type="application/octet-stream") -> str:
    # Option A: direct presigned URL
    if PRESIGNED_URL:
        with open(path, "rb") as f:
            r = requests.put(PRESIGNED_URL, data=f, headers={"Content-Type": content_type})
            r.raise_for_status()
        return PRESIGNED_URL.split("?")[0]
    # Option B: call a presign service
    if PRESIGN_ENDPOINT:
        name = os.path.basename(path)
        r = requests.post(PRESIGN_ENDPOINT, json={"object": name, "content_type": content_type})
        r.raise_for_status()
        url = r.json()["url"]
        with open(path, "rb") as f:
            r2 = requests.put(url, data=f, headers={"Content-Type": content_type})
            r2.raise_for_status()
        return url.split("?")[0]
    # Fallback: local URL
    return f"file://{os.path.abspath(path)}"


def telemetry_worker():
    client = mqtt_client()
    # batch buffers per column
    col_ts = []
    col_device_id = []
    col_seq_no = []
    col_accel = []
    col_gyro = []
    col_jerk = []
    col_psd1 = []
    col_psd2 = []
    col_psd3 = []
    col_speed = []
    col_lat = []
    col_lon = []
    col_hdop = []

    batch_start = time.time()
    schema = pa.schema([
        ("ts", pa.timestamp("ms")),
        ("device_id", pa.string()),
        ("seq_no", pa.int32()),
        ("accel_rms_mg", pa.int32()),
        ("gyro_rms_mdps", pa.int32()),
        ("jerk_rms_mg", pa.int32()),
        ("psd_0_3", pa.int32()),
        ("psd_3_7", pa.int32()),
        ("psd_7_20", pa.int32()),
        ("speed_kmph", pa.float32()),
        ("lat", pa.float64()),
        ("lon", pa.float64()),
        ("hdop", pa.float32()),
    ])

    def flush_batch():
        nonlocal batch_start
        if not col_ts:
            return None
        table = pa.Table.from_arrays([
            pa.array(col_ts, type=pa.timestamp("ms")),
            pa.array(col_device_id, type=pa.string()),
            pa.array(col_seq_no, type=pa.int32()),
            pa.array(col_accel, type=pa.int32()),
            pa.array(col_gyro, type=pa.int32()),
            pa.array(col_jerk, type=pa.int32()),
            pa.array(col_psd1, type=pa.int32()),
            pa.array(col_psd2, type=pa.int32()),
            pa.array(col_psd3, type=pa.int32()),
            pa.array(col_speed, type=pa.float32()),
            pa.array(col_lat, type=pa.float64()),
            pa.array(col_lon, type=pa.float64()),
            pa.array(col_hdop, type=pa.float32()),
        ], schema=schema)
        dt = datetime.now(timezone.utc)
        fname = f"features_{DEVICE_ID}_{dt.strftime('%Y%m%dT%H%M%SZ')}.parquet"
        fpath = os.path.join(LOCAL_BATCH_DIR, fname)
        pq.write_table(table, fpath, compression="zstd", coerce_timestamps="ms", use_dictionary=True)
        url = uploader_upload(fpath, content_type="application/octet-stream")
        # Publish a batch notice
        notice = {
            "type": "batch_uploaded",
            "device_id": DEVICE_ID,
            "ts_ms": int(time.time() * 1000),
            "uri": url,
            "rows": len(col_ts),
            "seconds": int(time.time() - batch_start),
        }
        publish_mqtt(client, f"{MQTT_PREFIX}/{DEVICE_ID}/batch", msgpack.packb(notice, use_bin_type=True))
        # clear
        col_ts.clear(); col_device_id.clear(); col_seq_no.clear(); col_accel.clear(); col_gyro.clear()
        col_jerk.clear(); col_psd1.clear(); col_psd2.clear(); col_psd3.clear(); col_speed.clear()
        col_lat.clear(); col_lon.clear(); col_hdop.clear()
        batch_start = time.time()
        return fpath

    while True:
        obj = telemetry_q.get()
        if not obj:
            continue
        # Publish to MQTT (binary MessagePack passthrough)
        topic = f"{MQTT_PREFIX}/{obj['device_id']}/telemetry"
        payload = msgpack.packb(obj, use_bin_type=True)
        publish_mqtt(client, topic, payload)

        # Append to batch
        ts = obj.get("device_ts_ms", int(time.time() * 1000))
        col_ts.append(ts)
        col_device_id.append(obj["device_id"])
        col_seq_no.append(int(obj.get("seq_no", 0)))
        col_accel.append(int(obj.get("accel_rms_mg", 0)))
        col_gyro.append(int(obj.get("gyro_rms_mdps", 0)))
        col_jerk.append(int(obj.get("jerk_rms_mg", 0)))
        col_psd1.append(int(obj.get("psd_0_3", 0)))
        col_psd2.append(int(obj.get("psd_3_7", 0)))
        col_psd3.append(int(obj.get("psd_7_20", 0)))
        col_speed.append(float(obj.get("speed_kmph", float("nan"))))
        col_lat.append(float(obj.get("lat", float("nan"))))
        col_lon.append(float(obj.get("lon", float("nan"))))
        col_hdop.append(float(obj.get("hdop", float("nan"))))

        if time.time() - batch_start >= BATCH_SECONDS:
            flush_batch()


def snippet_worker():
    client = mqtt_client()
    while True:
        obj = snippet_q.get()
        if not obj:
            continue
        # Persist snippet to temp file and upload
        event_id = obj["event_id"]
        device_id = obj["device_id"]
        fs_hz = int(obj.get("fs_hz", 50))
        data = obj.get("samples", b"")
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".bin")
        tmp.write(data)
        tmp.close()
        uri = uploader_upload(tmp.name)
        try:
            os.unlink(tmp.name)
        except Exception:
            pass
        event_msg = {
            "type": "event",
            "device_id": device_id,
            "event_id": event_id,
            "seq_no": 0,
            "severity": 0,
            "snippet_uri": uri,
            "fs_hz": fs_hz,
        }
        publish_mqtt(client, f"{MQTT_PREFIX}/{device_id}/event", msgpack.packb(event_msg, use_bin_type=True))


def main():
    t1 = threading.Thread(target=read_frames, daemon=True)
    t2 = threading.Thread(target=telemetry_worker, daemon=True)
    t3 = threading.Thread(target=snippet_worker, daemon=True)
    t1.start(); t2.start(); t3.start()
    while True:
        time.sleep(1)


if __name__ == "__main__":
    main()