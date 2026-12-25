"""Gemini Vision Sensor Recognition + Raspberry Pi Camera Capture for SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM Sensor & Coding Coach."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

import config as cfg
import memory_store

try:
    from google import genai
    from google.genai import types
except Exception:
    genai = types = None


def check_pi_camera_available() -> tuple[bool, str]:
    for cmd in ("rpicam-still", "libcamera-still", "fswebcam"):
        if shutil.which(cmd):
            return True, cmd
    if Path("/dev/video0").exists():
        return True, "/dev/video0"
    return False, "Browser Camera / Upload"


def capture_from_pi_camera() -> tuple[bool, bytes | None, str]:
    """Capture a JPEG frame from the Raspberry Pi Camera (rpicam-still / libcamera-still / fswebcam / OpenCV)."""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_file = cfg.CAPTURES_DIR / f"pi_cam_{stamp}.jpg"
    try:
        if shutil.which("rpicam-still"):
            subprocess.run(["rpicam-still", "-n", "-t", "500", "--width", "1280", "--height", "720", "-o", str(out_file)], check=True, timeout=12)
            return True, out_file.read_bytes(), out_file.name
        if shutil.which("libcamera-still"):
            subprocess.run(["libcamera-still", "-n", "-t", "500", "--width", "1280", "--height", "720", "-o", str(out_file)], check=True, timeout=12)
            return True, out_file.read_bytes(), out_file.name
        if shutil.which("fswebcam"):
            subprocess.run(["fswebcam", "-r", "1280x720", "--no-banner", str(out_file)], check=True, timeout=10)
            return True, out_file.read_bytes(), out_file.name
        # OpenCV fallback if installed
        try:
            import cv2
            cap = cv2.VideoCapture(0)
            ok, frame = cap.read()
            cap.release()
            if ok and frame is not None:
                cv2.imwrite(str(out_file), frame)
                return True, out_file.read_bytes(), out_file.name
        except Exception:
            pass
    except Exception as exc:
        return False, None, f"Pi camera capture failed: {exc}"
    return False, None, "No Pi camera tool detected (use Mobile/Laptop Camera or Upload Image)."


def analyze_sensor_image(
    image_bytes: bytes,
    filename: str = "sensor.jpg",
    prog_lang: str = "Python",
    spoken_lang: str = "Arabic (Egyptian)",
    source: str = "upload",
    mime_type: str = "image/jpeg",
    session_id: str | None = None,
) -> dict[str, Any]:
    """Identify an electronic sensor/module using Gemini Vision and persist full details + starter code."""
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(filename).name)[:100] or "sensor.jpg"
    saved_name = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{safe_name}"
    saved_path = cfg.UPLOADS_DIR / saved_name
    saved_path.write_bytes(image_bytes)

    api_key = cfg.load_api_key()
    if not api_key or genai is None:
        return {
            "ok": False,
            "error": "GEMINI_API_KEY not set (or google-genai missing). Set your API key in the dashboard or .env to enable Gemini Vision.",
            "image_file": saved_name,
        }

    prompt = f"""
You are SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM Sensor & Coding Coach (Expert Embedded Systems Engineer & Teacher).
Analyze the attached image of an electronic component, sensor, actuator, or microcontroller board.
Target programming language for starter code: {prog_lang}.
Explain clearly with friendly educational tone (you may include helpful Arabic/English engineering clarity for a {spoken_lang} speaker).

Return ONLY valid JSON with these exact keys:
{{
  "sensor_name": "Exact visible module/sensor name (DO NOT guess DHT22 unless you clearly see a blue/white DHT grid; if unclear write Unknown Component)",
  "category": "Category (e.g., Environmental / Motion / Distance / Gas / Optical / Actuator / Display)",
  "protocol": "Interface protocol (e.g., I2C 0x68, 1-Wire Digital, Analog ADC, PWM 50Hz, GPIO)",
  "voltage": "Operating voltage (e.g., 3.3V - 5V)",
  "pinout": "Clear pin-by-pin Raspberry Pi / MCU wiring guide",
  "working_principle": "How this sensor works internally in 2-3 clear sentences",
  "pros": "Key advantages / strengths (المميزات)",
  "cons": "Limitations / drawbacks (العيوب)",
  "warnings": "Critical wiring safety warnings, common mistakes, and electrical side-effects (التحذيرات والأخطاء الشائعة)",
  "sample_code": "Short, clean, 4-8 line beginner-friendly {prog_lang} starter code suitable for reading line-by-line on a 16x2 LCD",
  "coach_summary": "A warm 2-sentence spoken summary introducing this sensor and inviting the student to practice its code line-by-line."
}}
""".strip()

    try:
        client = genai.Client(api_key=api_key)
        resp = client.models.generate_content(
            model=cfg.GEMINI_VISION_MODEL,
            contents=[
                types.Part.from_bytes(data=image_bytes, mime_type=mime_type or "image/jpeg"),
                prompt,
            ],
            config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0.2),
        )
        raw_txt = (resp.text or "").strip()
        client.close()
        s_i, e_i = raw_txt.find("{"), raw_txt.rfind("}")
        parsed = json.loads(raw_txt[s_i:e_i + 1]) if (s_i >= 0 and e_i > s_i) else {}
        if not parsed.get("sensor_name"):
            return {"ok": False, "error": "Gemini Vision could not parse a sensor from this image.", "raw": raw_txt[:300]}

        parsed["sample_lang"] = prog_lang
        parsed["source"] = source
        parsed["image_file"] = saved_name
        saved_row = memory_store.save_learned_sensor(parsed)
        if parsed.get("sample_code"):
            memory_store.log_code_snippet(
                code_text=parsed["sample_code"],
                prog_lang=prog_lang,
                mode="sensors",
                lesson_title=f"Vision Scan: {parsed['sensor_name']}",
                sensor_name=parsed["sensor_name"],
                explanation=parsed.get("working_principle", ""),
                session_id=session_id,
                displayed_on_lcd=True,
            )
        return {"ok": True, "sensor": saved_row, "coach_summary": parsed.get("coach_summary", "")}
    except Exception as exc:
        return {"ok": False, "error": f"Gemini Vision error: {exc}", "image_file": saved_name}
