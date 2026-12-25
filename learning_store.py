#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Persistent learning memory for the standalone SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM Sensor Coding Coach.

Stores this application's transcripts, lessons, generated code references, and
camera component-identification reports. It does not access other SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM apps
or collect live readings from external sensor boards.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

APP_DIR = Path(__file__).resolve().parent
DATA_DIR = APP_DIR / "data"
DB_PATH = DATA_DIR / "nextronic_sensor_coding_memory.sqlite3"


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=20)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 20000")
    return conn


def init_db() -> None:
    with connect() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS sessions (
            session_id TEXT PRIMARY KEY,
            started_at TEXT NOT NULL,
            ended_at TEXT,
            summary TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT 'nextronic_sensor_coding_coach'
        );
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL REFERENCES sessions(session_id),
            created_at TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('user','assistant','system')),
            content TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id,id);
        CREATE TABLE IF NOT EXISTS lessons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT REFERENCES sessions(session_id),
            title TEXT NOT NULL,
            subject TEXT NOT NULL DEFAULT 'programming',
            summary TEXT NOT NULL DEFAULT '',
            key_points_json TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS code_projects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT REFERENCES sessions(session_id),
            title TEXT NOT NULL,
            language TEXT NOT NULL,
            filename TEXT NOT NULL,
            code_path TEXT NOT NULL,
            summary TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS component_scans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT REFERENCES sessions(session_id),
            image_path TEXT NOT NULL,
            report TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_scans_session ON component_scans(session_id,id);
        """)


def start_session() -> str:
    init_db()
    session_id = uuid.uuid4().hex[:12]
    with connect() as conn:
        conn.execute("INSERT INTO sessions(session_id,started_at) VALUES (?,?)", (session_id, now_iso()))
    return session_id


def save_message(session_id: str, role: str, content: str) -> None:
    text = str(content or "").strip()
    if not text or role not in {"user", "assistant", "system"}:
        return
    with connect() as conn:
        last = conn.execute(
            "SELECT role,content FROM messages WHERE session_id=? ORDER BY id DESC LIMIT 1",
            (session_id,),
        ).fetchone()
        if last and last["role"] == role and last["content"] == text:
            return
        conn.execute(
            "INSERT INTO messages(session_id,created_at,role,content) VALUES (?,?,?,?)",
            (session_id, now_iso(), role, text[:12000]),
        )


def save_lesson(session_id: str | None, title: str, subject: str = "programming",
                summary: str = "", key_points: list[str] | None = None) -> int:
    points = [str(p).strip()[:1000] for p in (key_points or []) if str(p).strip()]
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO lessons(session_id,title,subject,summary,key_points_json,created_at) VALUES (?,?,?,?,?,?)",
            (session_id, str(title or "Untitled lesson").strip()[:240], str(subject or "programming")[:100],
             str(summary or "")[:6000], json.dumps(points[:40], ensure_ascii=False), now_iso()),
        )
        return int(cur.lastrowid)


def save_code_project(session_id: str | None, title: str, language: str,
                      filename: str, code_path: str, summary: str = "") -> int:
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO code_projects(session_id,title,language,filename,code_path,summary,created_at) VALUES (?,?,?,?,?,?,?)",
            (session_id, str(title or "Project")[:240], str(language or "unknown")[:80],
             str(filename)[:160], str(code_path)[:1000], str(summary or "")[:4000], now_iso()),
        )
        return int(cur.lastrowid)


def latest_code_project(session_id: str | None = None) -> dict[str, Any] | None:
    with connect() as conn:
        if session_id:
            row = conn.execute("SELECT * FROM code_projects WHERE session_id=? ORDER BY id DESC LIMIT 1", (session_id,)).fetchone()
        else:
            row = conn.execute("SELECT * FROM code_projects ORDER BY id DESC LIMIT 1").fetchone()
    return dict(row) if row else None


def save_component_scan(session_id: str | None, image_path: str, report: str) -> int:
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO component_scans(session_id,image_path,report,created_at) VALUES (?,?,?,?)",
            (session_id, str(image_path)[:1000], str(report or "")[:12000], now_iso()),
        )
        return int(cur.lastrowid)


def finish_session(session_id: str) -> None:
    with connect() as conn:
        rows = conn.execute(
            "SELECT role,content FROM messages WHERE session_id=? ORDER BY id DESC LIMIT 12",
            (session_id,),
        ).fetchall()
        excerpt = [f"{r['role']}: {str(r['content']).replace(chr(10), ' ').strip()[:280]}" for r in reversed(rows)]
        summary = "\n".join(x for x in excerpt if x)[:3500]
        conn.execute("UPDATE sessions SET ended_at=?,summary=? WHERE session_id=?", (now_iso(), summary, session_id))


def build_learning_context(project_root: Path | None = None, max_chars: int = 6500) -> str:
    """Build context only from this project's own database; no external project files."""
    init_db()
    sections = [
        "PERSISTENT SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM SENSOR CODING COACH LEARNING CONTEXT:",
        "These are historical records from this application only. Do not invent progress or hardware status.",
    ]
    with connect() as conn:
        lessons = conn.execute("SELECT title,subject,summary,key_points_json,created_at FROM lessons ORDER BY id DESC LIMIT 8").fetchall()
        projects = conn.execute("SELECT title,language,filename,summary,created_at FROM code_projects ORDER BY id DESC LIMIT 6").fetchall()
        scans = conn.execute("SELECT report,created_at FROM component_scans ORDER BY id DESC LIMIT 4").fetchall()
        sessions = conn.execute("SELECT started_at,summary FROM sessions WHERE summary<>'' ORDER BY started_at DESC LIMIT 4").fetchall()
    if lessons:
        sections.append("Previously saved lessons:")
        for row in lessons:
            try: points = json.loads(row["key_points_json"] or "[]")
            except (ValueError, TypeError): points = []
            sections.append(f"- {row['title']} [{row['subject']}]: {row['summary']} " + ("Key points: " + "; ".join(points[:8]) if points else ""))
    if projects:
        sections.append("Previously generated code projects:")
        sections.extend(f"- {r['title']} ({r['language']}, {r['filename']}): {r['summary']}" for r in projects)
    if scans:
        sections.append("Recent camera component-identification reports (historical; not proof of current connection):")
        sections.extend(f"- {r['created_at']}: {r['report'][:500]}" for r in scans)
    if sessions:
        sections.append("Recent session excerpts:")
        sections.extend(f"- {r['started_at']}: {r['summary'][:700]}" for r in sessions)
    if len(sections) <= 2:
        sections.append("No saved lessons yet. Start with the learner's coding goal and current component photo if supplied.")
    text = "\n".join(sections)
    if len(text) > max_chars:
        text = text[:max_chars - 40].rsplit("\n", 1)[0] + "\n[Context shortened]"
    return text


def status_report() -> dict[str, Any]:
    init_db()
    with connect() as conn:
        counts = {table: int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                  for table in ("sessions", "messages", "lessons", "code_projects", "component_scans")}
        last = conn.execute("SELECT session_id,started_at,ended_at FROM sessions ORDER BY started_at DESC LIMIT 1").fetchone()
    return {"database": str(DB_PATH), "counts": counts, "last_session": dict(last) if last else None}


def export_json(path: Path) -> None:
    init_db()
    result: dict[str, Any] = {"exported_at": now_iso(), "database": str(DB_PATH)}
    with connect() as conn:
        for table in ("sessions", "messages", "lessons", "code_projects", "component_scans"):
            result[table] = [dict(row) for row in conn.execute(f"SELECT * FROM {table}").fetchall()]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
