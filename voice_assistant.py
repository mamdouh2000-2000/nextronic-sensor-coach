#!/usr/bin/env python3
"""Optional Gemini Live voice tutor. Requires a connected microphone and speaker."""
from __future__ import annotations

import asyncio
import os
import queue
import threading
from typing import Any

VOICE_MODEL = os.getenv("GEMINI_LIVE_MODEL", "gemini-3.8-live")
API_VERSION = os.getenv("GOOGLE_GENAI_API_VERSION", "v1beta")

VOICE_PROMPT = """
You are SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM's patient electronics and coding teacher for a beginner using a Raspberry Pi Zero 2 W.
Speak in clear Egyptian Arabic by default. Keep each answer short, practical, encouraging, and step-by-step.
The learner is studying the sensor shown in the current lesson. Use only the supplied lesson context for
specific sensor identity, pins, wiring, and generated code. Never invent a pinout, voltage, ADC, or wiring.
If details are uncertain, say what is unknown and ask for a photo or a measurement before recommending wiring.
Teach one line of code at a time: explain what it does, why it is needed, and what the learner should observe.
Do not run code, claim physical hardware has been tested, or give medical/safety claims. If asked something
outside the sensor/coding lesson, briefly say you are focused on teaching this project.
Current lesson context:
""".strip()


async def _run(context: str) -> None:
    try:
        import numpy as np
        import sounddevice as sd
        from google import genai
        from google.genai import types
    except ImportError as exc:
        raise RuntimeError("Install sounddevice, numpy, and google-genai before using voice mode.") from exc

    try:
        from gemini_config import GEMINI_API_KEY
    except ImportError as exc:
        raise RuntimeError("gemini_config.py is missing.") from exc

    api_key = str(GEMINI_API_KEY).strip()
    if not api_key or api_key == "PASTE_GEMINI_API_KEY_HERE":
        raise RuntimeError("Add your Gemini API key in gemini_config.py.")

    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(api_version=API_VERSION),
    )
    CAMERA_PROMPT = """
CRITICAL CAMERA CAPABILITY:
- You ARE directly connected to the Raspberry Pi camera through the tool `capture_and_analyze_sensor`.
- NEVER say you cannot see, cannot take photos, or have no camera access.
- Whenever the user mentions there is a sensor, board, Raspberry Pi, component, or unknown hardware in front of them, or asks you to look/capture/identify it:
  1) First ask them politely in Arabic (or their language) to hold it steady for 2 seconds and confirm: e.g. "ثبّت الحساس قدام الكاميرا لمدة ثانيتين، جاهز أبدأ أصور دلوقتي؟"
  2) As soon as the user confirms (e.g. "صور", "ماشي", "جاهز", "أيوة", "yes", "capture"), IMMEDIATELY call the tool `capture_and_analyze_sensor`.
- After receiving the tool result, clearly explain the detected sensor name, what it does, its pins/wiring, and offer to explain its code.
"""
    config: dict[str, Any] = {
        "response_modalities": ["AUDIO"],
        "system_instruction": VOICE_PROMPT + "\n\n" + CAMERA_PROMPT + "\n\n" + context,
        "input_audio_transcription": {},
        "tools": [
            {
                "function_declarations": [
                    {
                        "name": "capture_and_analyze_sensor",
                        "description": "Capture a live photo from the Raspberry Pi camera and analyze/identify the electronic sensor, module, or board in front of it.",
                        "parameters": {
                            "type": "OBJECT",
                            "properties": {
                                "prog_lang": {
                                    "type": "STRING",
                                    "description": "Programming language for sample code (python or cpp). Default python."
                                }
                            }
                        }
                    }
                ]
            }
        ],
    }

    loop = asyncio.get_running_loop()
    audio_queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=30)
    stop_event = threading.Event()

    def add_chunk(chunk: bytes) -> None:
        if audio_queue.full():
            try:
                audio_queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            audio_queue.put_nowait(chunk)
        except asyncio.QueueFull:
            pass

    def mic_callback(indata, frames, time_info, status) -> None:
        if status:
            print(f"[Microphone] {status}")
        loop.call_soon_threadsafe(add_chunk, bytes(indata))

    print("\n[Voice] Connecting Gemini Live tutor...")
    print("Use headphones to avoid speaker echo. Press Ctrl+C to stop.")
    async with client.aio.live.connect(model=VOICE_MODEL, config=config) as session:
        with sd.InputStream(
            samplerate=16000,
            channels=1,
            dtype="int16",
            blocksize=1024,
            callback=mic_callback,
        ) as mic, sd.OutputStream(
            samplerate=24000,
            channels=1,
            dtype="int16",
            blocksize=2048,
        ) as speaker:
            print("[Voice] CONNECTED — speak naturally in Arabic or English.")

            async def send_audio() -> None:
                while not stop_event.is_set():
                    chunk = await audio_queue.get()
                    await session.send_realtime_input(
                        audio=types.Blob(data=chunk, mime_type="audio/pcm;rate=16000")
                    )

            async def receive_audio() -> None:
                async for response in session.receive():
                    tool_call = getattr(response, "tool_call", None)
                    if tool_call and getattr(tool_call, "function_calls", None):
                        func_responses = []
                        for fc in tool_call.function_calls:
                            if fc.name == "capture_and_analyze_sensor":
                                print("\n[Camera] Gemini requested capture! Hold steady (1.5s)...")
                                await asyncio.sleep(1.5)
                                def _do_capture(_fc=fc):
                                    from vision_sensor_ai import capture_from_pi_camera, analyze_sensor_image
                                    ok, img_bytes, info_msg = capture_from_pi_camera()
                                    if not ok or not img_bytes:
                                        return {"ok": False, "error": str(info_msg)}
                                    args = getattr(_fc, "args", None) or {}
                                    pl = args.get("prog_lang", "python") if isinstance(args, dict) else "python"
                                    return analyze_sensor_image(
                                        img_bytes,
                                        filename=info_msg,
                                        prog_lang=pl,
                                        spoken_lang="ar",
                                        source="pi_camera",
                                        mime_type="image/jpeg",
                                    )
                                res = await asyncio.to_thread(_do_capture)
                                s_name = (res.get("sensor") or {}).get("sensor_name", res.get("error", "done"))
                                print(f"[Camera] Capture & Analysis result -> ok={res.get('ok')} ({s_name})")
                                func_responses.append(
                                    types.FunctionResponse(
                                        id=fc.id,
                                        name=fc.name,
                                        response={"result": res},
                                    )
                                )
                        if func_responses:
                            await session.send_tool_response(function_responses=func_responses)
                        continue
                    server_content = getattr(response, "server_content", None)
                    if not server_content:
                        continue
                    transcription = getattr(server_content, "input_transcription", None)
                    if transcription and getattr(transcription, "text", None):
                        print(f"\n[You] {transcription.text}")
                    model_turn = getattr(server_content, "model_turn", None)
                    if model_turn:
                        for part in model_turn.parts:
                            inline = getattr(part, "inline_data", None)
                            if inline and getattr(inline, "data", None):
                                raw = inline.data
                                audio = np.frombuffer(raw, dtype=np.int16)
                                if audio.size:
                                    speaker.write(audio.reshape(-1, 1))
                    if getattr(server_content, "turn_complete", False):
                        print("\n[Coach] Ready for your next question.")

            send_task = asyncio.create_task(send_audio())
            try:
                await receive_audio()
            finally:
                stop_event.set()
                send_task.cancel()
                try:
                    await send_task
                except asyncio.CancelledError:
                    pass


def run_voice_assistant(lesson_context: str) -> None:
    try:
        asyncio.run(_run(lesson_context))
    except KeyboardInterrupt:
        print("\n[Voice] Stopped by user.")
