"""Local SQLite WAL storage for SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM Sensor & Coding Coach.

Stores:
- Conversation sessions & transcripts (persistent voice + chat memory)
- Learned sensors catalog (name, category, pinout, pros, cons, warnings/pitfalls, starter code, image)
- Multi-language programming curriculum progress & CEFR/Engineering mastery rank (A1..C1)
- Code snippets taught/displayed on LCD (tagged with programming language & lesson!)
- Quizzes & practice assessments
- Telemetry snapshots for reporting
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

import config as cfg

DB_PATH = cfg.MEMORY_DB_PATH


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=20)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


@contextmanager
def db_connection() -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init_db() -> None:
    with db_connection() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY,
                started_at TEXT NOT NULL,
                ended_at TEXT,
                mode TEXT NOT NULL DEFAULT 'combined',
                prog_lang TEXT NOT NULL DEFAULT 'Python',
                summary TEXT NOT NULL DEFAULT '',
                turn_count INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL REFERENCES sessions(session_id),
                created_at TEXT NOT NULL,
                turn_no INTEGER NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                prog_lang TEXT NOT NULL DEFAULT 'Python',
                mode TEXT NOT NULL DEFAULT 'combined',
                content TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id);

            CREATE TABLE IF NOT EXISTS learned_sensors (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sensor_name TEXT NOT NULL COLLATE NOCASE UNIQUE,
                category TEXT NOT NULL DEFAULT 'Sensor',
                protocol TEXT NOT NULL DEFAULT 'GPIO / I2C',
                voltage TEXT NOT NULL DEFAULT '3.3V - 5V',
                pinout TEXT NOT NULL DEFAULT '',
                working_principle TEXT NOT NULL DEFAULT '',
                pros TEXT NOT NULL DEFAULT '',
                cons TEXT NOT NULL DEFAULT '',
                warnings TEXT NOT NULL DEFAULT '',
                sample_code TEXT NOT NULL DEFAULT '',
                sample_lang TEXT NOT NULL DEFAULT 'Python',
                source TEXT NOT NULL DEFAULT 'vision',
                image_file TEXT NOT NULL DEFAULT '',
                times_studied INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS curriculum_progress (
                lesson_id TEXT PRIMARY KEY,
                prog_lang TEXT NOT NULL,
                title TEXT NOT NULL,
                level TEXT NOT NULL DEFAULT 'A1',
                status TEXT NOT NULL DEFAULT 'not_started' CHECK(status IN ('not_started', 'in_progress', 'completed')),
                score_pct REAL NOT NULL DEFAULT 0,
                notes TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS code_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT,
                created_at TEXT NOT NULL,
                prog_lang TEXT NOT NULL DEFAULT 'Python',
                mode TEXT NOT NULL DEFAULT 'combined',
                lesson_title TEXT NOT NULL DEFAULT '',
                sensor_name TEXT NOT NULL DEFAULT '',
                code_text TEXT NOT NULL,
                explanation TEXT NOT NULL DEFAULT '',
                displayed_on_lcd INTEGER NOT NULL DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS quiz_attempts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                prog_lang TEXT NOT NULL DEFAULT 'Python',
                topic TEXT NOT NULL,
                question TEXT NOT NULL,
                user_answer TEXT NOT NULL DEFAULT '',
                correct INTEGER NOT NULL DEFAULT 1,
                feedback TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category TEXT NOT NULL DEFAULT 'general',
                content TEXT NOT NULL,
                importance INTEGER NOT NULL DEFAULT 3,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(category, content)
            );

            CREATE TABLE IF NOT EXISTS telemetry_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT,
                created_at TEXT NOT NULL,
                state_id INTEGER DEFAULT 0,
                state_name TEXT DEFAULT 'DHT22_TEMP_HUMIDITY',
                confidence REAL DEFAULT 1.0,
                inference_ms REAL DEFAULT 0.1,
                voltage_v REAL DEFAULT 3.3,
                current_ma REAL DEFAULT 2.0,
                signal_freq_hz REAL DEFAULT 1.0,
                noise_rms_mv REAL DEFAULT 8.0,
                snr_db REAL DEFAULT 42.0,
                lcd_line1 TEXT DEFAULT '',
                lcd_line2 TEXT DEFAULT ''
            );
            """
        )

        # Seed curriculum rows if missing (never overwrites user progress)
        stamp = now_iso()
        for lang, lessons in cfg.CURRICULUM.items():
            for idx, les in enumerate(lessons):
                default_status = "in_progress" if idx == 0 else "not_started"
                conn.execute(
                    """INSERT OR IGNORE INTO curriculum_progress(
                        lesson_id, prog_lang, title, level, status, score_pct, notes, updated_at
                       ) VALUES (?, ?, ?, ?, ?, 0, ?, ?)""",
                    (les["id"], lang, les["title"], les["level"], default_status, les["desc"], stamp),
                )

        # Seed 3 foundational starter sensors so catalog is helpful from day 1
        starter_sensors = [
            (
                "DHT22 (AM2302)", "Environmental", "1-Wire Digital", "3.3V - 5V",
                "Pin 1: VCC (3.3V) | Pin 2: DATA (GPIO4 + 10k pull-up) | Pin 3: NC | Pin 4: GND",
                "Measures ambient temperature (-40 to 80 C) and relative humidity (0-100%) using a capacitive humidity element and thermistor.",
                "High accuracy (±0.5 C, ±2% RH); wide range; digital output needs no ADC; cheap and widely supported.",
                "Slow sampling rate (max 0.5 Hz / once every 2 seconds); sensitive to long unshielded wires.",
                "NEVER reverse VCC and GND (burns chip instantly). Always use a 4.7k-10k pull-up resistor on DATA if using raw 4-pin module; polling faster than 2s returns read errors.",
                "import adafruit_dht, board, time\ndht = adafruit_dht.DHT22(board.D4)\nwhile True:\n    temp = dht.temperature\n    hum = dht.humidity\n    print(f'T={temp}C H={hum}%')\n    time.sleep(2.0)",
                "Python", "starter",
            ),
            (
                "HC-SR04 Ultrasonic", "Distance / Ranging", "Digital Trigger/Echo", "5V (Echo needs divider!)",
                "VCC: 5V | TRIG: GPIO23 | ECHO: GPIO24 via 1k/2k voltage divider | GND: GND",
                "Sends an 8-cycle 40 kHz ultrasonic burst on TRIG and measures the echo travel time to calculate distance = (t * 34300) / 2 cm.",
                "Non-contact measurement (2cm-400cm); unaffected by lighting/color; very low cost.",
                "Soft fabric/angled surfaces absorb or deflect sound; temperature affects speed of sound slightly.",
                "CRITICAL Pi Warning: ECHO outputs 5V! Connecting ECHO directly to Raspberry Pi 3.3V GPIO can permanently damage the GPIO pin. Always use a 1kΩ + 2kΩ voltage divider.",
                "from gpiozero import DistanceSensor\nfrom time import sleep\nsensor = DistanceSensor(echo=24, trigger=23)\nwhile True:\n    dist_cm = sensor.distance * 100\n    print(f'Distance: {dist_cm:.1f} cm')\n    sleep(0.5)",
                "Python", "starter",
            ),
            (
                "MPU6050 / MPU6500 IMU", "Motion / Kinematics", "I2C (0x68 / 0x69)", "3.3V - 5V (3.3V I2C)",
                "VCC: 3.3V | GND: GND | SCL: GPIO3 (Pin 5) | SDA: GPIO2 (Pin 3) | AD0: GND=0x68 / 3.3V=0x69",
                "6-axis MEMS sensor combining a 3-axis accelerometer and 3-axis gyroscope with an internal 16-bit ADC over I2C.",
                "High sample rate; compact; supports two devices on one I2C bus via AD0 pin; ideal for gestures and robotics.",
                "Gyroscope drifts slowly over time without calibration; sensitive to mechanical vibrations.",
                "Keep hands/board stationary for 2 seconds at boot to calibrate gyro bias. Never tie AD0 floating — connect to GND (0x68) or 3.3V (0x69) to avoid random address drops.",
                "from smbus2 import SMBus\nbus = SMBus(1)\nbus.write_byte_data(0x68, 0x6B, 0x01)\nwho = bus.read_byte_data(0x68, 0x75)\nprint('MPU WHO_AM_I:', hex(who))",
                "Python", "starter",
            ),
        ]
        for s in starter_sensors:
            conn.execute(
                """INSERT OR IGNORE INTO learned_sensors(
                    sensor_name, category, protocol, voltage, pinout, working_principle,
                    pros, cons, warnings, sample_code, sample_lang, source, created_at, updated_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (*s, stamp, stamp),
            )

        starter_mems = [
            ("coach_role", "SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM Sensor & Coding Coach teaches Python, C++, Arduino, and MicroPython step by step, displaying code slowly line-by-line on the I2C LCD and recognizing real sensors via Gemini Vision.", 5),
            ("pedagogy", "Always teach slowly, explain every line of code clearly, offer to repeat lines on the LCD, and proactively suggest continuing the last lesson or taking a voice quiz.", 5),
        ]
        for cat, cont, imp in starter_mems:
            conn.execute(
                "INSERT OR IGNORE INTO memories(category, content, importance, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (cat, cont, imp, stamp, stamp),
            )


def start_session(mode: str = "combined", prog_lang: str = "Python") -> str:
    init_db()
    sid = uuid.uuid4().hex[:12]
    with db_connection() as conn:
        conn.execute(
            "INSERT INTO sessions(session_id, started_at, mode, prog_lang) VALUES (?, ?, ?, ?)",
            (sid, now_iso(), mode, prog_lang),
        )
    return sid


def finish_session(session_id: str) -> None:
    with db_connection() as conn:
        conn.execute("UPDATE sessions SET ended_at = ? WHERE session_id = ?", (now_iso(), session_id))


def save_turn(session_id: str, turn_no: int, user_text: str, assistant_text: str, prog_lang: str = "Python", mode: str = "combined") -> None:
    stamp = now_iso()
    with db_connection() as conn:
        if (user_text or "").strip():
            conn.execute(
                "INSERT INTO messages(session_id, created_at, turn_no, role, prog_lang, mode, content) VALUES (?, ?, ?, 'user', ?, ?, ?)",
                (session_id, stamp, turn_no, prog_lang, mode, user_text.strip()),
            )
        if (assistant_text or "").strip():
            conn.execute(
                "INSERT INTO messages(session_id, created_at, turn_no, role, prog_lang, mode, content) VALUES (?, ?, ?, 'assistant', ?, ?, ?)",
                (session_id, stamp, turn_no, prog_lang, mode, assistant_text.strip()),
            )
        conn.execute(
            "UPDATE sessions SET turn_count = MAX(turn_count, ?), prog_lang = ?, mode = ? WHERE session_id = ?",
            (turn_no, prog_lang, mode, session_id),
        )


def save_learned_sensor(info: dict[str, Any]) -> dict[str, Any]:
    stamp = now_iso()
    name = str(info.get("sensor_name") or info.get("name") or "Unknown Sensor").strip()[:140]
    with db_connection() as conn:
        conn.execute(
            """INSERT INTO learned_sensors(
                sensor_name, category, protocol, voltage, pinout, working_principle,
                pros, cons, warnings, sample_code, sample_lang, source, image_file,
                times_studied, created_at, updated_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
               ON CONFLICT(sensor_name) DO UPDATE SET
                 category = CASE WHEN excluded.category <> '' THEN excluded.category ELSE learned_sensors.category END,
                 protocol = CASE WHEN excluded.protocol <> '' THEN excluded.protocol ELSE learned_sensors.protocol END,
                 voltage = CASE WHEN excluded.voltage <> '' THEN excluded.voltage ELSE learned_sensors.voltage END,
                 pinout = CASE WHEN excluded.pinout <> '' THEN excluded.pinout ELSE learned_sensors.pinout END,
                 working_principle = CASE WHEN excluded.working_principle <> '' THEN excluded.working_principle ELSE learned_sensors.working_principle END,
                 pros = CASE WHEN excluded.pros <> '' THEN excluded.pros ELSE learned_sensors.pros END,
                 cons = CASE WHEN excluded.cons <> '' THEN excluded.cons ELSE learned_sensors.cons END,
                 warnings = CASE WHEN excluded.warnings <> '' THEN excluded.warnings ELSE learned_sensors.warnings END,
                 sample_code = CASE WHEN excluded.sample_code <> '' THEN excluded.sample_code ELSE learned_sensors.sample_code END,
                 sample_lang = CASE WHEN excluded.sample_lang <> '' THEN excluded.sample_lang ELSE learned_sensors.sample_lang END,
                 image_file = CASE WHEN excluded.image_file <> '' THEN excluded.image_file ELSE learned_sensors.image_file END,
                 times_studied = learned_sensors.times_studied + 1,
                 updated_at = excluded.updated_at""",
            (
                name,
                str(info.get("category") or "Sensor")[:80],
                str(info.get("protocol") or "GPIO / I2C")[:80],
                str(info.get("voltage") or "3.3V - 5V")[:60],
                str(info.get("pinout") or "")[:600],
                str(info.get("working_principle") or "")[:1200],
                str(info.get("pros") or "")[:1000],
                str(info.get("cons") or "")[:1000],
                str(info.get("warnings") or "")[:1000],
                str(info.get("sample_code") or "")[:4000],
                str(info.get("sample_lang") or "Python")[:40],
                str(info.get("source") or "vision")[:40],
                str(info.get("image_file") or "")[:200],
                stamp, stamp,
            ),
        )
        row = conn.execute("SELECT * FROM learned_sensors WHERE sensor_name = ? COLLATE NOCASE", (name,)).fetchone()
    return dict(row) if row else info


def lookup_sensor(query: str) -> list[dict[str, Any]]:
    q = f"%{(query or '').strip()}%"
    with db_connection() as conn:
        if not (query or "").strip():
            rows = conn.execute("SELECT * FROM learned_sensors ORDER BY updated_at DESC LIMIT 25").fetchall()
        else:
            rows = conn.execute(
                """SELECT * FROM learned_sensors
                   WHERE sensor_name LIKE ? OR category LIKE ? OR protocol LIKE ? OR working_principle LIKE ?
                   ORDER BY updated_at DESC LIMIT 10""",
                (q, q, q, q),
            ).fetchall()
    return [dict(r) for r in rows]


def log_code_snippet(
    code_text: str,
    prog_lang: str = "Python",
    mode: str = "combined",
    lesson_title: str = "",
    sensor_name: str = "",
    explanation: str = "",
    session_id: str | None = None,
    displayed_on_lcd: bool = True,
) -> int:
    code_text = (code_text or "").strip()
    if not code_text:
        return 0
    with db_connection() as conn:
        cur = conn.execute(
            """INSERT INTO code_logs(
                session_id, created_at, prog_lang, mode, lesson_title, sensor_name,
                code_text, explanation, displayed_on_lcd
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                session_id, now_iso(), prog_lang[:40], mode[:30],
                lesson_title[:160], sensor_name[:120],
                code_text[:6000], explanation[:1200], 1 if displayed_on_lcd else 0,
            ),
        )
        return int(cur.lastrowid or 0)


def update_lesson_status(lesson_id: str, status: str, score_pct: float | None = None) -> dict[str, Any]:
    if status not in ("not_started", "in_progress", "completed"):
        return {"ok": False, "error": "Invalid status"}
    stamp = now_iso()
    with db_connection() as conn:
        row = conn.execute("SELECT * FROM curriculum_progress WHERE lesson_id = ?", (lesson_id,)).fetchone()
        if not row:
            return {"ok": False, "error": f"Lesson '{lesson_id}' not found"}
        new_score = float(score_pct) if score_pct is not None else (100.0 if status == "completed" else float(row["score_pct"]))
        conn.execute(
            "UPDATE curriculum_progress SET status = ?, score_pct = ?, updated_at = ? WHERE lesson_id = ?",
            (status, max(0.0, min(100.0, new_score)), stamp, lesson_id),
        )
        # Auto-advance next lesson in the same language to 'in_progress' when completed
        if status == "completed":
            lang = row["prog_lang"]
            lessons = cfg.CURRICULUM.get(lang, [])
            for i, les in enumerate(lessons):
                if les["id"] == lesson_id and i + 1 < len(lessons):
                    nxt_id = lessons[i + 1]["id"]
                    conn.execute(
                        "UPDATE curriculum_progress SET status = 'in_progress', updated_at = ? WHERE lesson_id = ? AND status = 'not_started'",
                        (stamp, nxt_id),
                    )
                    break
    return {"ok": True, "lesson_id": lesson_id, "status": status, "progress": get_curriculum_summary()}


def record_quiz(prog_lang: str, topic: str, question: str, user_answer: str, correct: bool, feedback: str = "") -> int:
    with db_connection() as conn:
        cur = conn.execute(
            """INSERT INTO quiz_attempts(created_at, prog_lang, topic, question, user_answer, correct, feedback)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (now_iso(), prog_lang[:40], topic[:140], question[:600], user_answer[:600], 1 if correct else 0, feedback[:600]),
        )
        return int(cur.lastrowid or 0)


def log_telemetry(session_id: str | None, snap: dict[str, Any]) -> None:
    with db_connection() as conn:
        conn.execute(
            """INSERT INTO telemetry_snapshots(
                session_id, created_at, state_id, state_name, confidence, inference_ms,
                voltage_v, current_ma, signal_freq_hz, noise_rms_mv, snr_db, lcd_line1, lcd_line2
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                session_id,
                snap.get("timestamp") or now_iso(),
                int(snap.get("state_id") or 0),
                str(snap.get("state_name") or ""),
                float(snap.get("confidence") or 0.0),
                float(snap.get("inference_ms") or 0.0),
                float(snap.get("voltage_v") or 0.0),
                float(snap.get("current_ma") or 0.0),
                float(snap.get("signal_freq_hz") or 0.0),
                float(snap.get("noise_rms_mv") or 0.0),
                float(snap.get("snr_db") or 0.0),
                str((snap.get("lcd") or {}).get("line1") or ""),
                str((snap.get("lcd") or {}).get("line2") or ""),
            ),
        )


def _rank_from_ratio(ratio: float) -> str:
    if ratio >= 0.90:
        return "C1"
    if ratio >= 0.72:
        return "B2"
    if ratio >= 0.50:
        return "B1"
    if ratio >= 0.25:
        return "A2"
    return "A1"


def get_curriculum_summary() -> dict[str, Any]:
    with db_connection() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM curriculum_progress ORDER BY prog_lang, lesson_id").fetchall()]
    by_lang: dict[str, dict[str, Any]] = {}
    total_all = len(rows)
    done_all = 0
    for lang, defs in cfg.CURRICULUM.items():
        l_rows = [r for r in rows if r["prog_lang"] == lang]
        # Preserve curriculum order
        order = {d["id"]: i for i, d in enumerate(defs)}
        l_rows.sort(key=lambda r: order.get(r["lesson_id"], 999))
        done = sum(1 for r in l_rows if r["status"] == "completed")
        done_all += done
        total = max(1, len(l_rows))
        pct = round(done / total * 100.0, 1)
        current = next((r for r in l_rows if r["status"] == "in_progress"), None) or next((r for r in l_rows if r["status"] != "completed"), None)
        by_lang[lang] = {
            "completed": done,
            "total": len(l_rows),
            "pct": pct,
            "rank": _rank_from_ratio(done / total),
            "current_lesson": current["title"] if current else "All Lessons Mastered!",
            "current_lesson_id": current["lesson_id"] if current else "",
            "lessons": l_rows,
        }
    overall_ratio = done_all / max(1, total_all)
    return {
        "overall_rank": _rank_from_ratio(overall_ratio),
        "overall_pct": round(overall_ratio * 100.0, 1),
        "completed_total": done_all,
        "lessons_total": total_all,
        "languages": by_lang,
    }


def get_stats() -> dict[str, int]:
    with db_connection() as conn:
        def cnt(q: str) -> int:
            return int(conn.execute(q).fetchone()["n"])
        return {
            "sessions": cnt("SELECT COUNT(*) AS n FROM sessions"),
            "messages": cnt("SELECT COUNT(*) AS n FROM messages"),
            "learned_sensors": cnt("SELECT COUNT(*) AS n FROM learned_sensors"),
            "code_logs": cnt("SELECT COUNT(*) AS n FROM code_logs"),
            "quizzes": cnt("SELECT COUNT(*) AS n FROM quiz_attempts"),
            "quizzes_passed": cnt("SELECT COUNT(*) AS n FROM quiz_attempts WHERE correct = 1"),
            "lessons_completed": cnt("SELECT COUNT(*) AS n FROM curriculum_progress WHERE status = 'completed'"),
            "lessons_total": cnt("SELECT COUNT(*) AS n FROM curriculum_progress"),
            "telemetry_rows": cnt("SELECT COUNT(*) AS n FROM telemetry_snapshots"),
        }


def build_memory_context(prog_lang: str = "Python", max_chars: int = 6000) -> str:
    init_db()
    curr = get_curriculum_summary()
    lang_info = curr["languages"].get(prog_lang) or curr["languages"].get("Python") or {}
    with db_connection() as conn:
        sensors = [dict(r) for r in conn.execute("SELECT sensor_name, category, protocol, pros, cons, warnings FROM learned_sensors ORDER BY updated_at DESC LIMIT 12").fetchall()]
        codes = [dict(r) for r in conn.execute("SELECT prog_lang, lesson_title, sensor_name, code_text FROM code_logs ORDER BY id DESC LIMIT 6").fetchall()]
        msgs = [dict(r) for r in conn.execute("SELECT role, content FROM messages ORDER BY id DESC LIMIT 8").fetchall()]
        quizzes = [dict(r) for r in conn.execute("SELECT prog_lang, topic, correct FROM quiz_attempts ORDER BY id DESC LIMIT 5").fetchall()]

    lines = [
        "PERSISTENT LEARNING MEMORY (from local SQLite):",
        f"- Overall Engineering Mastery Rank: {curr['overall_rank']} ({curr['completed_total']}/{curr['lessons_total']} lessons completed).",
        f"- Active Language ({prog_lang}): Rank {lang_info.get('rank','A1')} ({lang_info.get('completed',0)}/{lang_info.get('total',0)} done). Current Lesson: {lang_info.get('current_lesson','Intro')}.",
    ]
    if sensors:
        lines.append("Learned Sensors Catalog (reference pros/cons/warnings accurately when asked):")
        for s in sensors:
            lines.append(f"  * {s['sensor_name']} ({s['protocol']}): Pros={s['pros'][:140]} | Cons={s['cons'][:120]} | Warnings={s['warnings'][:140]}")
    if codes:
        lines.append("Recently taught code snippets:")
        for c in codes:
            first_ln = c["code_text"].splitlines()[0] if c["code_text"] else ""
            lines.append(f"  * [{c['prog_lang']}] {c['lesson_title'] or c['sensor_name']}: `{first_ln[:80]}`")
    if quizzes:
        lines.append("Recent voice quiz results:")
        for q in quizzes:
            lines.append(f"  * [{q['prog_lang']}] {q['topic']}: {'Passed' if q['correct'] else 'Needs Review'}")
    if msgs:
        lines.append("Recent conversation snippets:")
        for m in reversed(msgs[-6:]):
            lines.append(f"  - {m['role']}: {m['content'][:140]}")

    txt = "\n".join(lines)
    return txt[:max_chars]


def get_full_dashboard_state() -> dict[str, Any]:
    init_db()
    with db_connection() as conn:
        sensors = [dict(r) for r in conn.execute("SELECT * FROM learned_sensors ORDER BY updated_at DESC LIMIT 60").fetchall()]
        code_logs = [dict(r) for r in conn.execute("SELECT * FROM code_logs ORDER BY id DESC LIMIT 80").fetchall()]
        messages = [dict(r) for r in conn.execute("SELECT * FROM messages ORDER BY id DESC LIMIT 80").fetchall()]
        quizzes = [dict(r) for r in conn.execute("SELECT * FROM quiz_attempts ORDER BY id DESC LIMIT 40").fetchall()]
        sessions = [dict(r) for r in conn.execute("SELECT * FROM sessions ORDER BY started_at DESC LIMIT 20").fetchall()]
        tel = [dict(r) for r in conn.execute("SELECT * FROM telemetry_snapshots ORDER BY id DESC LIMIT 200").fetchall()]
    return {
        "stats": get_stats(),
        "curriculum": get_curriculum_summary(),
        "learned_sensors": sensors,
        "code_logs": code_logs,
        "messages": list(reversed(messages)),
        "quizzes": quizzes,
        "sessions": sessions,
        "recent_telemetry": list(reversed(tel)),
    }
