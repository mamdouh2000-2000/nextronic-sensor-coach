"""Core Background Edge-AI Sensor Diagnostics, 7+1 Simulator, Manual Lab & Hardware Status Engine."""
from __future__ import annotations

import csv
import json
import random
import threading
import time
from datetime import datetime
from pathlib import Path

import joblib
import numpy as np

import config as cfg
from lcd_controller import LCDCodeController
from vision_sensor_ai import check_pi_camera_available

try:
    from smbus2 import SMBus
except Exception:
    SMBus = None


STATE_GUIDANCE = {
    0: {"level": "HEALTHY", "is_alert": False, "tip": "Poll DHT22 at >= 2s intervals with a 10k pull-up resistor on DATA."},
    1: {"level": "HEALTHY", "is_alert": False, "tip": "Always protect Pi 3.3V GPIO by placing a 1k/2k voltage divider on HC-SR04 ECHO."},
    2: {"level": "HEALTHY", "is_alert": False, "tip": "Hold MPU6050 still for 2 seconds at boot to calibrate gyro bias cleanly."},
    3: {"level": "HEALTHY", "is_alert": False, "tip": "Keep finger pressure light & steady on MAX30102 for clean IR pleth waveforms."},
    4: {"level": "HEALTHY", "is_alert": False, "tip": "Power MQ-135 heater from a stable 5V rail and read analog output via ADS1115."},
    5: {"level": "HEALTHY", "is_alert": False, "tip": "Allow 30s PIR warm-up and avoid pointing toward heaters or direct sunlight."},
    6: {"level": "HEALTHY", "is_alert": False, "tip": "Use external 5V + shared GND for servos to prevent Raspberry Pi brownouts."},
    7: {"level": "CRITICAL", "is_alert": True, "tip": "STOP: Check common GND, VCC rail voltage, I2C pull-ups, and loose jumper wires!"},
}


class SensorCoachEngine:
    def __init__(self, enable_hardware: bool = True):
        self.enable_hardware = enable_hardware
        self.lock = threading.RLock()
        self.running = False
        self._thread = None

        self.lcd = LCDCodeController()
        self.model = None
        self.fast_fn = None
        self.fast_forest = None
        self.model_features = [
            "voltage_v", "current_ma", "signal_freq_hz", "noise_rms_mv",
            "duty_cycle_pct", "i2c_pullup_ok", "response_time_ms", "temp_drift_c", "snr_db",
        ]
        self.meta = {}
        self.state_name_to_id = {}

        # Active Educational Config
        self.coach_mode = cfg.DEFAULT_COACH_MODE      # combined | sensors | coding
        self.prog_lang = cfg.DEFAULT_PROG_LANG        # Python | C++ | Arduino | MicroPython
        self.spoken_lang = cfg.DEFAULT_SPOKEN_LANG

        # Hardware Presence Telemetry
        self.i2c_devices: list[str] = []
        self.camera_online, self.camera_backend = check_pi_camera_available()
        self.mic_online = False
        self.mic_name = "Checking..."
        self.speaker_online = False
        self.speaker_name = "Checking..."

        # Live AI Classifier State
        self.current_state_id = 0
        self.sim_state_id = None
        self.sim_until = 0.0
        self.manual_override = None
        self.sim_rng = random.Random()
        self.last_inference_ms = 0.0
        self.latest_snapshot: dict = {}
        self._csv_ready = False
        self.on_event = None

    def load_artifacts(self):
        if cfg.META_PATH.exists():
            self.meta = json.loads(cfg.META_PATH.read_text(encoding="utf-8"))
        else:
            raise FileNotFoundError(f"Missing {cfg.META_PATH}. Run: python3 generate_dataset.py")
        for sid_s, info in self.meta.items():
            sid = int(sid_s)
            self.state_name_to_id[info["state_name"].upper()] = sid
            self.state_name_to_id[info["display_name"].upper()] = sid

        if cfg.MODEL_PATH.exists():
            bundle = joblib.load(cfg.MODEL_PATH)
            self.model = bundle["model"]
            self.fast_forest = bundle.get("fast_forest")
            self.model_features = bundle.get("features", self.model_features)
            if cfg.FAST_FOREST_PATH.is_file():
                try:
                    ns = {}
                    exec(compile(cfg.FAST_FOREST_PATH.read_text(encoding="utf-8"), str(cfg.FAST_FOREST_PATH), "exec"), ns)
                    self.fast_fn = ns["fast_predict_proba"]
                    print(f"[OK] Loaded Compiled Fast-Forest ({cfg.FAST_FOREST_PATH.name}) — sub-0.3ms inference active!", flush=True)
                except Exception as exc:
                    print(f"[WARN] Fast-forest load fallback: {exc}", flush=True)
            print(f"[OK] Loaded AI Model: {cfg.MODEL_PATH.name}", flush=True)
        else:
            raise FileNotFoundError(f"Missing {cfg.MODEL_PATH}. Run: python3 train_model.py")

    def scan_i2c_bus(self) -> list[str]:
        if (not self.enable_hardware) or SMBus is None:
            return []
        found = []
        try:
            with SMBus(cfg.I2C_BUS) as bus:
                for addr in (0x27, 0x3C, 0x3F, 0x48, 0x57, 0x68, 0x69, 0x76):
                    try:
                        bus.read_byte(addr)
                        found.append(hex(addr))
                    except OSError:
                        continue
        except Exception:
            pass
        self.i2c_devices = found
        return found

    def _predict_probs(self, x_vals: tuple[float, ...]) -> tuple[list[float], float]:
        t0 = time.perf_counter()
        if self.fast_fn is not None:
            probs = list(self.fast_fn(x_vals))
        elif self.fast_forest is not None:
            totals = [0.0] * len(self.meta)
            for node in self.fast_forest:
                while len(node) == 4 and isinstance(node[0], int):
                    node = node[2] if x_vals[node[0]] <= node[1] else node[3]
                for ci, p in node:
                    totals[ci] += p
            inv = 1.0 / len(self.fast_forest)
            probs = [v * inv for v in totals]
        else:
            probs = [float(p) for p in self.model.predict_proba(np.array([x_vals], dtype=np.float32))[0]]
        lat_ms = round((time.perf_counter() - t0) * 1000.0, 4)
        self.last_inference_ms = lat_ms
        return probs, lat_ms

    def resolve_state_id(self, q):
        if isinstance(q, int) and str(q) in self.meta:
            return q
        s = str(q).strip().upper().replace("-", "_").replace(" ", "_")
        if s.isdigit() and s in self.meta:
            return int(s)
        aliases = {
            "DHT": 0, "DHT22": 0, "TEMP": 0,
            "ULTRASONIC": 1, "HCSR04": 1, "HC_SR04": 1, "DISTANCE": 1,
            "MPU": 2, "MPU6050": 2, "MPU6500": 2, "IMU": 2,
            "MAX": 3, "MAX30102": 3, "MAX30100": 3, "PPG": 3,
            "MQ": 4, "MQ135": 4, "GAS": 4,
            "PIR": 5, "MOTION": 5,
            "SERVO": 6, "PWM": 6,
            "FAULT": 7, "NOISE": 7, "WIRING": 7, "SHORT": 7,
        }
        if s in aliases:
            return aliases[s]
        for k, v in self.state_name_to_id.items():
            if s in k:
                return v
        return None

    def list_states(self):
        return [
            {
                "state_id": int(k),
                "state_name": v["state_name"],
                "display_name": v["display_name"],
                "protocol": v["protocol"],
                "alert_level": v["alert_level"],
                "level": STATE_GUIDANCE.get(int(k), STATE_GUIDANCE[0])["level"],
                "pros": v["pros"],
                "cons": v["cons"],
                "warnings": v["warnings"],
                "sample_python": v["sample_python"],
                "sample_cpp": v["sample_cpp"],
            }
            for k, v in sorted(self.meta.items(), key=lambda kv: int(kv[0]))
        ]

    def _draw_sensor_profile(self, sid: int):
        info = self.meta[str(sid)]
        def mid(rng_pair, dec=2):
            lo, hi = rng_pair
            sp = hi - lo
            return round(self.sim_rng.uniform(lo + 0.24 * sp, hi - 0.24 * sp), dec)
        v = mid(info["voltage_range"], 3)
        c = mid(info["current_range"], 2)
        fq = mid(info["freq_range"], 2)
        ns = mid(info["noise_range"], 2)
        dt = mid(info["duty_range"], 2)
        i2c = 1.0 if info["i2c_pullup_prob"] >= 0.5 else 0.0
        rsp = mid(info["response_range"], 1)
        drf = mid(info["drift_range"], 2)
        snr = mid(info["snr_range"], 2)
        return v, c, fq, ns, dt, i2c, rsp, drf, snr

    def evaluate_manual_readings(self, params: dict) -> dict:
        x = (
            float(params.get("voltage_v", 3.3)),
            float(params.get("current_ma", 4.2)),
            float(params.get("signal_freq_hz", 50.0)),
            float(params.get("noise_rms_mv", 10.0)),
            float(params.get("duty_cycle_pct", 50.0)),
            float(params.get("i2c_pullup_ok", 1.0)),
            float(params.get("response_time_ms", 20.0)),
            float(params.get("temp_drift_c", 0.8)),
            float(params.get("snr_db", 40.0)),
        )
        probs, lat_ms = self._predict_probs(x)
        sid = int(np.argmax(probs))
        info = self.meta[str(sid)]
        g = STATE_GUIDANCE.get(sid, STATE_GUIDANCE[0])
        prob_map = {self.meta[str(i)]["state_name"]: round(float(probs[i]) * 100.0, 2) for i in range(len(probs))}
        return {
            "ok": True, "dry_run": True,
            "state_id": sid, "state_name": info["state_name"], "display_name": info["display_name"],
            "protocol": info["protocol"], "confidence": round(float(probs[sid]), 4),
            "inference_ms": lat_ms, "level": g["level"], "is_alert": g["is_alert"],
            "tip": g["tip"], "pros": info["pros"], "cons": info["cons"], "warnings": info["warnings"],
            "sample_python": info["sample_python"], "sample_cpp": info["sample_cpp"],
            "class_probabilities": prob_map,
        }

    def inject_manual_readings(self, params: dict, duration_s: int = 60) -> dict:
        with self.lock:
            self.sim_state_id = None
            self.sim_until = 0.0
            self.manual_override = {
                "voltage_v": float(params.get("voltage_v", 3.3)),
                "current_ma": float(params.get("current_ma", 4.2)),
                "signal_freq_hz": float(params.get("signal_freq_hz", 50.0)),
                "noise_rms_mv": float(params.get("noise_rms_mv", 10.0)),
                "duty_cycle_pct": float(params.get("duty_cycle_pct", 50.0)),
                "i2c_pullup_ok": float(params.get("i2c_pullup_ok", 1.0)),
                "response_time_ms": float(params.get("response_time_ms", 20.0)),
                "temp_drift_c": float(params.get("temp_drift_c", 0.8)),
                "snr_db": float(params.get("snr_db", 40.0)),
                "until": time.monotonic() + max(10, min(300, int(duration_s))),
            }
        snap = self.step_once(force_emit=True)
        return {"ok": True, "injected": True, "snapshot": snap}

    def start_simulation(self, state_query, duration_s: int = 60, load_lcd: bool = True) -> dict:
        sid = self.resolve_state_id(state_query)
        if sid is None:
            return {"ok": False, "error": f"Unknown sensor state '{state_query}'"}
        with self.lock:
            self.manual_override = None
            self.sim_state_id = sid
            self.sim_until = time.monotonic() + max(10, min(300, int(duration_s)))
            self.current_state_id = sid
        if load_lcd:
            info = self.meta[str(sid)]
            code = info["sample_cpp"] if self.prog_lang in ("C++", "Arduino") else info["sample_python"]
            self.lcd.load_code_lesson(code, prog_lang=self.prog_lang, title=info["display_name"], auto_play=True)
        snap = self.step_once(force_emit=True)
        return {"ok": True, "simulation_active": True, "state_id": sid, "state_name": snap["state_name"], "display_name": snap["display_name"], "snapshot": snap}

    def stop_simulation(self) -> dict:
        with self.lock:
            self.sim_state_id = None
            self.sim_until = 0.0
            self.manual_override = None
        snap = self.step_once()
        return {"ok": True, "simulation_active": False, "live_state": snap.get("state_name", "DHT22_TEMP_HUMIDITY")}

    def get_snapshot(self) -> dict:
        with self.lock:
            return dict(self.latest_snapshot)

    def step_once(self, force_emit: bool = False) -> dict:
        now = time.monotonic()
        event_to_emit = None
        with self.lock:
            if self.sim_state_id is not None and now >= self.sim_until:
                self.sim_state_id = None; self.sim_until = 0.0
            if self.manual_override is not None and now >= self.manual_override["until"]:
                self.manual_override = None

            manual_active = self.manual_override is not None
            sim_active = self.sim_state_id is not None

            if manual_active:
                mo = self.manual_override
                x_vals = (mo["voltage_v"], mo["current_ma"], mo["signal_freq_hz"], mo["noise_rms_mv"], mo["duty_cycle_pct"], mo["i2c_pullup_ok"], mo["response_time_ms"], mo["temp_drift_c"], mo["snr_db"])
                rem = max(0, int(mo["until"] - now))
            elif sim_active:
                x_vals = self._draw_sensor_profile(self.sim_state_id)
                rem = max(0, int(self.sim_until - now))
            else:
                # Default live idle profile follows detected I2C hardware if present, else clean DHT22 baseline
                idle_sid = 2 if ("0x68" in self.i2c_devices or "0x69" in self.i2c_devices) else (3 if "0x57" in self.i2c_devices else 0)
                x_vals = self._draw_sensor_profile(idle_sid)
                rem = 0

            probs, inf_ms = self._predict_probs(x_vals)
            sid = int(np.argmax(probs))
            self.current_state_id = sid
            conf = round(float(probs[sid]), 4)
            info = self.meta[str(sid)]
            g = STATE_GUIDANCE.get(sid, STATE_GUIDANCE[0])
            prob_map = {self.meta[str(i)]["state_name"]: round(float(probs[i]) * 100.0, 1) for i in range(len(probs))}
            fault_prob = round(float(probs[7]) * 100.0, 1)
            health_pct = round(max(0.0, min(100.0, 100.0 - fault_prob)), 1)

            snap = {
                "timestamp": datetime.now().isoformat(timespec="seconds"),
                "coach_mode": self.coach_mode,
                "prog_lang": self.prog_lang,
                "spoken_lang": self.spoken_lang,
                "simulation_active": sim_active,
                "manual_active": manual_active,
                "remaining_s": rem,
                "state_id": sid,
                "state_name": info["state_name"],
                "display_name": info["display_name"],
                "protocol": info["protocol"],
                "level": g["level"],
                "is_alert": g["is_alert"],
                "confidence": conf,
                "inference_ms": inf_ms,
                "signal_health_pct": health_pct,
                "fault_risk_pct": fault_prob,
                "class_probabilities": prob_map,
                "tip": g["tip"],
                "pros": info["pros"],
                "cons": info["cons"],
                "warnings": info["warnings"],
                "sample_python": info["sample_python"],
                "sample_cpp": info["sample_cpp"],
                "voltage_v": round(x_vals[0], 3),
                "current_ma": round(x_vals[1], 2),
                "signal_freq_hz": round(x_vals[2], 2),
                "noise_rms_mv": round(x_vals[3], 2),
                "duty_cycle_pct": round(x_vals[4], 1),
                "i2c_pullup_ok": int(x_vals[5] >= 0.5),
                "response_time_ms": round(x_vals[6], 1),
                "temp_drift_c": round(x_vals[7], 2),
                "snr_db": round(x_vals[8], 1),
                "lcd": self.lcd.get_state(),
                "hardware": {
                    "i2c_devices": list(self.i2c_devices),
                    "lcd_online": self.lcd.hardware_online,
                    "lcd_addr": self.lcd.get_state()["i2c_addr"],
                    "camera_online": self.camera_online,
                    "camera_backend": self.camera_backend,
                    "mic_online": self.mic_online,
                    "mic_name": self.mic_name,
                    "speaker_online": self.speaker_online,
                    "speaker_name": self.speaker_name,
                },
            }
            self.latest_snapshot = snap
            if force_emit and sid == 7:
                event_to_emit = ("FAULT_ALERT", dict(snap))

        try:
            tmp = cfg.STATE_JSON_PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps(snap, indent=2), encoding="utf-8")
            tmp.replace(cfg.STATE_JSON_PATH)
        except OSError:
            pass

        if event_to_emit and callable(self.on_event):
            try: self.on_event(event_to_emit[0], event_to_emit[1])
            except Exception: pass
        return snap

    def _loop(self):
        tick = 0
        while self.running:
            t0 = time.monotonic()
            if tick % 20 == 0:
                self.scan_i2c_bus()
            snap = self.step_once()
            tick += 1
            if tick % 12 == 0:
                try:
                    fields = ["timestamp", "state_name", "confidence", "inference_ms", "voltage_v", "current_ma", "signal_freq_hz", "noise_rms_mv", "snr_db"]
                    need_hdr = not self._csv_ready and not cfg.RUNTIME_LOG_CSV.exists()
                    with cfg.RUNTIME_LOG_CSV.open("a", newline="", encoding="utf-8") as f:
                        w = csv.DictWriter(f, fieldnames=fields)
                        if need_hdr: w.writeheader()
                        w.writerow({k: snap.get(k, "") for k in fields})
                    self._csv_ready = True
                except OSError:
                    pass
            time.sleep(max(0.05, cfg.LOOP_INTERVAL_S - (time.monotonic() - t0)))

    def start(self):
        self.load_artifacts()
        self.lcd.start()
        self.scan_i2c_bus()
        self.running = True
        self.step_once()
        self._thread = threading.Thread(target=self._loop, name="SensorCoachEngine", daemon=True)
        self._thread.start()

    def stop(self):
        self.running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self.lcd.stop()
