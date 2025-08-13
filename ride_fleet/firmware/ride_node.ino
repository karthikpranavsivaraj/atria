#include <Arduino.h>
#include <Wire.h>
#include <Adafruit_MPU6050.h>
#include <Adafruit_Sensor.h>
#include <TinyGPSPlus.h>
#include <ArduinoJson.h>      // For MessagePack serialization
#include <HardwareSerial.h>

constexpr int I2C_SDA_PIN = 21;
constexpr int I2C_SCL_PIN = 22;
constexpr int GPS_RX_PIN  = 16;
constexpr int GPS_TX_PIN  = 17;

constexpr uint32_t IMU_FS_HZ = 50;            // 50 Hz
constexpr uint32_t IMU_INTERVAL_MS = 1000 / IMU_FS_HZ;
constexpr uint32_t WINDOW_MS = 1000;          // 1s windows
constexpr size_t   WINDOW_SAMPLES = IMU_FS_HZ * (WINDOW_MS / 1000.0);

constexpr size_t RAW_RING_SECONDS = 10;
constexpr size_t RAW_RING_SAMPLES = IMU_FS_HZ * RAW_RING_SECONDS;

// Event detection thresholds (tune in field)
constexpr float JERK_RMS_MG_THRESH = 400.0f;  // milli-g
constexpr float CREST_FACTOR_THRESH = 3.5f;

Adafruit_MPU6050 mpu;
TinyGPSPlus gps;
HardwareSerial GPSSerial(2); // UART2 on ESP32

// Ring buffer for raw accel (quantized)
struct SampleQ {
  int16_t ax_mg, ay_mg, az_mg; // milli-g
};
SampleQ rawRing[RAW_RING_SAMPLES];
size_t rawHead = 0;

struct WindowStats {
  // Running accumulators
  float sum_ax=0, sum_ay=0, sum_az=0;
  float sumsq_ax=0, sumsq_ay=0, sumsq_az=0;
  float max_a=0;
  float last_ax=0, last_ay=0, last_az=0;
  float sumsq_jerk=0;
  size_t n=0;
};
WindowStats ws;

uint32_t lastImuMs = 0;
uint32_t windowStartMs = 0;
uint32_t seq_no = 0;

// Device identity
const char* DEVICE_ID = "veh-001";

// Utility: push to raw ring
void pushRaw(float ax_g, float ay_g, float az_g) {
  SampleQ s;
  s.ax_mg = (int16_t)roundf(ax_g * 1000.0f);
  s.ay_mg = (int16_t)roundf(ay_g * 1000.0f);
  s.az_mg = (int16_t)roundf(az_g * 1000.0f);
  rawRing[rawHead] = s;
  rawHead = (rawHead + 1) % RAW_RING_SAMPLES;
}

// Basic PSD band proxy using simple IIR filters (very light placeholder)
struct BandRMS {
  float y1=0, y2=0, y3=0; // simple single-pole approximations per band (placeholder)
  float sumsq1=0, sumsq2=0, sumsq3=0;
};
BandRMS br;

// very light single-pole lowpass/highpass placeholders; tune or replace with better filters
float lp1(float x, float alpha, float& y) { y += alpha*(x - y); return y; }
float hp1(float x, float alpha, float& y) { float prev=y; y += alpha*(x - y); return x - y; }

void setupMPU() {
  Wire.begin(I2C_SDA_PIN, I2C_SCL_PIN, 400000);
  if (!mpu.begin(0x68, &Wire)) {
    Serial.println("MPU6050 not found");
    while (true) delay(100);
  }
  mpu.setAccelerometerRange(MPU6050_RANGE_8_G);
  mpu.setGyroRange(MPU6050_RANGE_500_DEG);
  mpu.setFilterBandwidth(MPU6050_BAND_21_HZ);
  Serial.println("MPU6050 ready");
}

void setupGPS() {
  GPSSerial.begin(9600, SERIAL_8N1, GPS_RX_PIN, GPS_TX_PIN);
  Serial.println("GPS ready");
}

void setup() {
  Serial.begin(115200);
  delay(200);
  Serial.println("Ride Node start");
  setupMPU();
  setupGPS();
  lastImuMs = millis();
  windowStartMs = lastImuMs;
}

// Serialize MessagePack via ArduinoJson
// Frame: "RIDE" + uint16_le length + payload
void sendMsgPack(DynamicJsonDocument& doc) {
  // Serialize MessagePack to buffer
  uint8_t buf[256];
  size_t n = serializeMsgPack(doc, buf, sizeof(buf));
  if (n == 0) return;

  // Write frame
  const char magic[4] = {'R','I','D','E'};
  Serial.write((const uint8_t*)magic, 4);
  uint16_t len = (uint16_t)n;
  Serial.write((uint8_t)(len & 0xFF));
  Serial.write((uint8_t)((len >> 8) & 0xFF));
  Serial.write(buf, n);
}

// Send telemetry features MP message
void sendTelemetryFeatures(uint64_t ts_ms,
                           int32_t accel_rms_mg,
                           int32_t gyro_rms_mdps,
                           int32_t jerk_rms_mg,
                           int32_t psd_0_3, int32_t psd_3_7, int32_t psd_7_20,
                           float speed_kmph, double lat, double lon, float hdop) {
  DynamicJsonDocument doc(256);
  doc["type"] = "telemetry_features";
  doc["device_id"] = DEVICE_ID;
  doc["device_ts_ms"] = ts_ms;
  doc["seq_no"] = seq_no++;
  doc["accel_rms_mg"] = accel_rms_mg;
  doc["gyro_rms_mdps"] = gyro_rms_mdps;
  doc["jerk_rms_mg"] = jerk_rms_mg;
  doc["psd_0_3"] = psd_0_3;
  doc["psd_3_7"] = psd_3_7;
  doc["psd_7_20"] = psd_7_20;
  doc["speed_kmph"] = speed_kmph;
  doc["lat"] = lat;
  doc["lon"] = lon;
  doc["hdop"] = hdop;
  sendMsgPack(doc);
}

// Send event snippet chunk (quantized raw accel)
// For simplicity we send a single chunk per event with last 5s of data.
// You can extend to multi-chunk if needed.
void sendEventSnippet(uint64_t ts_ms, const char* event_id) {
  const uint16_t seconds = 5;
  const size_t samples = seconds * IMU_FS_HZ;
  // gather last N samples from ring (oldest first)
  uint8_t payload[2 + samples * 3 * sizeof(int16_t)]; // codec header + packed samples
  // very simple codec header: 0x00 0x01 => iq15-delta v1 (placeholder)
  payload[0] = 0x00; payload[1] = 0x01;
  size_t p = 2;

  // Copy quantized samples (ax, ay, az) little endian
  size_t idx = (rawHead + RAW_RING_SAMPLES - samples) % RAW_RING_SAMPLES;
  for (size_t i=0;i<samples;i++) {
    const SampleQ& s = rawRing[(idx + i) % RAW_RING_SAMPLES];
    auto put16 = [&](int16_t v){ payload[p++] = (uint8_t)(v & 0xFF); payload[p++] = (uint8_t)((v>>8)&0xFF); };
    put16(s.ax_mg); put16(s.ay_mg); put16(s.az_mg);
  }

  DynamicJsonDocument doc(64);
  doc["type"] = "event_snippet_chunk";
  doc["device_id"] = DEVICE_ID;
  doc["event_id"] = event_id;
  doc["chunk_index"] = 0;
  doc["chunk_last"] = true;
  doc["codec"] = "iq15-pack";
  doc["fs_hz"] = IMU_FS_HZ;
  // add binary as MessagePack bin
  doc["samples"] = serialized((const char*)payload, p);
  sendMsgPack(doc);
}

void loop() {
  // GPS parsing
  while (GPSSerial.available()) {
    gps.encode(GPSSerial.read());
  }

  uint32_t now = millis();
  if (now - lastImuMs >= IMU_INTERVAL_MS) {
    lastImuMs += IMU_INTERVAL_MS;

    sensors_event_t accel, gyro, temp;
    mpu.getEvent(&accel, &gyro, &temp);

    // push to ring (quantized)
    pushRaw(accel.acceleration.x / 9.80665f,
            accel.acceleration.y / 9.80665f,
            accel.acceleration.z / 9.80665f);

    // per-sample updates
    float ax = accel.acceleration.x; // m/s^2
    float ay = accel.acceleration.y;
    float az = accel.acceleration.z;
    float aabs = sqrtf(ax*ax + ay*ay + az*az);
    ws.sum_ax += ax; ws.sum_ay += ay; ws.sum_az += az;
    ws.sumsq_ax += ax*ax; ws.sumsq_ay += ay*ay; ws.sumsq_az += az*az;
    if (aabs > ws.max_a) ws.max_a = aabs;

    // jerk (difference of g, approximate)
    float ax_g = ax / 9.80665f, ay_g = ay / 9.80665f, az_g = az / 9.80665f;
    float lax_g = ws.last_ax, lay_g = ws.last_ay, laz_g = ws.last_az;
    ws.last_ax = ax_g; ws.last_ay = ay_g; ws.last_az = az_g;
    float j = sqrtf((ax_g - lax_g)*(ax_g - lax_g) +
                    (ay_g - lay_g)*(ay_g - lay_g) +
                    (az_g - laz_g)*(az_g - laz_g));
    ws.sumsq_jerk += j*j;

    // tiny band proxies (placeholder filtering)
    float a_vert = az_g; // example choose one axis or magnitude
    float b1 = lp1(a_vert, 0.05f, br.y1); br.sumsq1 += b1*b1;     // ~0.5–3 Hz proxy
    float b2 = lp1(a_vert, 0.15f, br.y2); br.sumsq2 += (a_vert - b2)*(a_vert - b2); // 3–7 Hz proxy
    float b3 = hp1(a_vert, 0.3f, br.y3); br.sumsq3 += b3*b3;      // 7–20 Hz proxy

    ws.n++;

    // End of 1-second window
    if (now - windowStartMs >= WINDOW_MS) {
      uint64_t ts_ms = millis();

      // features
      float n = (float)ws.n;
      float mean_ax = ws.sum_ax / n, mean_ay = ws.sum_ay / n, mean_az = ws.sum_az / n;
      float var_ax = max(0.0f, ws.sumsq_ax / n - mean_ax*mean_ax);
      float var_ay = max(0.0f, ws.sumsq_ay / n - mean_ay*mean_ay);
      float var_az = max(0.0f, ws.sumsq_az / n - mean_az*mean_az);
      float rms_a = sqrtf(var_ax + var_ay + var_az);              // m/s^2
      int32_t accel_rms_mg = (int32_t)roundf((rms_a / 9.80665f) * 1000.0f);

      float rms_jerk = sqrtf(ws.sumsq_jerk / n);                   // in g/sample
      int32_t jerk_rms_mg = (int32_t)roundf(rms_jerk * 1000.0f);

      int32_t psd_0_3   = (int32_t)roundf( (sqrtf(br.sumsq1 / n)) * 1000.0f );
      int32_t psd_3_7   = (int32_t)roundf( (sqrtf(br.sumsq2 / n)) * 1000.0f );
      int32_t psd_7_20  = (int32_t)roundf( (sqrtf(br.sumsq3 / n)) * 1000.0f );

      // gyro RMS (placeholder: not computed above to save cycles)
      int32_t gyro_rms_mdps = 0;

      float speed_kmph = gps.speed.kmph();
      double lat = gps.location.isValid() ? gps.location.lat() : NAN;
      double lon = gps.location.isValid() ? gps.location.lng() : NAN;
      float hdop = gps.hdop.isValid() ? gps.hdop.hdop() : NAN;

      sendTelemetryFeatures(ts_ms, accel_rms_mg, gyro_rms_mdps, jerk_rms_mg,
                            psd_0_3, psd_3_7, psd_7_20,
                            speed_kmph, lat, lon, hdop);

      // Simple event detection
      float crest_factor = (ws.max_a / max(1e-3f, rms_a));
      if (jerk_rms_mg >= JERK_RMS_MG_THRESH || crest_factor >= CREST_FACTOR_THRESH) {
        char eid[32];
        snprintf(eid, sizeof(eid), "e-%lu", (unsigned long)ts_ms);
        sendEventSnippet(ts_ms, eid);
      }

      // reset window
      ws = WindowStats();
      br = BandRMS();
      windowStartMs = now;
    }
  }
}