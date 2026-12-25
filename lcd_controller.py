"""I2C 16x2 / 20x4 LCD Driver + Slow Line-by-Line Code Teacher with Virtual Web Mirror."""
from __future__ import annotations

import threading
import time
from datetime import datetime

import config as cfg

try:
    from smbus2 import SMBus
except Exception:
    SMBus = None


class LCDCodeController:
    """Drives a physical PCF8574 I2C LCD (0x27/0x3F) if wired, AND mirrors live lines to the web dashboard."""

    def __init__(self, cols: int = cfg.LCD_COLS, rows: int = cfg.LCD_ROWS):
        self.cols = cols
        self.rows = rows
        self.lock = threading.RLock()
        self.hardware_online = False
        self.i2c_addr = None
        self._bus = None

        self.line1 = "SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM COACH"
        self.line2 = "Ready to Code!"
        self.backlight = True

        # Line-by-line code player state
        self.code_lines: list[str] = []
        self.code_lang = cfg.DEFAULT_PROG_LANG
        self.code_title = "Welcome"
        self.line_index = 0
        self.auto_play = False
        self.step_seconds = cfg.LCD_DEFAULT_STEP_S
        self.last_step_t = 0.0
        self.updated_at = datetime.now().strftime("%H:%M:%S")

        self._running = False
        self._thread = None
        self.on_change = None

    # ---- Low-level PCF8574 HD44780 I2C LCD Protocol ----
    def _write_byte(self, val: int):
        if self._bus is None or self.i2c_addr is None:
            return
        self._bus.write_byte(self.i2c_addr, val | (0x08 if self.backlight else 0x00))

    def _strobe(self, data: int):
        self._write_byte(data | 0x04)
        time.sleep(0.0005)
        self._write_byte(data & ~0x04)
        time.sleep(0.0001)

    def _send(self, val: int, mode: int = 0):
        hi = mode | (val & 0xF0)
        lo = mode | ((val << 4) & 0xF0)
        self._write_byte(hi); self._strobe(hi)
        self._write_byte(lo); self._strobe(lo)

    def _probe_hardware(self) -> bool:
        if SMBus is None:
            return False
        try:
            if self._bus is None:
                self._bus = SMBus(cfg.I2C_BUS)
            for addr in cfg.LCD_ADDRESSES:
                try:
                    self._bus.read_byte(addr)
                    self.i2c_addr = addr
                    # Standard 4-bit HD44780 init sequence
                    for cmd in (0x33, 0x32, 0x28, 0x0C, 0x06, 0x01):
                        self._send(cmd, 0)
                        time.sleep(0.005)
                    self.hardware_online = True
                    return True
                except OSError:
                    continue
        except Exception:
            self._bus = None
        self.hardware_online = False
        return False

    def _flush_hw(self, l1: str, l2: str):
        if not self.hardware_online:
            return
        try:
            self._send(0x80, 0)
            for ch in l1.ljust(self.cols)[:self.cols]:
                self._send(ord(ch) if 32 <= ord(ch) <= 126 else 32, 1)
            self._send(0xC0, 0)
            for ch in l2.ljust(self.cols)[:self.cols]:
                self._send(ord(ch) if 32 <= ord(ch) <= 126 else 32, 1)
        except OSError:
            self.hardware_online = False

    def set_text(self, line1: str, line2: str = "") -> dict:
        with self.lock:
            self.line1 = (line1 or "")[:self.cols]
            self.line2 = (line2 or "")[:self.cols]
            self.updated_at = datetime.now().strftime("%H:%M:%S")
            self._flush_hw(self.line1, self.line2)
            state = self.get_state()
        if callable(self.on_change):
            try: self.on_change(state)
            except Exception: pass
        return state

    def load_code_lesson(self, code_text: str, prog_lang: str = "Python", title: str = "Code Lesson", auto_play: bool = True, step_seconds: float | None = None) -> dict:
        raw_lines = [ln.rstrip() for ln in (code_text or "").splitlines() if ln.strip()]
        if not raw_lines:
            raw_lines = ["# Ready to code!"]
        with self.lock:
            self.code_lines = raw_lines
            self.code_lang = prog_lang
            self.code_title = title[:36]
            self.line_index = 0
            self.auto_play = bool(auto_play)
            if step_seconds is not None:
                self.step_seconds = max(1.2, min(12.0, float(step_seconds)))
            self.last_step_t = time.monotonic()
            self._render_current_code_line_locked()
            state = self.get_state()
        if callable(self.on_change):
            try: self.on_change(state)
            except Exception: pass
        return state

    def _render_current_code_line_locked(self):
        if not self.code_lines:
            return
        idx = max(0, min(self.line_index, len(self.code_lines) - 1))
        self.line_index = idx
        code_ln = self.code_lines[idx].strip()
        short_lang = self.code_lang[:3].upper()
        header = f"{short_lang} L{idx+1}/{len(self.code_lines)}"
        # If code line is longer than 16 chars, show smart clean slice on line 2 (full line shown on web!)
        self.line1 = header[:self.cols]
        self.line2 = code_ln[:self.cols]
        self.updated_at = datetime.now().strftime("%H:%M:%S")
        self._flush_hw(self.line1, self.line2)

    def next_line(self) -> dict:
        with self.lock:
            if self.code_lines:
                self.line_index = (self.line_index + 1) % len(self.code_lines)
                self.last_step_t = time.monotonic()
                self._render_current_code_line_locked()
            state = self.get_state()
        if callable(self.on_change):
            try: self.on_change(state)
            except Exception: pass
        return state

    def prev_line(self) -> dict:
        with self.lock:
            if self.code_lines:
                self.line_index = max(0, self.line_index - 1)
                self.last_step_t = time.monotonic()
                self._render_current_code_line_locked()
            state = self.get_state()
        if callable(self.on_change):
            try: self.on_change(state)
            except Exception: pass
        return state

    def repeat_line(self) -> dict:
        with self.lock:
            self.last_step_t = time.monotonic()
            self._render_current_code_line_locked()
            state = self.get_state()
        if callable(self.on_change):
            try: self.on_change(state)
            except Exception: pass
        return state

    def set_playback(self, auto_play: bool | None = None, step_seconds: float | None = None) -> dict:
        with self.lock:
            if auto_play is not None:
                self.auto_play = bool(auto_play)
            if step_seconds is not None:
                self.step_seconds = max(1.2, min(12.0, float(step_seconds)))
            self.last_step_t = time.monotonic()
            state = self.get_state()
        if callable(self.on_change):
            try: self.on_change(state)
            except Exception: pass
        return state

    def get_state(self) -> dict:
        with self.lock:
            cur_full = self.code_lines[self.line_index] if self.code_lines else self.line2
            return {
                "hardware_online": self.hardware_online,
                "i2c_addr": hex(self.i2c_addr) if self.i2c_addr is not None else "Virtual",
                "cols": self.cols,
                "rows": self.rows,
                "line1": self.line1,
                "line2": self.line2,
                "current_full_line": cur_full,
                "code_lines": list(self.code_lines),
                "line_index": self.line_index,
                "total_lines": len(self.code_lines),
                "code_lang": self.code_lang,
                "code_title": self.code_title,
                "auto_play": self.auto_play,
                "step_seconds": self.step_seconds,
                "updated_at": self.updated_at,
            }

    def _loop(self):
        last_probe = 0.0
        while self._running:
            now = time.monotonic()
            if (not self.hardware_online) and (now - last_probe >= 5.0):
                last_probe = now
                if self._probe_hardware():
                    with self.lock:
                        self._flush_hw(self.line1, self.line2)
            step_now = False
            with self.lock:
                if self.auto_play and self.code_lines and (now - self.last_step_t >= self.step_seconds):
                    if self.line_index + 1 < len(self.code_lines):
                        self.line_index += 1
                    else:
                        self.line_index = 0
                    self.last_step_t = now
                    self._render_current_code_line_locked()
                    step_now = True
            if step_now and callable(self.on_change):
                try: self.on_change(self.get_state())
                except Exception: pass
            time.sleep(0.25)

    def start(self):
        self._running = True
        self._probe_hardware()
        self._flush_hw(self.line1, self.line2)
        self._thread = threading.Thread(target=self._loop, name="NextronicLCD", daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        if self._bus is not None:
            try: self._bus.close()
            except Exception: pass
