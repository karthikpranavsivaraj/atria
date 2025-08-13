import json
import random
import time
from datetime import datetime, timedelta

# Simulated starting GPS location
BASE_LAT = 11.0168
BASE_LON = 76.9558

def simulate_mpu6050():
    """Simulates accelerometer (m/s²) and gyroscope (deg/s) readings."""
    return {
        "accel": {
            "x": round(random.uniform(-2.0, 2.0), 3),
            "y": round(random.uniform(-2.0, 2.0), 3),
            "z": round(random.uniform(9.5, 10.5), 3)  # gravity axis
        },
        "gyro": {
            "x": round(random.uniform(-180, 180), 3),
            "y": round(random.uniform(-180, 180), 3),
            "z": round(random.uniform(-180, 180), 3)
        }
    }

def simulate_gps(step):
    """Simulates GPS coordinates with small variations per step."""
    return {
        "lat": round(BASE_LAT + random.uniform(-0.0005, 0.0005) + step * 0.0001, 6),
        "lon": round(BASE_LON + random.uniform(-0.0005, 0.0005) + step * 0.0001, 6)
    }

def simulate_data():
    data = []
    start_time = datetime.utcnow()

    for i in range(300):  # 5 minutes * 60 seconds
        timestamp = (start_time + timedelta(seconds=i)).isoformat() + "Z"
        mpu_data = simulate_mpu6050()
        gps_data = simulate_gps(i)

        event = {
            "deviceId": "SIM-TWK-001",
            "timestamp": timestamp,
            "location": gps_data,
            "sensor": mpu_data
        }
        data.append(event)
        time.sleep(0.01)  # fast generation without waiting full second

    return data

if __name__ == "__main__":
    simulated_data = simulate_data()
    with open("simulated_ride_data.json", "w") as f:
        json.dump(simulated_data, f, indent=2)

    print("Simulated data saved to simulated_ride_data.json")
