#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM Sensor Coding Coach

Gemini Live is the only conversational teacher and code author.
CodeCraft Vision is used only to inspect camera photographs.
The app saves code requested from Gemini Live and pages it on the I2C LCD.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import mimetypes
import os
import queue
import re
import shlex
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

# This is a standalone Raspberry Pi project. It does not import or access
# any other SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM project or external hardware-monitoring code.
APP_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = APP_DIR

import learning_store

ACTIVE_SESSION_ID: str | None = None


# ============================================================
# 1. SETTINGS
# ============================================================
BASE_DIR = APP_DIR
CAPTURE_DIR = APP_DIR / "captures"
PROJECTS_DIR = APP_DIR / "generated_projects"

LIVE_MODEL = os.getenv("GEMINI_LIVE_MODEL", "gemini-3.8-live")
GOOGLE_API_VERSION = os.getenv("GOOGLE_GENAI_API_VERSION", "v1beta")

# Match the proven SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM English Coach audio pipeline.
OUTPUT_RATE = 24000
INPUT_RATE_TO_GEMINI = 16000
MIC_BLOCK_MS = 40

CODECRAFT_BASE_URL = os.getenv(
    "CODECRAFT_BASE_URL", "https://www.codecraftapi.com/v1"
).rstrip("/")
CODECRAFT_MODEL = os.getenv("CODECRAFT_VISION_MODEL", "gpt-5.6-luna")
CODECRAFT_USER_AGENT = "NextronicSensorCodingCoach/1.0"

LCD_BUS = int(os.getenv("LCD_I2C_BUS", "1"))
LCD_ADDRESS = int(os.getenv("LCD_I2C_ADDRESS", "0x27"), 0)
LCD_COLS = int(os.getenv("LCD_COLS", "16"))
LCD_ROWS = int(os.getenv("LCD_ROWS", "2"))
LCD_STEP_SECONDS = max(1.0, float(os.getenv("LCD_AUTO_STEP_SECONDS", "6")))
PHOTO_DELAY_SECONDS = max(0, int(os.getenv("PHOTO_DELAY_SECONDS", "10")))
MAX_IMAGE_BYTES = 5 * 1024 * 1024

LCD_LOCK = threading.RLock()
LCD_THREAD_LOCK = threading.Lock()
LCD_DISPLAY_STOP = threading.Event()
LCD_DISPLAY_THREAD: threading.Thread | None = None
LCD_CONTROL_QUEUE: queue.Queue[str] = queue.Queue()
LAST_SAVED_CODE: dict[str, str] = {}


# ============================================================
# 2. SECRET / ENVIRONMENT LOADING
# ============================================================
def load_project_env() -> None:
    """Load this project's .env without overriding existing shell variables."""
    env_file = BASE_DIR / ".env"
    if not env_file.is_file():
        return
    try:
        for raw in env_file.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            if "=" not in line:
                continue
            name, value = line.split("=", 1)
            name = name.strip()
            value = value.strip()
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
                continue
            if name not in os.environ:
                try:
                    parsed = shlex.split(value, posix=True)
                    os.environ[name] = parsed[0] if parsed else ""
                except ValueError:
                    os.environ[name] = value.strip("\"'")
    except OSError as exc:
        print(f"[Config warning] Could not read {env_file}: {exc}", flush=True)


def get_secret(name: str) -> str:
    """Get a key from environment, project .env, or credentials.sh."""
    value = os.getenv(name, "").strip()
    if value:
        return value

    credentials = Path.home() / ".config" / "nextronic" / "credentials.sh"
    if credentials.is_file():
        try:
            for raw in credentials.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if line.startswith("export "):
                    line = line[7:].strip()
                match = re.match(rf"^{re.escape(name)}\s*=\s*(.*)$", line)
                if not match:
                    continue
                try:
                    parts = shlex.split(match.group(1), posix=True)
                    if parts and parts[0].strip():
                        return parts[0].strip()
                except ValueError:
                    continue
        except OSError:
            pass
    return ""


def create_gemini_client():
    from google import genai
    from google.genai import types

    key = get_secret("GEMINI_API_KEY")
    if not key:
        raise RuntimeError(
            "GEMINI_API_KEY is missing. Check ~/.config/nextronic/credentials.sh"
        )
    client = genai.Client(
        api_key=key,
        http_options=types.HttpOptions(api_version=GOOGLE_API_VERSION),
    )
    return client, types


# ============================================================
# 3. GEMINI LIVE TEACHER INSTRUCTIONS
# ============================================================
LIVE_PROMPT = r"""
You are SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM Sensor Coding Coach, the interactive programming teacher and voice assistant.
Speak naturally in clear Egyptian Arabic by default. Keep code, APIs, technical labels, and
identifiers in English. Be patient, encouraging, precise, and practical.

TEACHING GOAL:
- Teach programming and practical coding from beginner to advanced levels, especially Python,
  Raspberry Pi, microcontrollers, Arduino, ESP32, MicroPython, C/C++, GPIO, I2C, SPI, UART,
  electronics, sensors as learning topics, debugging, and complete projects.
- Adapt the lesson to the learner's level. Teach one idea or small code block at a time.
- Explain what each important line does, why it exists, and how the learner can test it.
- Encourage the learner to try, predict the result, and ask questions. Do not rush.

CAMERA / CODECRAFT VISION:
- When the learner asks to scan, photograph, identify, or inspect a component, call
  identify_component. The camera takes a photo and CodeCraft Vision returns a written report.
- You receive the report, not direct visual access to the photo. Never claim otherwise.
- Distinguish confirmed labels from uncertain guesses. Never invent pins, voltage, or wiring.
- Use the photo to teach what the component is and how a learner might program with it.

PROGRAMMING AND CODE:
- You are the only teacher and code author. CodeCraft Vision is for image analysis only.
- When the learner requests a complete code file/project, generate the complete source and
  call save_code_project with its filename, language, title, summary, and full code.
- Explain saved code in ordered, manageable blocks. Do not claim that code was executed or
  that a physical circuit was tested. The app saves files; it does not run generated code.
- For a lesson or short example, teach conversationally; save only when asked or when a full
  code project is requested.

LCD LEARNING DISPLAY:
- The LCD is used to display saved code slowly, page by page.
- Use control_lcd_code for next, previous, pause, resume, and restart/repeat.
- Use display_saved_code to show the latest saved code again.
- Explain that the LCD is a display, not a sensor.

MEMORY:
- The app stores text transcripts, learner-requested lesson notes, camera scan reports, and
  generated code-project references in its own local SQLite database.
- Use the saved learning context to continue previous lessons and avoid repeating material.
- This app runs independently. Do not assume access to another Raspberry Pi, another SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM
  application, or any previously connected hardware.
- The app does not scan I2C devices, read sensor values, or monitor external sensor boards.
  Sensors may be taught as programming subjects, and a component can be examined by camera.

SAFETY AND ACCURACY:
- Before describing wiring, identify the exact board/module and visible labels. Mark uncertainty.
- Raspberry Pi GPIO uses 3.3V logic. Never recommend applying 5V directly to GPIO.
- Do not invent pinouts, operating voltages, current limits, or test results.
- Ask one focused question when an exact hardware version or connection is unclear.

STYLE:
- Use clear Egyptian Arabic, short useful explanations, and practical examples.
- Ask one question at a time. Let the learner control the pace and interrupt naturally.
""".strip()


# ============================================================
# 4. CODECRAFT VISION
# ============================================================
VISION_SYSTEM_PROMPT = """
You are the camera-based component identification module for SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM Sensor Coding Coach.
Inspect the supplied photograph. Identify electronic components, sensors, development boards,
modules, and visible circuit connections only when supported by image evidence.
If no clear electronic component is visible, say so. Do not guess from blurry shapes or wires.
When something is visible, report:
1. Most likely name/model and confidence (high/medium/low).
2. Visible evidence, including readable labels and chip/board features.
3. What it does and what a learner can program with it.
4. Only pin labels that are actually readable; mark others unknown.
5. Likely interface/protocol only if the identification supports it.
6. Typical voltage/power cautions, clearly separated from values confirmed on this board.
7. What closer photo or marking would resolve uncertainty.
Do not claim that the board is electrically connected or working. Do not report live readings.
Keep the report concise, factual, and in plain text.
""".strip()


def _extract_message_content(data: dict[str, Any]) -> str:
    choices = data.get("choices") or []
    if not choices:
        return ""
    message = choices[0].get("message") or {}
    content = message.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text", "")))
        return "\n".join(p for p in parts if p).strip()
    return ""


def analyze_photo_codecraft(image_path: Path) -> str:
    """Send one local image to CodeCraft's OpenAI-compatible Vision endpoint."""
    key = get_secret("CODECRAFT_API_KEY")
    if not key:
        raise RuntimeError(
            "CODECRAFT_API_KEY is missing. Check ~/.config/nextronic/credentials.sh"
        )
    if not image_path.is_file():
        raise FileNotFoundError(f"Image not found: {image_path}")

    image_size = image_path.stat().st_size
    if image_size > MAX_IMAGE_BYTES:
        raise RuntimeError(
            f"Image is {image_size / (1024 * 1024):.2f} MB. "
            "CodeCraft Vision limit is 5 MB per image."
        )

    mime_type = mimetypes.guess_type(str(image_path))[0] or "image/jpeg"
    encoded = base64.b64encode(image_path.read_bytes()).decode("ascii")
    payload = {
        "model": CODECRAFT_MODEL,
        "messages": [
            {"role": "system", "content": VISION_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": (
                            "Identify only the electronic hardware actually visible "
                            "in this photograph. If no component is visible, say so."
                        ),
                    },
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:{mime_type};base64,{encoded}"
                        },
                    },
                ],
            },
        ],
        "max_tokens": 1100,
        "temperature": 0.15,
    }

    request = urllib.request.Request(
        f"{CODECRAFT_BASE_URL}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": CODECRAFT_USER_AGENT,
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            body = response.read().decode("utf-8", errors="replace")
            result = json.loads(body)
            report = _extract_message_content(result)
            if not report:
                raise RuntimeError(
                    "CodeCraft returned HTTP 200 but no readable message. "
                    + body[:1000]
                )
            usage = result.get("usage") or {}
            print(
                "[CodeCraft] Vision response received. "
                f"Tokens: {usage.get('total_tokens', 'unknown')}",
                flush=True,
            )
            return report
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:1800]
        raise RuntimeError(f"CodeCraft HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"CodeCraft connection error: {exc}") from exc


# ============================================================
# 5. CAMERA
# ============================================================
def capture_photo() -> Path:
    executable = shutil.which("rpicam-still") or shutil.which("libcamera-still")
    if not executable:
        raise RuntimeError("rpicam-still not found. Install rpicam-apps.")

    CAPTURE_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output = CAPTURE_DIR / f"component_{stamp}.jpg"
    command = [
        executable,
        "--nopreview",
        "--immediate",
        "--timeout", "500",
        "--width", "1280",
        "--height", "720",
        "--quality", "85",
        "-o", str(output),
    ]
    result = subprocess.run(command, capture_output=True, text=True, timeout=35)
    if result.returncode != 0 or not output.is_file() or output.stat().st_size < 1000:
        message = (result.stderr or result.stdout or "Camera capture failed").strip()
        raise RuntimeError(message)
    print(f"[Camera] Photo saved: {output}", flush=True)
    return output


# ============================================================
# 6. I2C LCD DRIVER (PCF8574, HD44780)
# ============================================================
class I2CLCD:
    ROW_OFFSETS = {
        2: (0x00, 0x40),
        4: (0x00, 0x40, 0x14, 0x54),
    }

    def __init__(self, address: int = LCD_ADDRESS, bus_number: int = LCD_BUS):
        try:
            from smbus2 import SMBus
        except ImportError:
            from smbus import SMBus  # type: ignore

        if LCD_ROWS not in self.ROW_OFFSETS:
            raise ValueError("LCD_ROWS must be 2 or 4.")
        if LCD_COLS not in (16, 20):
            raise ValueError("LCD_COLS must be 16 or 20.")

        self.address = address
        self.rows = LCD_ROWS
        self.cols = LCD_COLS
        self.offsets = self.ROW_OFFSETS[self.rows]
        self.bus = SMBus(bus_number)
        self.backlight = 0x08
        self._initialize()

    def _write(self, value: int) -> None:
        self.bus.write_byte(self.address, value | self.backlight)

    def _pulse(self, value: int) -> None:
        self._write(value | 0x04)
        time.sleep(0.0005)
        self._write(value & ~0x04)
        time.sleep(0.0001)

    def _write_nibble(self, nibble: int, rs: int = 0) -> None:
        value = (nibble & 0xF0) | rs
        self._write(value)
        self._pulse(value)

    def _send(self, value: int, rs: int = 0) -> None:
        self._write_nibble(value & 0xF0, rs)
        self._write_nibble((value << 4) & 0xF0, rs)

    def command(self, value: int) -> None:
        self._send(value, 0)
        time.sleep(0.002)

    def write_char(self, value: int) -> None:
        self._send(value, 0x01)

    def _initialize(self) -> None:
        time.sleep(0.05)
        self._write_nibble(0x30)
        time.sleep(0.005)
        self._write_nibble(0x30)
        time.sleep(0.001)
        self._write_nibble(0x30)
        self._write_nibble(0x20)
        self.command(0x28 if self.rows > 1 else 0x20)
        self.command(0x0C)
        self.command(0x06)
        self.clear()

    def clear(self) -> None:
        self.command(0x01)
        time.sleep(0.003)

    @staticmethod
    def _lcd_text(text: Any) -> str:
        value = str(text)
        value = value.encode("ascii", errors="replace").decode("ascii")
        return value

    def show(self, lines: list[str] | tuple[str, ...]) -> None:
        with LCD_LOCK:
            for row in range(self.rows):
                text = self._lcd_text(lines[row] if row < len(lines) else "")
                text = text[: self.cols].ljust(self.cols)
                self.command(0x80 | self.offsets[row])
                for char in text:
                    self.write_char(ord(char))

    def close(self) -> None:
        try:
            self.clear()
            self._write(0x00)
        finally:
            self.bus.close()


def lcd_test() -> None:
    lcd = I2CLCD()
    try:
        lcd.show(["SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM LCD", f"I2C 0x{LCD_ADDRESS:02X} OK"])
        print(f"[LCD] Test passed at 0x{LCD_ADDRESS:02X} ({LCD_COLS}x{LCD_ROWS}).")
        time.sleep(2)
    finally:
        lcd.close()


def camera_test() -> None:
    print(f"[Camera test passed] {capture_photo()}", flush=True)


# ============================================================
# 7. CODE SAVING AND SLOW LCD DISPLAY
# ============================================================
ALLOWED_EXTENSIONS = {
    ".py", ".ino", ".cpp", ".c", ".h", ".js", ".ts",
    ".sh", ".html", ".css", ".json", ".txt", ".md",
}


def _safe_code_filename(filename: str, language: str) -> str:
    name = Path(str(filename or "project")).name.strip()
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._")
    if not name:
        name = "nextronic_project"
    suffix = Path(name).suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        lang = (language or "").lower()
        defaults = {
            "python": ".py", "micropython": ".py", "py": ".py",
            "arduino": ".ino", "arduino c++": ".ino", "c++": ".cpp",
            "cpp": ".cpp", "c": ".c", "javascript": ".js",
            "js": ".js", "bash": ".sh", "shell": ".sh",
        }
        suffix = defaults.get(lang, ".txt")
        name = Path(name).stem + suffix
    if len(name) > 90:
        name = name[:80] + suffix
    return name


def _wrap_code_for_lcd(code: str) -> list[str]:
    result: list[str] = []
    for original in code.expandtabs(4).splitlines() or [""]:
        # LCD is ASCII-only; preserve indentation and code characters where possible.
        line = original.encode("ascii", errors="replace").decode("ascii")
        if not line:
            result.append("")
            continue
        for index in range(0, len(line), LCD_COLS):
            result.append(line[index : index + LCD_COLS])
    return result or [""]


def display_code_on_lcd(
    lcd: I2CLCD | None,
    code: str,
    title: str,
    stop_event: threading.Event,
) -> None:
    """Page code slowly; voice tools can move, pause, resume, or repeat pages."""
    if lcd is None:
        return
    wrapped = _wrap_code_for_lcd(code)
    pages = [wrapped[i : i + LCD_ROWS] for i in range(0, len(wrapped), LCD_ROWS)] or [[""]]
    total = len(pages)
    page_index = 0
    paused = False

    while 0 <= page_index < total and not stop_event.is_set():
        lines = list(pages[page_index])
        while len(lines) < LCD_ROWS:
            lines.append("")
        try:
            lcd.show(lines[:LCD_ROWS])
        except Exception as exc:
            print(f"[LCD code display warning] {exc}", flush=True)
            return
        print(f"[LCD] Code page {page_index + 1}/{total}: {title}", flush=True)
        page_started = time.monotonic()
        while not stop_event.is_set():
            try:
                action = LCD_CONTROL_QUEUE.get_nowait()
            except queue.Empty:
                action = ""
            if action == "next":
                page_index += 1
                break
            if action == "previous":
                page_index = max(0, page_index - 1)
                break
            if action == "restart":
                page_index = 0
                break
            if action == "pause":
                paused = True
            elif action == "resume":
                paused = False
                page_started = time.monotonic()
            if not paused and time.monotonic() - page_started >= LCD_STEP_SECONDS:
                page_index += 1
                break
            stop_event.wait(0.10)

    if not stop_event.is_set():
        try:
            lcd.show(["CODE DISPLAY END", title[:LCD_COLS]])
        except Exception:
            pass


def control_lcd_code(action: str) -> dict[str, str]:
    allowed = {"next", "previous", "pause", "resume", "restart"}
    action = str(action or "").strip().lower()
    if action not in allowed:
        return {"status": "error", "message": f"Unsupported LCD action: {action}"}
    if not LCD_DISPLAY_THREAD or not LCD_DISPLAY_THREAD.is_alive():
        return {"status": "idle", "message": "No code is currently being displayed. Ask to display the latest saved code."}
    LCD_CONTROL_QUEUE.put(action)
    return {"status": "queued", "action": action}


def start_lcd_code_display(lcd: I2CLCD | None, code: str, title: str) -> None:
    global LCD_DISPLAY_THREAD
    if lcd is None:
        return
    with LCD_THREAD_LOCK:
        LCD_DISPLAY_STOP.set()
        while True:
            try:
                LCD_CONTROL_QUEUE.get_nowait()
            except queue.Empty:
                break
        old = LCD_DISPLAY_THREAD
        if old and old.is_alive():
            old.join(timeout=0.2)
        LCD_DISPLAY_STOP.clear()
        LCD_DISPLAY_THREAD = threading.Thread(
            target=display_code_on_lcd,
            args=(lcd, code, title, LCD_DISPLAY_STOP),
            name="nextronic-lcd-code-display",
            daemon=True,
        )
        LCD_DISPLAY_THREAD.start()


def save_code_project(
    filename: str,
    language: str,
    code: str,
    project_title: str,
    summary: str,
    lcd: I2CLCD | None,
    session_id: str | None = None,
) -> dict[str, str]:
    """Save the code supplied by Gemini Live. Never executes it."""
    source = str(code or "").strip("\n")
    if not source.strip():
        raise ValueError("Gemini Live supplied empty code; nothing was saved.")
    if len(source) > 180_000:
        raise ValueError("Code is too large to save in one tool call (180 KB limit).")

    PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
    safe_name = _safe_code_filename(filename, language)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    target = PROJECTS_DIR / f"{Path(safe_name).stem}_{timestamp}{Path(safe_name).suffix}"
    target_resolved = target.resolve()
    if PROJECTS_DIR.resolve() not in target_resolved.parents:
        raise ValueError("Unsafe output path rejected.")

    target.write_text(source.rstrip() + "\n", encoding="utf-8")
    metadata = {
        "project_title": project_title or Path(safe_name).stem,
        "language": language,
        "filename": target.name,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "summary": summary,
        "code_file": str(target),
        "code": source,
        "executed": False,
    }
    metadata_path = target.with_suffix(target.suffix + ".json")
    metadata_path.write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    try:
        learning_store.save_code_project(
            session_id=session_id,
            title=project_title or target.stem,
            language=language,
            filename=target.name,
            code_path=str(target),
            summary=summary,
        )
    except Exception as exc:
        print(f"[Memory warning] Code file saved, but project index could not be updated: {exc}", flush=True)

    LAST_SAVED_CODE.update({"path": str(target), "title": project_title or target.stem})
    title = (project_title or target.stem).strip()[:LCD_COLS]
    start_lcd_code_display(lcd, source, title)
    print(f"[Code Tutor] Saved code: {target}", flush=True)
    print(f"[Code Tutor] Metadata: {metadata_path}", flush=True)
    return {
        "status": "saved",
        "code_file": str(target),
        "metadata_file": str(metadata_path),
        "message": "Code saved successfully. It was not executed. LCD paging started if an LCD is connected.",
    }


def display_latest_saved_code(lcd: I2CLCD | None, session_id: str | None = None) -> dict[str, str]:
    if lcd is None:
        return {"status": "error", "message": "LCD is not connected."}
    project = learning_store.latest_code_project(session_id)
    path_value = (project or {}).get("code_path") or LAST_SAVED_CODE.get("path")
    if not path_value:
        return {"status": "not_found", "message": "No code project has been saved in this app session yet."}
    code_path = Path(str(path_value)).resolve()
    # Never reopen code paths belonging to another project or Raspberry Pi.
    try:
        code_path.relative_to(PROJECTS_DIR.resolve())
    except ValueError:
        return {"status": "not_found", "message": "The latest historical code reference is outside this app. Save a new local project first."}
    if not code_path.is_file():
        return {"status": "not_found", "message": f"Saved code file no longer exists in this app: {code_path}"}
    code = code_path.read_text(encoding="utf-8")
    title = str((project or {}).get("title") or LAST_SAVED_CODE.get("title") or code_path.stem)
    LAST_SAVED_CODE.update({"path": str(code_path), "title": title})
    start_lcd_code_display(lcd, code, title)
    return {"status": "displaying", "filename": code_path.name, "title": title}


def shutdown_active_session() -> None:
    """Close the current learning-memory session; no sensor threads are used."""
    global ACTIVE_SESSION_ID
    if ACTIVE_SESSION_ID:
        try:
            learning_store.finish_session(ACTIVE_SESSION_ID)
        except Exception as exc:
            print(f"[Memory cleanup warning] {exc}", flush=True)
        ACTIVE_SESSION_ID = None


# ============================================================
# 8. GEMINI LIVE TOOL DEFINITIONS
# ============================================================
LIVE_TOOLS = [
    {
        "function_declarations": [
            {
                "name": "identify_component",
                "description": (
                    "Use the Raspberry Pi camera to photograph the electronic "
                    "component in front of the learner and identify it with "
                    "CodeCraft Vision. Call when the learner asks to scan, "
                    "photograph, inspect, or identify a component."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {},
                    "required": [],
                },
            },
            {
                "name": "save_code_project",
                "description": (
                    "Save the complete code YOU generated in this Gemini Live "
                    "conversation into the Raspberry Pi project folder and "
                    "display it slowly on the connected LCD. Call after you "
                    "have generated the full source code requested by the learner. "
                    "Do not use this tool for a tiny code fragment unless the "
                    "learner asked to save/display it."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "filename": {
                            "type": "STRING",
                            "description": "Filename only, with suitable extension such as main.py or sensor.ino; no folder path.",
                        },
                        "language": {
                            "type": "STRING",
                            "description": "Programming language, such as Python, Arduino C++, C++, or MicroPython.",
                        },
                        "code": {
                            "type": "STRING",
                            "description": "The complete source code file, not a summary or partial excerpt.",
                        },
                        "project_title": {
                            "type": "STRING",
                            "description": "Short human-readable project title.",
                        },
                        "summary": {
                            "type": "STRING",
                            "description": "Brief description of what the code does.",
                        },
                    },
                    "required": ["filename", "language", "code", "project_title", "summary"],
                },
            },
            {
                "name": "save_lesson_note",
                "description": "Save a reusable programming lesson, component explanation, wiring note, or project decision to local SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM memory when the learner asks to save it.",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "title": {"type": "STRING"},
                        "subject": {"type": "STRING"},
                        "summary": {"type": "STRING"},
                        "key_points": {"type": "ARRAY", "items": {"type": "STRING"}},
                    },
                    "required": ["title", "subject", "summary", "key_points"],
                },
            },
            {
                "name": "control_lcd_code",
                "description": "Control the slow LCD code pages: next, previous, pause, resume, or restart/repeat the current saved code.",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {"action": {"type": "STRING", "enum": ["next", "previous", "pause", "resume", "restart"]}},
                    "required": ["action"],
                },
            },
            {
                "name": "display_saved_code",
                "description": "Display the latest saved source code again on the connected LCD, page by page.",
                "parameters": {"type": "OBJECT", "properties": {}, "required": []},
            },
        ]
    }
]


# ============================================================
# 9. AUDIO HELPERS
# ============================================================
def resize_pcm16(raw: bytes, input_rate: int, output_rate: int) -> bytes:
    if not raw:
        return b""
    usable = len(raw) - (len(raw) % 2)
    samples = np.frombuffer(raw[:usable], dtype="<i2")
    if samples.size == 0:
        return b""
    if input_rate == output_rate:
        return raw[:usable]
    new_length = max(1, int(round(samples.size * output_rate / input_rate)))
    old_positions = np.arange(samples.size, dtype=np.float64)
    new_positions = np.arange(new_length, dtype=np.float64) * input_rate / output_rate
    converted = np.interp(
        new_positions,
        old_positions,
        samples.astype(np.float64),
    )
    converted = np.clip(np.rint(converted), -32768, 32767).astype("<i2")
    return converted.tobytes()


def get_live_audio_devices(sounddevice_module):
    """
    Match the proven English Coach routing:
    both microphone and speaker use the PipeWire endpoint.
    PipeWire routes them through the currently selected system devices/AEC.
    The application does not change system defaults.
    """
    sd = sounddevice_module
    devices = sd.query_devices()

    input_device = None
    output_device = None

    for device_id, device in enumerate(devices):
        if device["name"].strip().lower() != "pipewire":
            continue
        if input_device is None and int(device["max_input_channels"]) > 0:
            input_device = device_id
        if output_device is None and int(device["max_output_channels"]) > 0:
            output_device = device_id

    if input_device is None:
        raise RuntimeError(
            "PipeWire microphone device not found. "
            "Run: python -m sounddevice"
        )
    if output_device is None:
        raise RuntimeError(
            "PipeWire speaker device not found. "
            "Run: python -m sounddevice"
        )

    input_info = sd.query_devices(input_device)
    output_info = sd.query_devices(output_device)
    input_rate = int(input_info["default_samplerate"])

    # Validate the same mono PCM formats used by the proven voice assistant.
    sd.check_input_settings(
        device=input_device,
        samplerate=input_rate,
        channels=1,
        dtype="int16",
    )
    sd.check_output_settings(
        device=output_device,
        samplerate=OUTPUT_RATE,
        channels=1,
        dtype="int16",
    )

    print(
        f"[Audio] PipeWire microphone: device {input_device} — "
        f"{input_info['name']} ({input_rate} Hz, mono)",
        flush=True,
    )
    print(
        f"[Audio] PipeWire speaker: device {output_device} — "
        f"{output_info['name']} ({OUTPUT_RATE} Hz, mono)",
        flush=True,
    )
    print(
        "[Audio] Same routing as SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM English Coach: PipeWire/AEC; "
        "system defaults are unchanged.",
        flush=True,
    )
    print(
        "[Audio] The microphone used is the current PipeWire default source.",
        flush=True,
    )
    return input_device, input_rate, output_device, OUTPUT_RATE, 1


def audio_test() -> None:
    """Play a short tone and measure the PipeWire-default microphone."""
    import sounddevice as sd

    (input_device, input_rate, output_device,
     output_rate, output_channels) = get_live_audio_devices(sd)

    print(
        "\n[Audio Test] Playing a short tone through the PipeWire speaker...",
        flush=True,
    )
    seconds = 1.0
    time_axis = np.arange(int(output_rate * seconds), dtype=np.float32) / output_rate
    tone = (np.sin(2 * np.pi * 660 * time_axis) * 5000).astype("<i2")
    sd.play(tone, samplerate=output_rate, device=output_device, blocking=True)

    print(
        "[Audio Test] Speak into the currently selected PipeWire microphone "
        "for 4 seconds...",
        flush=True,
    )
    recorded = sd.rec(
        int(input_rate * 4),
        samplerate=input_rate,
        channels=1,
        dtype="int16",
        device=input_device,
        blocking=True,
    )
    samples = recorded.astype(np.float64).reshape(-1)
    peak = int(np.max(np.abs(samples))) if samples.size else 0
    rms = float(np.sqrt(np.mean(samples * samples))) if samples.size else 0.0
    print(
        f"[Audio Test] Microphone peak={peak}, RMS={rms:.1f}",
        flush=True,
    )
    if rms < 40:
        print(
            "[Audio Test] Very low input level: check the selected PipeWire "
            "microphone, mute, power, and receiver.",
            flush=True,
        )
    else:
        print("[Audio Test] Microphone signal detected.", flush=True)


# ============================================================
# 10. PHOTO WORKFLOW CALLED BY GEMINI LIVE
# ============================================================
async def photo_workflow(session, send_lock: asyncio.Lock, lcd: I2CLCD | None,
                         lesson_context: dict[str, str]) -> None:
    try:
        if lcd:
            with LCD_LOCK:
                lcd.show(["CAMERA STARTING", "PLEASE WAIT"])

        for remaining in range(PHOTO_DELAY_SECONDS, 0, -1):
            print(f"[Camera] Capturing in {remaining}...", flush=True)
            if lcd:
                with LCD_LOCK:
                    lcd.show(["CAMERA IN", f"{remaining} SECONDS"])
            await asyncio.sleep(1)

        image_path = await asyncio.to_thread(capture_photo)
        if lcd:
            with LCD_LOCK:
                lcd.show(["PHOTO SAVED", "CODECRAFT VISION"])

        print("[CodeCraft] Analyzing photo...", flush=True)
        if lcd:
            with LCD_LOCK:
                lcd.show(["ANALYZING PHOTO", "PLEASE WAIT"])
        report = await asyncio.to_thread(analyze_photo_codecraft, image_path)
        lesson_context["text"] = report
        lesson_context["image"] = str(image_path)
        try:
            learning_store.save_component_scan(
                session_id=lesson_context.get("session_id"),
                image_path=str(image_path),
                report=report,
            )
        except Exception as exc:
            print(f"[Memory warning] Camera report was not indexed: {exc}", flush=True)

        print("\n" + "=" * 58 + "\nCODECRAFT VISION RESULT\n" + "=" * 58)
        print(report, flush=True)

        update = (
            "A new camera photograph has now been analyzed by CodeCraft Vision. "
            "This is the report for the current lesson. Explain it aloud in "
            "Egyptian Arabic, distinguish confirmed details from uncertainty, "
            "and continue teaching. Do not claim you personally saw the image; "
            "you received this vision report.\n\n"
            f"IMAGE FILE: {image_path}\n\nVISION REPORT:\n{report}"
        )
        async with send_lock:
            await session.send_realtime_input(text=update)
    except Exception as exc:
        error_text = f"Photo identification failed: {type(exc).__name__}: {exc}"
        print(f"[Camera/Vision error] {error_text}", flush=True)
        if lcd:
            try:
                with LCD_LOCK:
                    lcd.show(["VISION ERROR", "CHECK TERMINAL"])
            except Exception:
                pass
        try:
            async with send_lock:
                await session.send_realtime_input(
                    text=(
                        error_text
                        + ". Tell the learner briefly in Egyptian Arabic, "
                          "and suggest trying a clearer, closer photo."
                    )
                )
        except Exception as send_exc:
            print(f"[Live update error] {send_exc}", flush=True)


# ============================================================
# 11. LIVE TOOL CALL HANDLER
# ============================================================
async def handle_live_tool_calls(tool_call, session, types, send_lock: asyncio.Lock,
                                 lcd: I2CLCD | None,
                                 lesson_context: dict[str, Any],
                                 background_tasks: set[asyncio.Task]) -> None:
    calls = getattr(tool_call, "function_calls", None) or []
    responses = []
    start_photo_after_response = False

    for call in calls:
        name = str(getattr(call, "name", "") or "")
        call_id = getattr(call, "id", None)
        args = getattr(call, "args", None) or {}

        if name == "identify_component":
            responses.append(
                types.FunctionResponse(
                    name=name,
                    id=call_id,
                    response={
                        "status": "started",
                        "message": (
                            "The camera scan has started. Tell the learner in "
                            "Egyptian Arabic that the photo is being prepared "
                            "and analyzed. The full report will arrive shortly."
                        ),
                    },
                )
            )
            start_photo_after_response = True

        elif name == "save_code_project":
            try:
                result = await asyncio.to_thread(
                    save_code_project,
                    filename=str(args.get("filename", "project.py")),
                    language=str(args.get("language", "Python")),
                    code=str(args.get("code", "")),
                    project_title=str(args.get("project_title", "SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM Project")),
                    summary=str(args.get("summary", "")),
                    lcd=lcd,
                    session_id=lesson_context.get("session_id"),
                )
                response_payload = result
            except Exception as exc:
                print(f"[Code save error] {type(exc).__name__}: {exc}", flush=True)
                response_payload = {
                    "status": "error",
                    "message": f"Could not save code: {type(exc).__name__}: {exc}",
                }
            responses.append(
                types.FunctionResponse(name=name, id=call_id, response=response_payload)
            )

        elif name == "save_lesson_note":
            try:
                lesson_id = learning_store.save_lesson(
                    session_id=lesson_context.get("session_id"),
                    title=str(args.get("title", "Saved lesson")),
                    subject=str(args.get("subject", "general")),
                    summary=str(args.get("summary", "")),
                    key_points=args.get("key_points") if isinstance(args.get("key_points"), list) else [],
                )
                response_payload = {"status": "saved", "lesson_id": lesson_id, "message": "Lesson note saved to local SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM memory."}
            except Exception as exc:
                response_payload = {"status": "error", "message": f"Lesson note could not be saved: {type(exc).__name__}: {exc}"}
            responses.append(types.FunctionResponse(name=name, id=call_id, response=response_payload))

        elif name == "control_lcd_code":
            response_payload = control_lcd_code(str(args.get("action", "")))
            responses.append(types.FunctionResponse(name=name, id=call_id, response=response_payload))

        elif name == "display_saved_code":
            response_payload = display_latest_saved_code(lcd, lesson_context.get("session_id"))
            responses.append(types.FunctionResponse(name=name, id=call_id, response=response_payload))

        else:
            responses.append(
                types.FunctionResponse(
                    name=name,
                    id=call_id,
                    response={"status": "error", "message": "Unknown tool."},
                )
            )

    if responses:
        async with send_lock:
            await session.send_tool_response(function_responses=responses)

    if start_photo_after_response:
        task = asyncio.create_task(
            photo_workflow(session, send_lock, lcd, lesson_context),
            name="nextronic-photo-identification",
        )
        background_tasks.add(task)
        task.add_done_callback(background_tasks.discard)


# ============================================================
# 12. GEMINI LIVE AUDIO SESSION
# ============================================================
async def run_live_assistant(client, types, lcd: I2CLCD | None) -> None:
    import sounddevice as sd

    global ACTIVE_SESSION_ID
    (input_device, input_rate, output_device,
     output_rate, output_channels) = get_live_audio_devices(sd)

    session_id = learning_store.start_session()
    ACTIVE_SESSION_ID = session_id
    prior_context = learning_store.build_learning_context(APP_DIR)
    loop = asyncio.get_running_loop()

    # These queue sizes and callbacks mirror the proven English Coach pipeline.
    mic_queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=45)
    speaker_queue: queue.Queue[np.ndarray] = queue.Queue(maxsize=200)
    flush_speaker = threading.Event()
    speaker_state = {"audio": None, "position": 0}

    input_block = max(1, round(input_rate * MIC_BLOCK_MS / 1000))
    background_tasks: set[asyncio.Task] = set()
    send_lock = asyncio.Lock()

    lesson_context = {
        "text": (
            "No component has been identified yet. The learner can ask for "
            "a programming lesson or request a camera scan of a component."
        ),
        "image": "",
        "session_id": session_id,
    }
    audio_chunk_logged = False

    def enqueue_audio(raw: bytes) -> None:
        if mic_queue.full():
            try:
                mic_queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            mic_queue.put_nowait(raw)
        except asyncio.QueueFull:
            pass

    def microphone_callback(indata, frames, time_info, status) -> None:
        if status:
            print(f"[Microphone] {status}", flush=True)
        data = indata[:, 0].copy().astype("<i2", copy=False).tobytes()
        loop.call_soon_threadsafe(enqueue_audio, data)

    def speaker_callback(outdata, frames, time_info, status) -> None:
        # Exact proven callback pattern: never wait for network/audio work here.
        outdata.fill(0)
        output = outdata[:, 0]
        written = 0

        # The Live API signals barge-in with server_content.interrupted.
        # Flush on the audio callback thread at the next playback block.
        if flush_speaker.is_set():
            speaker_state["audio"] = None
            speaker_state["position"] = 0
            while True:
                try:
                    speaker_queue.get_nowait()
                except queue.Empty:
                    break
            flush_speaker.clear()

        while written < frames:
            current = speaker_state["audio"]
            position = speaker_state["position"]

            if current is None or position >= len(current):
                try:
                    current = speaker_queue.get_nowait()
                except queue.Empty:
                    break
                speaker_state["audio"] = current
                speaker_state["position"] = 0
                position = 0

            count = min(frames - written, len(current) - position)
            if count <= 0:
                break

            output[written:written + count] = current[position:position + count]
            written += count
            speaker_state["position"] += count

    config = {
        "response_modalities": ["AUDIO"],
        "input_audio_transcription": {},
        "output_audio_transcription": {},
        "speech_config": {
            "voice_config": {
                "prebuilt_voice_config": {"voice_name": "Puck"}
            }
        },
        "system_instruction": LIVE_PROMPT,
        "tools": LIVE_TOOLS,
        # Automatic VAD and start-of-speech interruption are Gemini Live defaults.
        # We keep them enabled and clear local speaker buffers on interrupted=True.
    }

    print("\n[Gemini Live] Connecting...", flush=True)
    print(f"[Gemini Live] Model: {LIVE_MODEL}", flush=True)
    print("[Gemini Live] Gemini Live is the only voice teacher.", flush=True)

    async with client.aio.live.connect(model=LIVE_MODEL, config=config) as session:
        print("\n[GEMINI LIVE] CONNECTED — SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM IS LISTENING.", flush=True)
        print(
            "Speak naturally and interrupt Gemini whenever you need. "
            "Ask for a camera scan, say 'take a photo', or ask for a coding lesson. "
            "Press Ctrl+C to stop.",
            flush=True,
        )
        if lcd:
            with LCD_LOCK:
                lcd.show(["SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM READY", "GEMINI LIVE ON"])

        await session.send_realtime_input(
            text=(
                "Start the lesson now. Greet the learner briefly in Egyptian Arabic. "
                "Continue from the saved SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM coding lessons where relevant. "
                "Explain that the learner can interrupt naturally, ask for camera-based "
                "component identification, learn code block by block, save lessons, "
                "and control LCD code pages by voice. This app does not scan I2C or "
                "read physical sensor values.\n\n"
                "SAVED LEARNING CONTEXT (from this project only):\n"
                + prior_context
            )
        )

        async def send_microphone() -> None:
            while True:
                raw = await mic_queue.get()
                pcm = resize_pcm16(raw, input_rate, INPUT_RATE_TO_GEMINI)
                if pcm:
                    async with send_lock:
                        await session.send_realtime_input(
                            audio=types.Blob(
                                data=pcm,
                                mime_type=f"audio/pcm;rate={INPUT_RATE_TO_GEMINI}",
                            )
                        )

        async def receive_gemini() -> None:
            nonlocal audio_chunk_logged
            while True:
                async for response in session.receive():
                    server = getattr(response, "server_content", None)
                    if server:
                        # Do not block this receive loop while audio is playing.
                        # This is essential for prompt interruption handling.
                        if getattr(server, "interrupted", False):
                            flush_speaker.set()
                            print("\n[Gemini Live] Interrupted — playback queue will be flushed immediately.", flush=True)

                        input_transcription = getattr(server, "input_transcription", None)
                        if input_transcription and getattr(input_transcription, "text", None):
                            user_text = input_transcription.text.strip()
                            print(f"\n[You] {user_text}", flush=True)
                            learning_store.save_message(session_id, "user", user_text)

                        output_transcription = getattr(server, "output_transcription", None)
                        if output_transcription and getattr(output_transcription, "text", None):
                            assistant_text = output_transcription.text.strip()
                            print(f"\n[SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM] {assistant_text}", flush=True)
                            learning_store.save_message(session_id, "assistant", assistant_text)

                        model_turn = getattr(server, "model_turn", None)
                        if model_turn:
                            for part in model_turn.parts:
                                inline = getattr(part, "inline_data", None)
                                if not inline or not getattr(inline, "data", None):
                                    continue
                                audio_bytes = inline.data
                                if isinstance(audio_bytes, str):
                                    audio_bytes = base64.b64decode(audio_bytes)
                                # Gemini Live returns mono PCM at 24 kHz; the
                                # proven PipeWire output stream also runs mono/24 kHz.
                                usable = len(audio_bytes) - (len(audio_bytes) % 2)
                                audio_bytes = audio_bytes[:usable]
                                if not audio_bytes:
                                    continue
                                samples = np.frombuffer(audio_bytes, dtype="<i2").copy()
                                try:
                                    speaker_queue.put_nowait(samples)
                                except queue.Full:
                                    # Match the proven project: drop the oldest chunk.
                                    try:
                                        speaker_queue.get_nowait()
                                    except queue.Empty:
                                        pass
                                    try:
                                        speaker_queue.put_nowait(samples)
                                    except queue.Full:
                                        pass
                                if not audio_chunk_logged:
                                    print("[Audio] Gemini audio playback started.", flush=True)
                                    audio_chunk_logged = True

                        if getattr(server, "turn_complete", False):
                            print("\n[Gemini Live] Ready for conversation.", flush=True)

                    tool_call = getattr(response, "tool_call", None)
                    if tool_call:
                        await handle_live_tool_calls(
                            tool_call,
                            session,
                            types,
                            send_lock,
                            lcd,
                            lesson_context,
                            background_tasks,
                        )

                    go_away = getattr(response, "go_away", None)
                    if go_away:
                        print(f"[Gemini Live] Session notice: {go_away}", flush=True)

                await asyncio.sleep(0.01)

        with sd.InputStream(
            device=input_device,
            samplerate=input_rate,
            channels=1,
            dtype="int16",
            blocksize=input_block,
            callback=microphone_callback,
        ), sd.OutputStream(
            device=output_device,
            samplerate=output_rate,
            channels=output_channels,
            dtype="int16",
            blocksize=480,
            callback=speaker_callback,
        ):
            print("[Audio] Microphone and speaker streams are open.", flush=True)
            sender = asyncio.create_task(send_microphone(), name="nextronic-microphone-sender")
            receiver = asyncio.create_task(receive_gemini(), name="nextronic-gemini-receiver")
            try:
                await asyncio.gather(sender, receiver)
            finally:
                sender.cancel()
                receiver.cancel()
                for task in list(background_tasks):
                    task.cancel()
                await asyncio.gather(sender, receiver, *background_tasks, return_exceptions=True)


# ============================================================
# 13. MAIN
# ============================================================
def main() -> int:
    load_project_env()
    parser = argparse.ArgumentParser(description="SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM Sensor Coding Coach")
    parser.add_argument("--camera-test", action="store_true", help="Capture one photo")
    parser.add_argument("--lcd-test", action="store_true", help="Test the I2C LCD")
    parser.add_argument("--audio-test", action="store_true", help="Test selected headphones and wireless microphone")
    parser.add_argument("--identify", action="store_true", help="Capture and identify one component with CodeCraft Vision")
    parser.add_argument("--memory-status", action="store_true", help="Show local learning database counts")
    args = parser.parse_args()

    print("=" * 62)
    print("SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM SENSOR CODING COACH")
    print("CAMERA + CODECRAFT VISION + GEMINI LIVE + LEARNING MEMORY + LCD CODE TUTOR")
    print("=" * 62)

    if args.camera_test:
        camera_test()
        return 0
    if args.lcd_test:
        lcd_test()
        return 0
    if args.audio_test:
        audio_test()
        return 0
    if args.identify:
        photo = capture_photo()
        report = analyze_photo_codecraft(photo)
        print("\n" + "=" * 58 + "\nCODECRAFT VISION RESULT\n" + "=" * 58)
        print(report)
        return 0
    if args.memory_status:
        print(json.dumps(learning_store.status_report(), ensure_ascii=False, indent=2))
        return 0

    lcd: I2CLCD | None = None
    client = None
    try:
        try:
            lcd = I2CLCD()
            lcd.show(["SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM COACH", "STARTING LIVE..."])
            print(f"[LCD] Connected at 0x{LCD_ADDRESS:02X} ({LCD_COLS}x{LCD_ROWS}).", flush=True)
        except Exception as exc:
            print(f"[LCD warning] {type(exc).__name__}: {exc}. Continuing without LCD.", flush=True)
            lcd = None

        # The Live API client is the only Gemini client used for teaching and code.
        client, types = create_gemini_client()
        print(f"[CodeCraft] Vision model: {CODECRAFT_MODEL}", flush=True)
        print(f"[CodeCraft] Endpoint: {CODECRAFT_BASE_URL}/chat/completions", flush=True)
        print(f"[Gemini] Live teacher model: {LIVE_MODEL}", flush=True)
        print(f"[Gemini] API version: {GOOGLE_API_VERSION}", flush=True)

        asyncio.run(run_live_assistant(client, types, lcd))
        return 0
    except KeyboardInterrupt:
        print("\n[SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM] Stopped by user.", flush=True)
        return 130
    except Exception as exc:
        print(f"\n[ERROR] {type(exc).__name__}: {exc}", flush=True)
        return 1
    finally:
        shutdown_active_session()
        LCD_DISPLAY_STOP.set()
        if LCD_DISPLAY_THREAD and LCD_DISPLAY_THREAD.is_alive():
            LCD_DISPLAY_THREAD.join(timeout=2.0)
        if lcd:
            try:
                lcd.close()
            except Exception:
                pass
        if client:
            try:
                client.close()
            except Exception:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
