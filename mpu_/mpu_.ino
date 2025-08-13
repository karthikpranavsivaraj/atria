#include <Arduino.h>
#include <SoftwareSerial.h>
#include <TinyGPS++.h>

// Define pins for GPS
#define GPS_RX_PIN D5  // Connect GPS TX -> ESP8266 RX (D6)
#define GPS_TX_PIN D6  // Connect GPS RX -> ESP8266 TX (D7) (not needed if GPS is TX only)

// Create SoftwareSerial for GPS
SoftwareSerial gpsSerial(GPS_RX_PIN, GPS_TX_PIN);

// Create TinyGPS++ object
TinyGPSPlus gps;

void setup() {
  Serial.begin(115200);
  delay(1000);

  Serial.println("===== ESP8266 + GPS Test =====");

  gpsSerial.begin(9600);  // GPS modules usually default to 9600 baud
}

void loop() {
  // Feed GPS data into TinyGPS++
  while (gpsSerial.available() > 0) {
    char c = gpsSerial.read();
    gps.encode(c);
  }

  // If GPS has a valid location, print it
  if (gps.location.isUpdated()) {
    Serial.print("Latitude: "); Serial.println(gps.location.lat(), 6);
    Serial.print("Longitude: "); Serial.println(gps.location.lng(), 6);
    Serial.print("Altitude: "); Serial.println(gps.altitude.meters());
    Serial.print("Satellites: "); Serial.println(gps.satellites.value());
    Serial.print("Speed: "); Serial.println(gps.speed.kmph());
    Serial.println("-----------------------------------");
  }

  delay(1000);
}
