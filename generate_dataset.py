"""Generate the 8-Class SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM Sensor Signal & Wiring Fault Diagnostic Dataset.

Models 8 real-world sensor electrical/telemetry classes:
  0: DHT22_TEMP_HUMIDITY   (1-Wire Digital Environmental Sensor)
  1: HC_SR04_ULTRASONIC    (40 kHz Echo Pulse Distance Sensor)
  2: MPU6050_IMU_I2C       (I2C 6-Axis Accelerometer / Gyroscope)
  3: MAX30102_OPTICAL_PPG  (I2C Optical LED Pulse / SpO2 Sensor)
  4: MQ135_GAS_ANALOG      (Analog Heater Air-Quality Gas Sensor)
  5: PIR_MOTION_DIGITAL    (Low-Power Digital Infrared Motion Sensor)
  6: SERVO_PWM_ACTUATOR    (50 Hz PWM Control Signal Actuator)
  7: FAULT_WIRING_NOISE    (Short / Floating Pin / Voltage Drop / Excessive Noise)

Binary grouping:
  0 = HEALTHY_SENSOR_SIGNAL (states 0..6)
  1 = WIRING_FAULT_OR_NOISE (state 7)
"""
import argparse
import csv
import json
import random
from datetime import datetime, timedelta

import config as cfg

HEADERS = [
    "timestamp", "data_source", "state_id", "state_name", "binary_label", "alert_level",
    "voltage_v", "current_ma", "signal_freq_hz", "noise_rms_mv",
    "duty_cycle_pct", "i2c_pullup_ok", "response_time_ms", "temp_drift_c", "snr_db",
]

# Tuple: (id, state_name, binary_lbl, alert_lvl, display_name, protocol,
#         v_rng, ma_rng, freq_rng, noise_rng, duty_rng, i2c_p, resp_rng, drift_rng, snr_rng,
#         pros, cons, warnings, sample_py, sample_cpp)
STATES = [
    (
        0, "DHT22_TEMP_HUMIDITY", 0, 0, "DHT22 Temp & Humidity", "1-Wire Digital",
        (3.15, 3.45), (1.0, 2.8), (0.4, 2.2), (3.0, 14.0), (40.0, 62.0), 0.15, (1800.0, 2200.0), (0.1, 0.8), (34.0, 48.0),
        "High accuracy (±0.5°C, ±2% RH); calibrated digital output; needs only 1 GPIO pin.",
        "Slow sampling rate (once every 2 seconds); sensitive to very long cables.",
        "Always add a 4.7k-10k pull-up resistor on DATA. Polling faster than 2s triggers checksum failures.",
        "import adafruit_dht, board, time\ndht = adafruit_dht.DHT22(board.D4)\nprint('Temp:', dht.temperature)\nprint('Humidity:', dht.humidity)",
        "#include <DHT.h>\nDHT dht(4, DHT22);\nvoid setup(){ Serial.begin(9600); dht.begin(); }\nvoid loop(){ Serial.println(dht.readTemperature()); delay(2000); }",
    ),
    (
        1, "HC_SR04_ULTRASONIC", 0, 0, "HC-SR04 Ultrasonic", "Digital Trig/Echo",
        (4.75, 5.15), (12.0, 18.0), (15.0, 45.0), (8.0, 26.0), (4.0, 22.0), 0.05, (20.0, 65.0), (0.2, 1.4), (28.0, 42.0),
        "Contactless ranging (2cm-400cm); unaffected by ambient light or object color.",
        "Soft surfaces absorb sound; narrow cone misses angled objects.",
        "CRITICAL: ECHO outputs 5V! Use a 1kΩ + 2kΩ resistor voltage divider before connecting to Raspberry Pi 3.3V GPIO.",
        "from gpiozero import DistanceSensor\nsensor = DistanceSensor(echo=24, trigger=23)\nprint(f'Dist: {sensor.distance*100:.1f} cm')",
        "digitalWrite(TRIG, HIGH); delayMicroseconds(10);\ndigitalWrite(TRIG, LOW);\nlong dur = pulseIn(ECHO, HIGH);\nfloat cm = dur * 0.034 / 2;",
    ),
    (
        2, "MPU6050_IMU_I2C", 0, 0, "MPU6050 / 6500 IMU", "I2C (0x68/0x69)",
        (3.20, 3.40), (3.2, 5.8), (45.0, 110.0), (4.0, 16.0), (46.0, 54.0), 0.96, (8.0, 25.0), (0.3, 1.5), (36.0, 52.0),
        "6-axis accel + gyro on 2 wires (SDA/SCL); supports dual sensors via AD0 pin.",
        "Gyroscope drifts over time; needs 2-second still calibration at startup.",
        "Never leave AD0 pin floating — tie to GND (0x68) or 3.3V (0x69). Check i2cdetect -y 1 first.",
        "from smbus2 import SMBus\nbus = SMBus(1)\nbus.write_byte_data(0x68, 0x6B, 0x01)\nprint('WHO_AM_I:', hex(bus.read_byte_data(0x68, 0x75)))",
        "#include <Wire.h>\nWire.begin();\nWire.beginTransmission(0x68);\nWire.write(0x6B); Wire.write(0);\nWire.endTransmission();",
    ),
    (
        3, "MAX30102_OPTICAL_PPG", 0, 0, "MAX30100/102 Optical PPG", "I2C (0x57)",
        (3.15, 3.40), (18.0, 38.0), (48.0, 105.0), (10.0, 28.0), (45.0, 56.0), 0.95, (10.0, 28.0), (0.5, 2.2), (24.0, 39.0),
        "Compact dual-LED (IR + Red) optical pulse & SpO2 prototype sensor over I2C.",
        "Very sensitive to finger pressure, motion artifacts, and bright ambient light.",
        "Some cheap MAX30100 boards have wrong 1.8V pull-ups — verify 0x57 on i2cdetect and keep finger steady (non-diagnostic).",
        "from smbus2 import SMBus\nbus = SMBus(1)\npid = bus.read_byte_data(0x57, 0xFF)\nprint('MAX Part ID:', hex(pid))",
        "#include <Wire.h>\nWire.beginTransmission(0x57);\nWire.write(0xFF); Wire.endTransmission(false);\nWire.requestFrom(0x57, 1);\nint pid = Wire.read();",
    ),
    (
        4, "MQ135_GAS_ANALOG", 0, 0, "MQ-135 / MQ-5 Gas Sensor", "Analog (via ADC)",
        (4.70, 5.15), (120.0, 175.0), (0.2, 3.5), (14.0, 38.0), (50.0, 95.0), 0.08, (250.0, 900.0), (8.0, 22.0), (22.0, 36.0),
        "Detects NH3, CO2, smoke, and VOC gases at very low cost with wide sensitivity.",
        "High heater current (~150mA); needs warm-up time; requires external ADC (ADS1115) on Raspberry Pi.",
        "Power MQ heater from a dedicated 5V rail (not Pi 3.3V!). Output is analog — never plug directly into digital Pi GPIO without ADS1115.",
        "import board, busio, adafruit_ads1x15.ads1115 as ADS\nfrom adafruit_ads1x15.analog_in import AnalogIn\nads = ADS.ADS1115(busio.I2C(board.SCL, board.SDA))\nprint('Gas V:', AnalogIn(ads, ADS.P0).voltage)",
        "int raw = analogRead(A0);\nfloat volts = raw * (5.0 / 1023.0);\nSerial.print(\"MQ135 V: \");\nSerial.println(volts);",
    ),
    (
        5, "PIR_MOTION_DIGITAL", 0, 0, "HC-SR501 PIR Motion", "Digital High/Low",
        (4.65, 5.10), (0.05, 0.85), (0.1, 1.5), (2.0, 11.0), (2.0, 32.0), 0.05, (60.0, 240.0), (0.2, 1.1), (36.0, 54.0),
        "Ultra-low quiescent current (<1mA); simple 3.3V-safe HIGH/LOW output; great for automation.",
        "Needs 30-60s warm-up to stabilize; cannot detect stationary people or exact distance.",
        "Avoid pointing directly at heaters, AC vents, or sunny windows to prevent false triggers.",
        "from gpiozero import MotionSensor\npir = MotionSensor(17)\npir.wait_for_motion()\nprint('Motion Detected!')",
        "int val = digitalRead(2);\nif (val == HIGH) {\n  Serial.println(\"Motion Detected!\");\n}",
    ),
    (
        6, "SERVO_PWM_ACTUATOR", 0, 0, "SG90 / MG995 PWM Servo", "50 Hz PWM",
        (4.75, 5.20), (85.0, 240.0), (48.0, 52.0), (18.0, 48.0), (2.5, 12.5), 0.05, (15.0, 45.0), (1.0, 4.5), (24.0, 38.0),
        "Precise angular positioning (0°-180°) with standard 50 Hz PWM (1ms-2ms pulse width).",
        "Draws heavy stall current spikes; software PWM on Pi can cause slight jitter.",
        "Power servo from an external 5V supply sharing common GND with Pi to prevent brownout reboots!",
        "from gpiozero import AngularServo\nservo = AngularServo(18, min_angle=0, max_angle=180)\nservo.angle = 90\nprint('Servo set to 90 deg')",
        "#include <Servo.h>\nServo s;\nvoid setup(){ s.attach(9); }\nvoid loop(){ s.write(90); delay(1000); }",
    ),
    (
        7, "FAULT_WIRING_NOISE", 1, 2, "Wiring Fault / High Noise", "Diagnostic Alert",
        (0.40, 2.75), (0.0, 320.0), (0.0, 180.0), (65.0, 240.0), (0.0, 99.0), 0.12, (2400.0, 5000.0), (12.0, 45.0), (2.0, 15.0),
        "Early detection protects Raspberry Pi GPIO pins and prevents corrupt sensor datasets.",
        "Indicates floating pin, missing common GND, I2C pull-up failure, or 5V brownout.",
        "STOP & CHECK WIRING: Verify common GND, check VCC with multimeter, inspect loose jumper wires, and verify I2C pull-ups.",
        "# Diagnostic check: run in terminal\nimport subprocess\nprint(subprocess.check_output(['i2cdetect', '-y', '1']).decode())",
        "// Check common GND & voltage rail\nint v = analogRead(A0);\nif (v < 50 || v > 1000) Serial.println(\"FAULT: Check wiring!\");",
    ),
]


def clamp(v, lo, hi):
    return lo if v < lo else (hi if v > hi else v)


def draw(rng, lo, hi, abs_lo, abs_hi):
    if rng.random() < 0.87:
        val = rng.uniform(lo, hi)
    else:
        val = rng.gauss(0.5 * (lo + hi), max(0.01, 0.34 * (hi - lo)))
    return clamp(val, abs_lo, abs_hi)


def main():
    ap = argparse.ArgumentParser(description="SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM 8-Class Sensor Signal & Fault Dataset Generator")
    ap.add_argument("--per-class", type=int, default=15000, help="Rows per class (15000 x 8 = 120,000 rows — fast on Pi Zero 2 W)")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    cfg.DATA_DIR.mkdir(parents=True, exist_ok=True)
    rng = random.Random(args.seed)

    meta = {}
    for s in STATES:
        meta[str(s[0])] = {
            "state_id": s[0],
            "state_name": s[1],
            "binary_label": s[2],
            "alert_level": s[3],
            "display_name": s[4],
            "protocol": s[5],
            "voltage_range": list(s[6]),
            "current_range": list(s[7]),
            "freq_range": list(s[8]),
            "noise_range": list(s[9]),
            "duty_range": list(s[10]),
            "i2c_pullup_prob": s[11],
            "response_range": list(s[12]),
            "drift_range": list(s[13]),
            "snr_range": list(s[14]),
            "pros": s[15],
            "cons": s[16],
            "warnings": s[17],
            "sample_python": s[18],
            "sample_cpp": s[19],
        }
    cfg.META_PATH.write_text(json.dumps(meta, indent=2), encoding="utf-8")

    t0 = datetime(2026, 12, 23, 0, 0, 0)
    tick = 0
    counts = {}

    with cfg.DATASET_CSV_PATH.open("w", encoding="utf-8", newline="", buffering=1024 * 1024) as f:
        w = csv.writer(f)
        w.writerow(HEADERS)
        for s in STATES:
            (sid, sname, blbl, alvl, _, _,
             vr, cr, fr, nr, dr, i2cp, rr, dfr, snrr,
             _, _, _, _, _) = s
            for _ in range(args.per_class):
                v = round(draw(rng, vr[0], vr[1], 0.1, 5.5), 3)
                c = round(draw(rng, cr[0], cr[1], 0.01, 400.0), 2)
                fq = round(draw(rng, fr[0], fr[1], 0.05, 250.0), 2)
                ns = round(draw(rng, nr[0], nr[1], 0.5, 300.0), 2)
                dt = round(draw(rng, dr[0], dr[1], 0.0, 100.0), 2)
                i2c = 1 if rng.random() < i2cp else 0
                rsp = round(draw(rng, rr[0], rr[1], 1.0, 5500.0), 1)
                drf = round(draw(rng, dfr[0], dfr[1], 0.0, 60.0), 2)
                snr = round(draw(rng, snrr[0], snrr[1], 0.5, 65.0), 2)
                ts = (t0 + timedelta(milliseconds=tick * 250)).isoformat(timespec="milliseconds")
                tick += 1
                w.writerow([ts, "synthetic", sid, sname, blbl, alvl, v, c, fq, ns, dt, i2c, rsp, drf, snr])
            counts[sname] = args.per_class

    mb = cfg.DATASET_CSV_PATH.stat().st_size / (1024 * 1024)
    print(f"[OK] Saved dataset : {cfg.DATASET_CSV_PATH} ({mb:.1f} MB)")
    print(f"[OK] Saved metadata: {cfg.META_PATH}")
    print(f"Total rows: {sum(counts.values()):,} | Classes: {len(counts)}")


if __name__ == "__main__":
    main()
