import json
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
LOGS_DIR = BASE_DIR / "logs"
MODELS_DIR = BASE_DIR / "models"
REPORTS_DIR = BASE_DIR / "reports"
UPLOADS_DIR = BASE_DIR / "uploads"
CAPTURES_DIR = BASE_DIR / "captures"

MODEL_PATH = MODELS_DIR / "sensor_coach_model.joblib"
FAST_FOREST_PATH = MODELS_DIR / "fast_forest.py"
META_PATH = DATA_DIR / "sensor_states_metadata.json"
DATASET_CSV_PATH = DATA_DIR / "sensor_diagnostics_dataset.csv"
STATE_JSON_PATH = DATA_DIR / "latest_state.json"
CONFIG_JSON_PATH = DATA_DIR / "coach_config.json"
RUNTIME_LOG_CSV = LOGS_DIR / "runtime_telemetry.csv"
MEMORY_DB_PATH = BASE_DIR / "sensor_coach_memory.sqlite3"
ENV_FILE = BASE_DIR / ".env"

for _d in (DATA_DIR, LOGS_DIR, MODELS_DIR, REPORTS_DIR, UPLOADS_DIR, CAPTURES_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# --- Brand Identity ---
BRAND_NAME = os.getenv("BRAND_NAME", "SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM")
APP_TITLE = "SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM Sensor & Coding Coach"
BRAND_BADGE = os.getenv("BRAND_BADGE", "NX")

# --- Hardware (I2C LCD 16x2 or 20x4 + Pi Camera) ---
I2C_BUS = 1
LCD_ADDRESSES = (0x27, 0x3F)
LCD_COLS = int(os.getenv("LCD_COLS", "16"))
LCD_ROWS = int(os.getenv("LCD_ROWS", "2"))
LCD_DEFAULT_STEP_S = 8.0  # Slow, comfortable line-by-line pace for reading code

# --- Edge ML Engine ---
LOOP_INTERVAL_S = 0.5
STATE_DEBOUNCE_TICKS = 2

# --- Audio (Tuned for Raspberry Pi Zero 2 W / Zero W + PipeWire) ---
AUDIO_IN_RATE = 16000
AUDIO_OUT_RATE = 24000
AUDIO_CHUNK_MS = 80
MIC_DEVICE = None
SPEAKER_DEVICE = None
ECHO_COOLDOWN_S = 0.55

# --- Standby Wake Words (Coding & Sensor Coach) ---
WAKE_WORDS = [
    "coding coach", "sensor coach", "nextronic", "hey coach",
    "code coach", "assistant", "teacher", "hello", "wake up",
    "كودنج كوتش", "يا كوتش", "SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM",
]
WAKE_RMS_THRESHOLD = 480
WAKE_COOLDOWN_S = 2.0

# --- Gemini Live & Vision Models ---
GEMINI_LIVE_MODELS = [
    os.getenv("GEMINI_LIVE_MODEL", "gemini-3.8-live"),
    "gemini-2.5-flash-native-audio-preview-12-2025",
    "gemini-2.5-flash-native-audio-preview-09-2025",
]
GEMINI_VISION_MODEL = os.getenv("GEMINI_VISION_MODEL", "gemini-3.5-flash-lite")
GEMINI_VOICE_NAME = os.getenv("GEMINI_VOICE_NAME", "Puck")
GOOGLE_GENAI_API_VERSION = os.getenv("GOOGLE_GENAI_API_VERSION", "v1beta")

# --- Default Educational Config ---
DEFAULT_COACH_MODE = "combined"       # combined | sensors | coding
DEFAULT_PROG_LANG = "Python"          # Python | C++ | Arduino | MicroPython
DEFAULT_SPOKEN_LANG = "Arabic (Egyptian)"
HTTP_PORT = 8080
WS_PORT = 8765

# --- Structured Programming Curriculum ---
CURRICULUM = {
    "Python": [
        {"id": "py_01", "title": "Intro & Why Python?", "level": "A1", "desc": "Goals of Python, how it runs on Raspberry Pi, print() & syntax basics."},
        {"id": "py_02", "title": "Variables & Data Types", "level": "A1", "desc": "int, float, str, bool, naming rules, and dynamic typing."},
        {"id": "py_03", "title": "Conditions (if / elif / else)", "level": "A2", "desc": "Decision logic for sensor thresholds and smart triggers."},
        {"id": "py_04", "title": "Loops (for & while)", "level": "A2", "desc": "Continuous sensor polling loops and safe sleep timing."},
        {"id": "py_05", "title": "Functions & Clean Code", "level": "B1", "desc": "Reusable helper functions, arguments, and return values."},
        {"id": "py_06", "title": "Lists, Dicts & JSON Telemetry", "level": "B1", "desc": "Structuring sensor readings into dictionaries and logs."},
        {"id": "py_07", "title": "GPIO, I2C & Sensor Interfacing", "level": "B2", "desc": "Reading DHT22, MPU6050, MAX30102 & driving LCD via smbus2/gpiozero."},
        {"id": "py_08", "title": "OOP, Error Handling & Edge AI", "level": "C1", "desc": "Classes, try/except resilience, and deploying Fast-Forest ML on Pi."},
    ],
    "C++": [
        {"id": "cpp_01", "title": "C++ Goals & Compilation", "level": "A1", "desc": "Why C++ is fast for embedded/systems, #include, main(), cout."},
        {"id": "cpp_02", "title": "Variables, Types & Constants", "level": "A1", "desc": "int, float, double, bool, const, and memory sizes."},
        {"id": "cpp_03", "title": "Control Flow & Loops", "level": "A2", "desc": "if/switch, for/while loops, and real-time state checks."},
        {"id": "cpp_04", "title": "Functions & References", "level": "B1", "desc": "Pass-by-value vs pass-by-reference and modular firmware."},
        {"id": "cpp_05", "title": "Arrays, Vectors & Buffers", "level": "B1", "desc": "Circular buffers for filtering noisy sensor streams."},
        {"id": "cpp_06", "title": "Pointers & Hardware Registers", "level": "B2", "desc": "Bitwise operations, pointers, and low-level register masks."},
        {"id": "cpp_07", "title": "Classes & Embedded Architecture", "level": "C1", "desc": "Encapsulating sensor drivers into clean C++ classes."},
    ],
    "Arduino": [
        {"id": "ard_01", "title": "setup() & loop() Lifecycle", "level": "A1", "desc": "Microcontroller startup, pinMode, and non-blocking loop design."},
        {"id": "ard_02", "title": "Digital I/O & Serial Monitor", "level": "A1", "desc": "digitalWrite, digitalRead, buttons, LEDs, and Serial.println."},
        {"id": "ard_03", "title": "Analog Read & PWM Output", "level": "A2", "desc": "Reading MQ gas/LDR sensors via ADC and driving Servos/PWM."},
        {"id": "ard_04", "title": "Timing with millis()", "level": "B1", "desc": "Replacing delay() with responsive multitasking timers."},
        {"id": "ard_05", "title": "I2C (Wire.h) & LCD/MPU", "level": "B2", "desc": "Addressing 0x27 LCDs and 0x68 IMUs on the I2C bus."},
        {"id": "ard_06", "title": "State Machines & Interrupts", "level": "C1", "desc": "Hardware interrupts and fault-tolerant sensor state machines."},
    ],
    "MicroPython": [
        {"id": "mpy_01", "title": "MicroPython on ESP32 / Pico", "level": "A1", "desc": "REPL workflow, machine module, and Pin basics."},
        {"id": "mpy_02", "title": "ADC, PWM & Timers", "level": "A2", "desc": "Sampling analog sensors and generating hardware PWM."},
        {"id": "mpy_03", "title": "I2C Bus Scanning & Drivers", "level": "B1", "desc": "machine.I2C.scan() and reading registers cleanly."},
        {"id": "mpy_04", "title": "uasyncio & Wi-Fi Telemetry", "level": "B2", "desc": "Non-blocking async sensor loops and HTTP/MQTT reporting."},
    ],
}


def load_api_key() -> str:
    if CONFIG_JSON_PATH.exists():
        try:
            saved = json.loads(CONFIG_JSON_PATH.read_text(encoding="utf-8"))
            k = str(saved.get("api_key") or "").strip()
            if k:
                return k
        except Exception:
            pass
    for env_name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        key = os.getenv(env_name, "").strip()
        if key:
            return key
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
                val = v.strip().strip('"').strip("'")
                if val:
                    return val
    return ""
