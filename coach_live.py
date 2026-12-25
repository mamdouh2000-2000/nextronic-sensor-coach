"""Main Runner for SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM Sensor & Coding Coach (Gemini Live Voice + Standby Wake + LCD + Web + Edge AI)."""
import argparse
import asyncio
import base64
import json
import queue
import select
import shutil
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime

import numpy as np

import config as cfg
import memory_store
from coach_web import SensorCoachWebPlatform
from core_engine import SensorCoachEngine

try:
    import sounddevice as sd
except Exception:
    sd = None

try:
    from google import genai
    from google.genai import types
except Exception:
    genai = types = None


def build_system_prompt(engine: SensorCoachEngine) -> str:
    return f"""
You are {cfg.APP_TITLE}, an inspiring, patient, world-class embedded systems & programming mentor running on a Raspberry Pi.
Spoken style: warm, natural, encouraging ({engine.spoken_lang} mixed smoothly with clear English engineering terms).
Active Mode: {engine.coach_mode.upper()} (sensors | coding | combined).
Active Programming Language: {engine.prog_lang}.

CORE TEACHING RULES:
1. Teach slowly and clearly so the student truly understands EVERY line of code, never rushing.
2. Whenever teaching code in {engine.prog_lang}, ALWAYS call `display_code_on_lcd` with short, clean lines (4-8 lines) so the Raspberry Pi I2C LCD and web virtual LCD show one line at a time slowly (each line stays ~8 seconds). Match this slow pace: explain one line at a time calmly and briefly so your voice stays synced with the LCD and never rushes ahead.
3. If the student says "عيد" / "repeat", call `repeat_lcd_line` and re-explain the current line simply. If they say "السطر اللي بعده" / "next", call `next_lcd_line`.
4. If the student asks about any sensor they previously scanned or learned (its pros/مميزات, cons/عيوب, pinout, or safety warnings/أخطاء شائعة), call `lookup_learned_sensor` first so your answer matches their saved catalog!
5. PROACTIVE MENTORSHIP: If the student has no specific question or sounds unsure what to do next, proactively suggest:
   - Continuing their current {engine.prog_lang} curriculum lesson, OR
   - Taking a quick interactive voice quiz on the previous lesson / learned sensors!
6. When the student completes a topic or passes a voice quiz, call `advance_curriculum` or `record_quiz_result` so their CEFR/Engineering Rank (A1 -> C1) updates live on the website.
7. If asked to pause or sleep voice, say a brief friendly goodbye and call `enter_standby_sleep`.
""".strip()


def resample_pcm16(pcm_bytes, old_rate, new_rate):
    if not pcm_bytes or old_rate == new_rate:
        return pcm_bytes
    src = np.frombuffer(pcm_bytes, dtype="<i2")
    if src.size == 0:
        return pcm_bytes
    n = max(1, round(src.size * new_rate / old_rate))
    out = np.interp(np.linspace(0, src.size - 1, n, dtype=np.float32), np.arange(src.size, dtype=np.float32), src.astype(np.float32))
    np.clip(out, -32768, 32767, out=out)
    return out.astype("<i2").tobytes()


def probe_audio_hardware(req_mic=None, req_spk=None):
    has_mic, mic_name = False, "None"
    has_spk, spk_name = False, "None"
    if shutil.which("pactl"):
        try:
            src = subprocess.run(["pactl", "get-default-source"], capture_output=True, text=True, timeout=2).stdout.strip()
            if src and not src.endswith(".monitor") and "loopback" not in src.lower():
                has_mic, mic_name = True, src
            sink = subprocess.run(["pactl", "get-default-sink"], capture_output=True, text=True, timeout=2).stdout.strip()
            if sink and "auto_null" not in sink.lower():
                has_spk, spk_name = True, sink
        except Exception:
            pass
    if (not has_mic) and sd is not None:
        i_id, i_info = choose_input_device(req_mic)
        if i_id is not None and i_info:
            has_mic, mic_name = True, i_info["name"]
    if (not has_spk) and sd is not None:
        o_id, o_info = choose_output_device(req_spk)
        if o_id is not None and o_info:
            has_spk, spk_name = True, o_info["name"]
    return has_mic, mic_name, has_spk, spk_name


def choose_input_device(requested=None):
    if sd is None:
        return None, None
    devs = sd.query_devices()
    if requested is not None:
        idx = int(requested) if str(requested).isdigit() else requested
        return idx, sd.query_devices(idx, kind="input")
    for idx, d in enumerate(devs):
        nm = d["name"].lower()
        if int(d["max_input_channels"]) > 0 and ("usb" in nm or "jieli" in nm):
            return idx, d
    for idx, d in enumerate(devs):
        if int(d["max_input_channels"]) > 0 and d["name"].strip().lower() in ("pipewire", "pulse"):
            return idx, d
    try:
        idx = sd.default.device[0]
        if idx is not None and int(idx) >= 0:
            info = sd.query_devices(int(idx))
            if int(info["max_input_channels"]) > 0 and "monitor" not in info["name"].lower():
                return int(idx), info
    except Exception:
        pass
    return None, None


def choose_output_device(requested=None):
    if sd is None:
        return None, None
    devs = sd.query_devices()
    if requested is not None:
        idx = int(requested) if str(requested).isdigit() else requested
        return idx, sd.query_devices(idx, kind="output")
    # Prioritize PipeWire/Pulse so Bluetooth headsets (oraimo/XBuds/Soundcore) work seamlessly
    for pref in ("pipewire", "pulse"):
        for idx, d in enumerate(devs):
            if int(d["max_output_channels"]) > 0 and d["name"].strip().lower() == pref:
                return idx, d
    try:
        idx = sd.default.device[1]
        if idx is not None and int(idx) >= 0:
            info = sd.query_devices(int(idx))
            if int(info["max_output_channels"]) > 0:
                return int(idx), info
    except Exception:
        pass
    return None, None


class SensorCoachLiveApp:
    def __init__(self, args):
        self.args = args
        memory_store.init_db()
        self.engine = SensorCoachEngine(enable_hardware=not args.no_hardware)
        self.web = None if args.no_web else SensorCoachWebPlatform(self, http_port=args.http_port, ws_port=args.ws_port)
        self.session_id = memory_store.start_session(mode=self.engine.coach_mode, prog_lang=self.engine.prog_lang)

        self.loop = None
        self.stop_event = asyncio.Event()
        self.prompt_queue = None
        self.voice_wake_event = None
        self.session_done_evt = None

        self.voice_mode = args.voice_mode
        self.voice_status = "STANDBY" if args.voice_mode == "wake" else ("OFF" if args.voice_mode == "off" else "INITIALIZING")
        self.mic_muted = (args.voice_mode != "live")
        self.sleep_requested = (args.voice_mode == "wake")
        self.turn_no = 0
        self.in_name = "None"
        self.out_name = "None"

    def get_public_config(self):
        return {
            "mode": self.engine.coach_mode,
            "prog_lang": self.engine.prog_lang,
            "spoken_lang": self.engine.spoken_lang,
            "has_api_key": bool(cfg.load_api_key()),
            "brand_name": cfg.BRAND_NAME,
            "voice_name": cfg.GEMINI_VOICE_NAME,
            "wake_words": cfg.WAKE_WORDS,
        }

    def update_config(self, patch: dict):
        if "mode" in patch and patch["mode"] in ("combined", "sensors", "coding"):
            self.engine.coach_mode = patch["mode"]
        if "prog_lang" in patch and patch["prog_lang"] in cfg.CURRICULUM:
            self.engine.prog_lang = str(patch["prog_lang"])
        if "spoken_lang" in patch and patch["spoken_lang"]:
            self.engine.spoken_lang = str(patch["spoken_lang"])
        if "api_key" in patch and str(patch["api_key"]).strip() and str(patch["api_key"]).strip() != "********":
            saved = {}
            if cfg.CONFIG_JSON_PATH.exists():
                try: saved = json.loads(cfg.CONFIG_JSON_PATH.read_text(encoding="utf-8"))
                except Exception: pass
            saved["api_key"] = str(patch["api_key"]).strip()
            cfg.CONFIG_JSON_PATH.write_text(json.dumps(saved, indent=2), encoding="utf-8")
            if not self.sleep_requested and self.voice_wake_event:
                self.loop.call_soon_threadsafe(self.voice_wake_event.set)
        return self.get_public_config()

    def get_voice_status(self):
        return {
            "mode": self.voice_mode,
            "status": self.voice_status,
            "mic_muted": self.mic_muted,
            "anti_echo": bool(self.args.anti_echo),
            "mic_name": self.in_name,
            "speaker_name": self.out_name,
            "wake_words": cfg.WAKE_WORDS[:6],
            "session_id": self.session_id,
        }

    def send_web_prompt(self, text: str):
        self.turn_no += 1
        memory_store.save_turn(self.session_id, self.turn_no, text, "", prog_lang=self.engine.prog_lang, mode=self.engine.coach_mode)
        if self.web:
            self.web.broadcast_threadsafe({"type": "transcript", "role": "user", "text": text, "timestamp": datetime.now().strftime("%H:%M:%S")})
        if self.loop and self.prompt_queue:
            self.loop.call_soon_threadsafe(self.prompt_queue.put_nowait, ("USER_TEXT", text))
        if self.loop and self.voice_wake_event:
            self.sleep_requested = False
            self.loop.call_soon_threadsafe(self.voice_wake_event.set)

    def request_voice_wake(self):
        self.sleep_requested = False
        self.mic_muted = False
        if self.voice_mode == "off":
            self.voice_mode = "wake"
        if self.loop and self.voice_wake_event:
            self.loop.call_soon_threadsafe(self.voice_wake_event.set)
        if self.web:
            self.web.broadcast_threadsafe({"type": "voice_status", "voice": self.get_voice_status()})

    def request_voice_sleep(self):
        self.sleep_requested = True
        self.mic_muted = True
        if self.loop and self.session_done_evt:
            self.loop.call_soon_threadsafe(self.session_done_evt.set)
        if self.web:
            self.web.broadcast_threadsafe({"type": "voice_status", "voice": self.get_voice_status()})

    def toggle_mic_mute(self):
        self.mic_muted = not self.mic_muted
        if not self.mic_muted:
            self.sleep_requested = False
            if self.loop and self.voice_wake_event:
                self.loop.call_soon_threadsafe(self.voice_wake_event.set)
        if self.web:
            self.web.broadcast_threadsafe({"type": "voice_status", "voice": self.get_voice_status()})
        return self.mic_muted

    async def _audio_monitor_loop(self):
        first = True
        while not self.stop_event.is_set():
            hm, mn, hs, sn = probe_audio_hardware(self.args.mic, self.args.speaker)
            self.engine.mic_online, self.engine.mic_name = hm, mn
            self.engine.speaker_online, self.engine.speaker_name = hs, sn
            self.in_name, self.out_name = mn, sn
            if first:
                print(f"[AUDIO] Mic={'OK' if hm else 'OFF'} ({mn}) | Speaker={'OK' if hs else 'OFF'} ({sn})", flush=True)
                first = False
            await asyncio.sleep(4.0)

    async def _standby_energy_listener(self):
        """Lightweight zero-quota local sound/wake listener when in STANDBY mode (wakes on clear voice call or web button)."""
        if sd is None:
            await self.voice_wake_event.wait()
            return
        in_id, in_info = choose_input_device(self.args.mic)
        if in_id is None:
            await self.voice_wake_event.wait()
            return
        in_rate = int(in_info["default_samplerate"]) if in_info else cfg.AUDIO_IN_RATE
        hit_frames = 0

        def _wake_cb(indata, frames, ti, st):
            nonlocal hit_frames
            if not self.sleep_requested or self.voice_wake_event.is_set():
                return
            rms = float(np.sqrt(np.mean(indata.astype(np.float32) ** 2)))
            if rms >= cfg.WAKE_RMS_THRESHOLD:
                hit_frames += 1
                if hit_frames >= 6:  # ~0.5s sustained voice call wakes coach
                    self.sleep_requested = False
                    self.mic_muted = False
                    self.loop.call_soon_threadsafe(self.voice_wake_event.set)
            else:
                hit_frames = max(0, hit_frames - 1)

        s = None
        try:
            s = sd.InputStream(device=in_id, samplerate=in_rate, channels=1, dtype="int16", blocksize=max(1, round(in_rate * 0.08)), callback=_wake_cb)
            s.start()
            await self.voice_wake_event.wait()
        except Exception:
            await self.voice_wake_event.wait()
        finally:
            if s:
                try: s.stop(); s.close()
                except Exception: pass

    async def _voice_orchestrator(self):
        if self.args.voice_mode == "off":
            self.voice_status = "OFF"
            return

        while not self.stop_event.is_set():
            api_key = cfg.load_api_key()
            if not api_key or genai is None:
                self.voice_status = "WAITING_API_KEY"
                if self.web:
                    self.web.broadcast_threadsafe({"type": "voice_status", "voice": self.get_voice_status()})
                await asyncio.sleep(3.0)
                continue

            if self.sleep_requested:
                self.voice_status = "STANDBY"
                self.engine.lcd.set_text("COACH STANDBY", "Say Coding Coach")
                if self.web:
                    self.web.broadcast_threadsafe({"type": "voice_status", "voice": self.get_voice_status()})
                self.voice_wake_event.clear()
                await self._standby_energy_listener()
                if self.stop_event.is_set():
                    break

            await self._run_live_session(api_key)
            if not self.sleep_requested and not self.stop_event.is_set():
                await asyncio.sleep(3.0)

    async def _run_live_session(self, api_key: str):
        in_id, in_info = choose_input_device(self.args.mic)
        out_id, out_info = choose_output_device(self.args.speaker)
        in_rate = int(in_info["default_samplerate"]) if in_info else cfg.AUDIO_IN_RATE

        client = genai.Client(api_key=api_key, http_options={"api_version": cfg.GOOGLE_GENAI_API_VERSION})
        prior_ctx = memory_store.build_memory_context(prog_lang=self.engine.prog_lang)

        tools = [
            types.Tool(function_declarations=[
                types.FunctionDeclaration(name="get_coach_status", description="Get active mode, programming language, current curriculum lesson, rank (A1..C1), LCD text, and live AI sensor classifier status.", parameters=types.Schema(type="OBJECT", properties={})),
                types.FunctionDeclaration(name="display_code_on_lcd", description="Display a short code lesson slowly line-by-line on the physical I2C LCD and web virtual LCD, logging it under the active programming language.", parameters=types.Schema(type="OBJECT", properties={"code": types.Schema(type="STRING"), "prog_lang": types.Schema(type="STRING"), "title": types.Schema(type="STRING")}, required=["code"])),
                types.FunctionDeclaration(name="repeat_lcd_line", description="Repeat the current line of code on the LCD when the student asks to repeat.", parameters=types.Schema(type="OBJECT", properties={})),
                types.FunctionDeclaration(name="next_lcd_line", description="Advance to the next line of code on the LCD.", parameters=types.Schema(type="OBJECT", properties={})),
                types.FunctionDeclaration(name="lookup_learned_sensor", description="Look up any previously scanned or learned sensor (pros, cons, pinout, safety warnings, sample code).", parameters=types.Schema(type="OBJECT", properties={"query": types.Schema(type="STRING")})),
                types.FunctionDeclaration(name="advance_curriculum", description="Mark a curriculum lesson as completed or in_progress to update student rank (A1..C1).", parameters=types.Schema(type="OBJECT", properties={"lesson_id": types.Schema(type="STRING"), "status": types.Schema(type="STRING")}, required=["lesson_id", "status"])),
                types.FunctionDeclaration(name="record_quiz_result", description="Record a voice quiz question and whether the student answered correctly.", parameters=types.Schema(type="OBJECT", properties={"topic": types.Schema(type="STRING"), "question": types.Schema(type="STRING"), "user_answer": types.Schema(type="STRING"), "correct": types.Schema(type="BOOLEAN"), "feedback": types.Schema(type="STRING")}, required=["topic", "question", "correct"])),
                types.FunctionDeclaration(name="simulate_sensor_state", description="Simulate one of the 8 sensor/fault states (0..7) on the dashboard & LCD.", parameters=types.Schema(type="OBJECT", properties={"state": types.Schema(type="INTEGER")}, required=["state"])),
                types.FunctionDeclaration(name="stop_simulation", description="Stop simulation and return to live diagnostics.", parameters=types.Schema(type="OBJECT", properties={})),
                types.FunctionDeclaration(name="capture_and_analyze_sensor", description="Capture a live photo from the Raspberry Pi camera and identify the electronic sensor, module, or board in front of it.", parameters=types.Schema(type="OBJECT", properties={"prog_lang": types.Schema(type="STRING")})),
                types.FunctionDeclaration(name="enter_standby_sleep", description="Put the voice coach into standby sleep mode.", parameters=types.Schema(type="OBJECT", properties={})),
            ])
        ]

        live_cfg = {
            "response_modalities": ["AUDIO"],
            "input_audio_transcription": {},
            "output_audio_transcription": {},
            "speech_config": {"voice_config": {"prebuilt_voice_config": {"voice_name": cfg.GEMINI_VOICE_NAME}}},
            "system_instruction": build_system_prompt(self.engine) + "\n\n" + """
CRITICAL CAMERA & VISION RULES:
- You ARE directly connected to the Raspberry Pi camera via the tool `capture_and_analyze_sensor`.
- NEVER say you cannot see, cannot take photos, or have no camera access.
- NEVER assume the component in front of the user is DHT22 from default telemetry! Always use the camera tool to see the real component.
- When the user mentions a sensor, board, LCD, Raspberry Pi, or unknown component in front of them, or asks you to look/capture/identify it:
  1) First ask them politely in Arabic (or their language) to hold it steady for 2 seconds and confirm: e.g. "ثبّت القطعة قدام الكاميرا لمدة ثانيتين، جاهز أبدأ أصور دلوقتي؟"
  2) As soon as the user confirms (e.g. "صور", "ماشي", "جاهز", "أيوة", "yes", "capture"), IMMEDIATELY call `capture_and_analyze_sensor`.
- After getting the tool result, clearly announce the exact detected sensor/module name, explain what it does and its wiring, and offer to explain the code displayed on the LCD.
""" + "\n\n" + prior_ctx,
            "tools": tools,
        }

        for model_name in cfg.GEMINI_LIVE_MODELS:
            try:
                self.voice_status = "CONNECTING"
                async with client.aio.live.connect(model=model_name, config=live_cfg) as session:
                    self.voice_status = "LIVE"
                    if self.web:
                        self.web.broadcast_threadsafe({"type": "voice_status", "voice": self.get_voice_status()})
                    print(f"[VOICE] Gemini Live connected ({model_name}) | Mic={self.in_name} | Spk={out_info['name'] if out_info else 'None'} | Muted={self.mic_muted}", flush=True)
                    done_evt = asyncio.Event()
                    self.session_done_evt = done_evt
                    mic_q = asyncio.Queue(maxsize=120)
                    spk_q = queue.Queue(maxsize=260)
                    flush_spk = threading.Event()
                    spk_state = {"audio": None, "pos": 0, "last_play": 0.0}

                    # Safe drop-oldest callback for Pi Zero 2 W / Zero W
                    def mic_cb(indata, frames, ti, st):
                        if self.mic_muted or self.loop is None or self.loop.is_closed():
                            return
                        if self.args.anti_echo and ((time.monotonic() - spk_state["last_play"]) < cfg.ECHO_COOLDOWN_S or not spk_q.empty()):
                            return
                        raw = indata[:, 0].copy().astype("<i2", copy=False).tobytes()
                        def _push():
                            if mic_q.full():
                                try: mic_q.get_nowait()
                                except Exception: pass
                            try: mic_q.put_nowait(raw)
                            except Exception: pass
                        try: self.loop.call_soon_threadsafe(_push)
                        except Exception: pass

                    def spk_cb(outdata, frames, ti, st):
                        outdata.fill(0); out = outdata[:, 0]; wr = 0
                        if flush_spk.is_set():
                            spk_state["audio"] = None; spk_state["pos"] = 0
                            while not spk_q.empty():
                                try: spk_q.get_nowait()
                                except queue.Empty: break
                            flush_spk.clear()
                        while wr < frames:
                            cur = spk_state["audio"]; pos = spk_state["pos"]
                            if cur is None or pos >= len(cur):
                                try: cur = spk_q.get_nowait()
                                except queue.Empty: break
                                spk_state["audio"] = cur; spk_state["pos"] = 0; pos = 0
                            c = min(frames - wr, len(cur) - pos)
                            out[wr:wr + c] = cur[pos:pos + c]; wr += c; spk_state["pos"] += c
                            spk_state["last_play"] = time.monotonic()

                    async def send_mic():
                        while not done_evt.is_set():
                            try: raw = await asyncio.wait_for(mic_q.get(), timeout=0.25)
                            except asyncio.TimeoutError: continue
                            pcm = resample_pcm16(raw, in_rate, cfg.AUDIO_IN_RATE)
                            try:
                                await session.send_realtime_input(audio=types.Blob(data=pcm, mime_type="audio/pcm;rate=16000"))
                            except Exception:
                                done_evt.set(); break

                    async def send_prompts():
                        while not done_evt.is_set():
                            try: _, txt = await asyncio.wait_for(self.prompt_queue.get(), timeout=0.35)
                            except asyncio.TimeoutError: continue
                            try: await session.send_realtime_input(text=txt)
                            except Exception: done_evt.set(); break

                    async def recv_loop():
                        try:
                            while not done_evt.is_set():
                                u_buf, a_buf = [], []
                                async for resp in session.receive():
                                    sc = getattr(resp, "server_content", None)
                                    if sc:
                                        if getattr(sc, "interrupted", False):
                                            flush_spk.set()
                                        it = getattr(sc, "input_transcription", None)
                                        if it and getattr(it, "text", None):
                                            u_buf.append(it.text.strip())
                                            if self.web:
                                                await self.web.broadcast({"type": "transcript", "role": "user", "text": it.text.strip(), "timestamp": datetime.now().strftime("%H:%M:%S")})
                                        ot = getattr(sc, "output_transcription", None)
                                        if ot and getattr(ot, "text", None):
                                            a_buf.append(ot.text.strip())
                                            if self.web:
                                                await self.web.broadcast({"type": "transcript", "role": "assistant", "text": ot.text.strip(), "timestamp": datetime.now().strftime("%H:%M:%S")})
                                        mt = getattr(sc, "model_turn", None)
                                        if mt:
                                            for pt in mt.parts:
                                                inl = getattr(pt, "inline_data", None)
                                                if inl and getattr(inl, "data", None):
                                                    ab = base64.b64decode(inl.data) if isinstance(inl.data, str) else inl.data
                                                    ab = ab[:len(ab) - (len(ab) % 2)]
                                                    if ab:
                                                        try: spk_q.put_nowait(np.frombuffer(ab, dtype="<i2").copy())
                                                        except queue.Full: pass
                                        if getattr(sc, "turn_complete", False):
                                            self.turn_no += 1
                                            memory_store.save_turn(self.session_id, self.turn_no, " ".join(u_buf), " ".join(a_buf), prog_lang=self.engine.prog_lang, mode=self.engine.coach_mode)
                                            if self.web:
                                                await self.web.broadcast({"type": "memory_update", "memory": memory_store.get_full_dashboard_state()})
                                            break
                                    tc = getattr(resp, "tool_call", None)
                                    if tc and getattr(tc, "function_calls", None):
                                        res_list = []
                                        for fc in tc.function_calls:
                                            fa = fc.args or {}
                                            if fc.name == "get_coach_status":
                                                r_d = {"telemetry": self.engine.get_snapshot(), "curriculum": memory_store.get_curriculum_summary()}
                                            elif fc.name == "display_code_on_lcd":
                                                pl = str(fa.get("prog_lang") or self.engine.prog_lang)
                                                ttl = str(fa.get("title") or "Coach Lesson")
                                                cd = str(fa.get("code") or "")
                                                st = self.engine.lcd.load_code_lesson(cd, prog_lang=pl, title=ttl, auto_play=True)
                                                memory_store.log_code_snippet(cd, prog_lang=pl, mode=self.engine.coach_mode, lesson_title=ttl, session_id=self.session_id, displayed_on_lcd=True)
                                                if self.web:
                                                    await self.web.broadcast({"type": "lcd_update", "lcd": st})
                                                    await self.web.broadcast({"type": "memory_update", "memory": memory_store.get_full_dashboard_state()})
                                                r_d = {"ok": True, "lcd": st}
                                            elif fc.name == "repeat_lcd_line":
                                                st = self.engine.lcd.repeat_line()
                                                if self.web: await self.web.broadcast({"type": "lcd_update", "lcd": st})
                                                r_d = {"ok": True, "lcd": st}
                                            elif fc.name == "next_lcd_line":
                                                st = self.engine.lcd.next_line()
                                                if self.web: await self.web.broadcast({"type": "lcd_update", "lcd": st})
                                                r_d = {"ok": True, "lcd": st}
                                            elif fc.name == "lookup_learned_sensor":
                                                r_d = {"sensors": memory_store.lookup_sensor(str(fa.get("query") or ""))}
                                            elif fc.name == "advance_curriculum":
                                                r_d = memory_store.update_lesson_status(str(fa.get("lesson_id") or ""), str(fa.get("status") or "completed"))
                                                if self.web: await self.web.broadcast({"type": "memory_update", "memory": memory_store.get_full_dashboard_state()})
                                            elif fc.name == "record_quiz_result":
                                                qid = memory_store.record_quiz(self.engine.prog_lang, str(fa.get("topic") or "Quiz"), str(fa.get("question") or ""), str(fa.get("user_answer") or ""), bool(fa.get("correct", True)), str(fa.get("feedback") or ""))
                                                if self.web: await self.web.broadcast({"type": "memory_update", "memory": memory_store.get_full_dashboard_state()})
                                                r_d = {"ok": True, "quiz_id": qid}
                                            elif fc.name == "simulate_sensor_state":
                                                r_d = self.engine.start_simulation(fa.get("state", 0))
                                            elif fc.name == "stop_simulation":
                                                r_d = self.engine.stop_simulation()
                                            elif fc.name == "capture_and_analyze_sensor":
                                                print("\n[CAMERA] Gemini requested live capture! Hold steady (1.5s)...", flush=True)
                                                await asyncio.sleep(1.5)
                                                def _do_pi_capture(_fa=fa):
                                                    from vision_sensor_ai import capture_from_pi_camera, analyze_sensor_image
                                                    ok, img_bytes, info_msg = capture_from_pi_camera()
                                                    if not ok or not img_bytes:
                                                        return {"ok": False, "error": str(info_msg)}
                                                    pl = str(_fa.get("prog_lang") or self.engine.prog_lang)
                                                    return analyze_sensor_image(
                                                        img_bytes, filename=info_msg, prog_lang=pl,
                                                        spoken_lang=self.engine.spoken_lang, source="pi_camera",
                                                        mime_type="image/jpeg", session_id=self.session_id,
                                                    )
                                                r_d = await asyncio.to_thread(_do_pi_capture)
                                                if r_d.get("ok") and r_d.get("sensor"):
                                                    sen = r_d["sensor"]
                                                    print(f"[CAMERA] Detected -> {sen.get('sensor_name')}", flush=True)
                                                    if sen.get("sample_code"):
                                                        st = self.engine.lcd.load_code_lesson(sen["sample_code"], prog_lang=sen.get("sample_lang", self.engine.prog_lang), title=sen["sensor_name"], auto_play=True)
                                                        if self.web:
                                                            await self.web.broadcast({"type": "lcd_update", "lcd": st})
                                                    if self.web:
                                                        await self.web.broadcast({"type": "memory_update", "memory": memory_store.get_full_dashboard_state()})
                                                else:
                                                    print(f"[CAMERA] Capture/Vision error -> {r_d.get('error')}", flush=True)
                                            elif fc.name == "enter_standby_sleep":
                                                self.sleep_requested = True; self.mic_muted = True; done_evt.set(); r_d = {"ok": True}
                                            else:
                                                r_d = {"ok": False}
                                            res_list.append(types.FunctionResponse(id=fc.id, name=fc.name, response=r_d))
                                        await session.send_tool_response(function_responses=res_list)
                        except asyncio.CancelledError:
                            raise
                        except Exception as exc:
                            print(f"[VOICE INFO] Live socket closed ({exc}); will reconnect.", flush=True)
                            done_evt.set()

                    in_s = out_s = None
                    tasks = [asyncio.create_task(send_prompts()), asyncio.create_task(recv_loop())]
                    try:
                        if sd is not None and out_id is not None:
                            out_s = sd.OutputStream(device=out_id, samplerate=cfg.AUDIO_OUT_RATE, channels=1, dtype="int16", blocksize=960, callback=spk_cb)
                            out_s.start()
                        if sd is not None and in_id is not None:
                            in_s = sd.InputStream(device=in_id, samplerate=in_rate, channels=1, dtype="int16", blocksize=max(1, round(in_rate * (cfg.AUDIO_CHUNK_MS / 1000.0))), callback=mic_cb)
                            in_s.start()
                            tasks.append(asyncio.create_task(send_mic()))
                        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                        done_evt.set()
                        for t in done:
                            try: t.result()
                            except Exception: pass
                        for t in pending: t.cancel()
                        await asyncio.gather(*pending, return_exceptions=True)
                    finally:
                        for s in (in_s, out_s):
                            if s:
                                try: s.stop(); s.close()
                                except Exception: pass
                    self.session_done_evt = None
                    try: client.close()
                    except Exception: pass
                    return
            except Exception as exc:
                print(f"[VOICE WARN] {model_name}: {exc}", flush=True)
        try: client.close()
        except Exception: pass

    def _start_cli(self):
        def reader():
            while not self.stop_event.is_set():
                try: r, _, _ = select.select([sys.stdin], [], [], 0.3)
                except Exception: break
                if not r: continue
                line = sys.stdin.readline().strip()
                if not line: continue
                parts = line.split(maxsplit=1)
                v, arg = parts[0].lower(), (parts[1] if len(parts) > 1 else "")
                if v in ("quit", "exit"):
                    self.loop.call_soon_threadsafe(self.stop_event.set); break
                elif v == "status": print(json.dumps(self.engine.get_snapshot(), indent=2), flush=True)
                elif v == "sim": print(json.dumps(self.engine.start_simulation(arg or 0, 60), indent=2), flush=True)
                elif v == "stop": print(json.dumps(self.engine.stop_simulation(), indent=2), flush=True)
                elif v == "wake": self.request_voice_wake()
                elif v == "sleep": self.request_voice_sleep()
                elif v == "ask" and arg: self.send_web_prompt(arg)
        threading.Thread(target=reader, name="CLI", daemon=True).start()

    async def run(self):
        self.loop = asyncio.get_running_loop()
        self.prompt_queue = asyncio.Queue()
        self.voice_wake_event = asyncio.Event()
        self.engine.lcd.on_change = lambda st: self.web.broadcast_threadsafe({"type": "lcd_update", "lcd": st}) if self.web else None
        self.engine.start()
        if self.web:
            self.web.start_http()
        self._start_cli()

        bg = [
            asyncio.create_task(self._audio_monitor_loop()),
            asyncio.create_task(self._voice_orchestrator()),
        ]
        if self.web:
            bg.append(asyncio.create_task(self.web.run_ws_and_broadcaster(self.stop_event)))
        try:
            await self.stop_event.wait()
        finally:
            for t in bg: t.cancel()
            await asyncio.gather(*bg, return_exceptions=True)
            if self.web: self.web.stop_http()
            self.engine.stop()
            memory_store.finish_session(self.session_id)


def main():
    p = argparse.ArgumentParser(description=f"{cfg.APP_TITLE} — Edge AI + Gemini Live + Vision + LCD")
    p.add_argument("--voice-mode", choices=["live", "wake", "off"], default="live",
                   help="live=Real-time Gemini Live voice immediately (default), wake=Standby wake-word mode, off=No voice")
    p.add_argument("--anti-echo", action="store_true", help="Mute mic while speaker plays")
    p.add_argument("--mic", default=cfg.MIC_DEVICE)
    p.add_argument("--speaker", default=cfg.SPEAKER_DEVICE)
    p.add_argument("--no-hardware", action="store_true", help="Disable physical I2C probing (use virtual LCD)")
    p.add_argument("--no-web", action="store_true")
    p.add_argument("--http-port", type=int, default=cfg.HTTP_PORT)
    p.add_argument("--ws-port", type=int, default=cfg.WS_PORT)
    args = p.parse_args()

    app = SensorCoachLiveApp(args)
    def _sig(s, f):
        if app.loop: app.loop.call_soon_threadsafe(app.stop_event.set)
    signal.signal(signal.SIGINT, _sig)
    signal.signal(signal.SIGTERM, _sig)
    asyncio.run(app.run())



def _push_tunnel_to_github(url: str):
    import base64, json, os, urllib.request
    from pathlib import Path
    repo = os.getenv("GITHUB_REPO", "").strip()
    token = os.getenv("GITHUB_TOKEN", "").strip()
    if (not repo or not token) and Path(".env").exists():
        for line in Path(".env").read_text(encoding="utf-8").splitlines():
            if line.startswith("GITHUB_REPO="): repo = line.split("=",1)[1].strip().strip('"')
            elif line.startswith("GITHUB_TOKEN="): token = line.split("=",1)[1].strip().strip('"')
    if not repo or not token:
        return
    try:
        api = f"https://api.github.com/repos/{repo}/contents/tunnel.json"
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "User-Agent": "nextronic-pi", "Content-Type": "application/json"}
        sha = None
        try:
            with urllib.request.urlopen(urllib.request.Request(api, headers=headers), timeout=8) as r:
                sha = json.loads(r.read().decode()).get("sha")
        except Exception:
            pass
        body = {"message": "Auto-update Pi tunnel URL", "content": base64.b64encode(json.dumps({"url": url}).encode()).decode()}
        if sha: body["sha"] = sha
        req = urllib.request.Request(api, data=json.dumps(body).encode(), headers=headers, method="PUT")
        with urllib.request.urlopen(req, timeout=10):
            print(f"[GITHUB] Live URL -> https://{repo.split('/')[0]}.github.io/{repo.split('/')[1]}/", flush=True)
    except Exception as exc:
        print(f"[GITHUB WARN] {exc}", flush=True)

def _auto_start_cloudflare(port: int = 8080):
    import atexit, re, shutil, subprocess, threading
    if not shutil.which("cloudflared"):
        return
    try:
        proc = subprocess.Popen(
            ["cloudflared", "tunnel", "--protocol", "http2", "--url", f"http://localhost:{port}"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
        )
        atexit.register(lambda: proc.terminate() if proc.poll() is None else None)
        def _watch():
            for line in proc.stdout:
                m = re.search(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com", line)
                if m:
                    print(f"\n[CLOUD] Public HTTPS Dashboard: {m.group(0)}\n", flush=True)
                    _push_tunnel_to_github(m.group(0))
                    break
        threading.Thread(target=_watch, daemon=True).start()
    except Exception:
        pass

if __name__ == "__main__":
    _auto_start_cloudflare(8080)
    main()
