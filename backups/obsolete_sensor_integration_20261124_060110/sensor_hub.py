#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Safe I2C discovery and ADS1115/GSR sampling for SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM.

Only known addresses/devices are probed. Unknown I2C peripherals are not
written to or configured. ADS1115 A0 is read as raw voltage; this module does
not infer skin resistance/conductance or emotion from voltage alone.
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from smbus2 import SMBus
except ImportError:  # pragma: no cover - fallback for older Raspberry Pi OS
    try:
        from smbus import SMBus  # type: ignore
    except ImportError:  # allow memory/CLI tests on a non-Pi computer
        SMBus = None  # type: ignore[assignment]

import learning_store


ADS1115_ADDRESSES = (0x48, 0x49, 0x4A, 0x4B)
MPU_ADDRESSES = (0x68, 0x69)
MAX30102_ADDRESS = 0x57
LCD_ADDRESSES = (0x27, 0x3F)


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="milliseconds")


def _probe_register(bus: SMBus, address: int, register: int) -> int | None:
    try:
        return int(bus.read_byte_data(address, register))
    except OSError:
        return None


def scan_known_i2c_devices(bus_number: int = 1) -> list[dict[str, Any]]:
    """Identify known modules using non-configuring register reads where possible."""
    found: list[dict[str, Any]] = []
    if SMBus is None:
        raise RuntimeError("smbus2 is not installed. Install the project requirements on Raspberry Pi.")
    bus = SMBus(bus_number)
    try:
        for address in ADS1115_ADDRESSES:
            try:
                # ADS1115 has no identifying chip-ID register. A config-register
                # read confirms communication, but board identity must be verified
                # from its markings/module documentation.
                config = bus.read_i2c_block_data(address, 0x01, 2)
                if len(config) == 2:
                    found.append({
                        "address": f"0x{address:02X}",
                        "name": "ADS1115-compatible ADC (address response; model not cryptographically identified)",
                        "interface": "I2C",
                        "details": {"config_register": [int(config[0]), int(config[1])]},
                    })
            except OSError:
                continue

        for address in MPU_ADDRESSES:
            identity = _probe_register(bus, address, 0x75)
            if identity in (0x68, 0x70):
                found.append({
                    "address": f"0x{address:02X}",
                    "name": "MPU6050/MPU6500-compatible motion sensor",
                    "interface": "I2C",
                    "details": {"who_am_i": f"0x{identity:02X}"},
                })

        max_id = _probe_register(bus, MAX30102_ADDRESS, 0xFF)
        if max_id == 0x15:
            found.append({
                "address": f"0x{MAX30102_ADDRESS:02X}",
                "name": "MAX30102 optical sensor",
                "interface": "I2C",
                "details": {"part_id": f"0x{max_id:02X}"},
            })

        for address in LCD_ADDRESSES:
            try:
                bus.read_byte(address)
                found.append({
                    "address": f"0x{address:02X}",
                    "name": "PCF8574-compatible I2C LCD backpack (likely)",
                    "interface": "I2C",
                    "details": {"note": "Address responds; LCD backpack type is inferred, not visually confirmed."},
                })
            except OSError:
                continue
    finally:
        bus.close()
    learning_store.save_devices(found)
    return found


class GSRMonitor:
    """Read ADS1115 channel A0 at 10 Hz and persist raw/relative voltage."""

    def __init__(
        self,
        session_id: str,
        log_dir: Path,
        bus_number: int = 1,
        address: int = 0x48,
        channel: int = 0,
        sample_hz: float = 10.0,
    ) -> None:
        if address not in ADS1115_ADDRESSES:
            raise ValueError("ADS1115 address must be between 0x48 and 0x4B")
        if channel not in (0, 1, 2, 3):
            raise ValueError("ADS1115 channel must be A0, A1, A2, or A3")
        self.session_id = session_id
        self.bus_number = bus_number
        self.address = address
        self.channel = channel
        self.sample_hz = max(1.0, min(50.0, float(sample_hz)))
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None
        self.lock = threading.RLock()
        self.latest: dict[str, Any] = {
            "status": "not started",
            "device": "ADS1115",
            "sensor": "GSR",
            "address": f"0x{address:02X}",
            "channel": f"A{channel}",
        }
        self.samples = 0
        self.error = ""
        self.baseline_values: list[float] = []
        self.baseline_v: float | None = None
        self.log_dir = Path(log_dir)
        self.log_path = self.log_dir / f"coding_sensor_{session_id}.jsonl"
        self._bus: SMBus | None = None
        self._db_counter = 0
        self._last_saved_status = "starting"

    @staticmethod
    def _signed16(high: int, low: int) -> int:
        value = ((high & 0xFF) << 8) | (low & 0xFF)
        return value - 65536 if value >= 32768 else value

    def _read_once(self) -> tuple[int, float]:
        if self._bus is None:
            raise RuntimeError("I2C bus is not open")
        # OS=1, MUX=AINx-to-GND, PGA=+/-4.096V, MODE=single-shot,
        # DR=128SPS, comparator disabled. This is an ADC range setting only;
        # it does not allow an input above the ADS1115 supply rails.
        mux_bits = {0: 0b100, 1: 0b101, 2: 0b110, 3: 0b111}[self.channel]
        config = (1 << 15) | (mux_bits << 12) | (0b001 << 9) | (1 << 8) | (0b100 << 5) | 0b11
        self._bus.write_i2c_block_data(
            self.address, 0x01, [(config >> 8) & 0xFF, config & 0xFF]
        )
        time.sleep(0.012)
        data = self._bus.read_i2c_block_data(self.address, 0x00, 2)
        if len(data) != 2:
            raise OSError("ADS1115 returned an incomplete conversion")
        raw = self._signed16(int(data[0]), int(data[1]))
        voltage = raw * 4.096 / 32768.0
        return raw, voltage

    def start(self) -> None:
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.log_path.touch(exist_ok=True)
        learning_store.start_sensor_session(self.session_id, str(self.log_path), "starting")
        self.thread = threading.Thread(target=self._run, name="nextronic-gsr-monitor", daemon=True)
        self.thread.start()

    def _run(self) -> None:
        try:
            if SMBus is None:
                raise RuntimeError("smbus2 is not installed")
            self._bus = SMBus(self.bus_number)
            # A readable config register establishes I2C communication. ADS1115
            # has no unique identity register; verify board markings separately.
            self._bus.read_i2c_block_data(self.address, 0x01, 2)
            with self.lock:
                self.latest["status"] = "connected; waiting for baseline"
            self._last_saved_status = "recording"
            period = 1.0 / self.sample_hz
            next_tick = time.monotonic()
            while not self.stop_event.is_set():
                started = time.monotonic()
                raw, voltage = self._read_once()
                self.samples += 1
                if len(self.baseline_values) < 20:
                    self.baseline_values.append(voltage)
                    if len(self.baseline_values) == 20:
                        ordered = sorted(self.baseline_values)
                        self.baseline_v = (ordered[9] + ordered[10]) / 2.0
                delta_mv = (
                    (voltage - self.baseline_v) * 1000.0
                    if self.baseline_v is not None else None
                )
                stamp = now_iso()
                record = {
                    "timestamp": stamp,
                    "session_id": self.session_id,
                    "device": "ADS1115",
                    "sensor": "GSR",
                    "address": f"0x{self.address:02X}",
                    "channel": f"A{self.channel}",
                    "raw": raw,
                    "voltage_v": round(voltage, 7),
                    "baseline_voltage_v": round(self.baseline_v, 7) if self.baseline_v is not None else None,
                    "delta_from_baseline_mv": round(delta_mv, 4) if delta_mv is not None else None,
                    "quality": "raw voltage; not converted to resistance/conductance",
                }
                with self.log_path.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(record, ensure_ascii=False) + "\n")

                with self.lock:
                    self.latest = {
                        **record,
                        "status": "recording" if self.baseline_v is not None else "baseline calibration",
                        "sample_count": self.samples,
                    }

                # SQLite gets one sample per second (JSONL keeps all 10 Hz samples).
                self._db_counter += 1
                if self._db_counter >= round(self.sample_hz):
                    learning_store.save_sensor_sample(
                        self.session_id, "ADS1115", f"GSR_A{self.channel}", raw,
                        voltage, delta_mv,
                        quality="raw/unclassified",
                        details={"baseline_voltage_v": self.baseline_v, "sample_hz": self.sample_hz},
                    )
                    self._db_counter = 0

                next_tick += period
                wait = max(0.0, next_tick - time.monotonic())
                if wait:
                    self.stop_event.wait(wait)
                elif time.monotonic() - started > period * 2:
                    next_tick = time.monotonic()
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
            with self.lock:
                self.latest = {
                    **self.latest,
                    "status": "unavailable",
                    "error": self.error,
                }
            print(f"[GSR warning] ADS1115/GSR is unavailable: {self.error}", flush=True)
        finally:
            if self._bus is not None:
                try:
                    self._bus.close()
                except Exception:
                    pass
                self._bus = None

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            result = dict(self.latest)
        if self.error:
            result["error"] = self.error
        result["jsonl_log"] = str(self.log_path)
        return result

    def stop(self) -> dict[str, Any]:
        self.stop_event.set()
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=3.0)
        snapshot = self.snapshot()
        status = str(snapshot.get("status", "stopped"))
        if self.error:
            status = "unavailable"
        learning_store.finish_sensor_session(
            self.session_id,
            status,
            {
                "sample_count": self.samples,
                "baseline_voltage_v": self.baseline_v,
                "last_sample": snapshot,
                "note": "A0 voltage is recorded as a relative electrical signal only; no physiological or emotional interpretation is made.",
            },
        )
        return snapshot
