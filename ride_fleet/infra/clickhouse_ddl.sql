CREATE TABLE IF NOT EXISTS telemetry_features_1s (
  ts DateTime64(3),
  device_id String,
  seq_no UInt32,
  accel_rms_mg Int32,
  gyro_rms_mdps Int32,
  jerk_rms_mg Int32,
  psd_0_3 Int32,
  psd_3_7 Int32,
  psd_7_20 Int32,
  speed_kmph Float32,
  lat Float64,
  lon Float64,
  hdop Float32
)
ENGINE = MergeTree
PARTITION BY toDate(ts)
ORDER BY (device_id, ts)
TTL ts + INTERVAL 14 DAY DELETE
SETTINGS index_granularity = 8192;

CREATE TABLE IF NOT EXISTS events (
  ts DateTime64(3) DEFAULT now64(3),
  device_id String,
  event_id String,
  severity Int32,
  snippet_uri String,
  fs_hz UInt16
)
ENGINE = MergeTree
PARTITION BY toDate(ts)
ORDER BY (device_id, ts)
TTL ts + INTERVAL 90 DAY DELETE;