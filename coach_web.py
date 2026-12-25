"""HTTP Dashboard, WebSocket Telemetry, Gemini Vision Capture, LCD Control, Excel & PDF Reporting for SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM Sensor & Coding Coach."""
from __future__ import annotations

import asyncio
import base64
import csv
import io
import json
import math
import mimetypes
import shutil
import socket
import struct
import subprocess
import threading
from collections import deque
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import config as cfg
import memory_store
from vision_sensor_ai import analyze_sensor_image, capture_from_pi_camera

try:
    import websockets
except ImportError:
    websockets = None

try:
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
except ImportError:
    openpyxl = None

try:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    HAS_REPORTLAB = True
except ImportError:
    HAS_REPORTLAB = False


def get_lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "raspberrypi.local"


def list_audio_devices_pactl() -> dict[str, Any]:
    sinks, sources = [], []
    def_sink = def_src = ""
    if shutil.which("pactl"):
        try:
            def_sink = subprocess.run(["pactl", "get-default-sink"], capture_output=True, text=True, timeout=2).stdout.strip()
            def_src = subprocess.run(["pactl", "get-default-source"], capture_output=True, text=True, timeout=2).stdout.strip()
            for ln in subprocess.run(["pactl", "list", "short", "sinks"], capture_output=True, text=True, timeout=2).stdout.splitlines():
                p = ln.split("\t")
                if len(p) >= 2 and p[1].strip():
                    sinks.append(p[1].strip())
            for ln in subprocess.run(["pactl", "list", "short", "sources"], capture_output=True, text=True, timeout=2).stdout.splitlines():
                p = ln.split("\t")
                if len(p) >= 2 and p[1].strip() and ".monitor" not in p[1]:
                    sources.append(p[1].strip())
        except Exception:
            pass
    return {"pactl_available": bool(shutil.which("pactl")), "default_sink": def_sink, "default_source": def_src, "sinks": sinks, "sources": sources}


def apply_default_audio_pactl(sink: str = "", source: str = "", play_test: bool = True) -> dict[str, Any]:
    if not shutil.which("pactl"):
        return {"ok": False, "error": "pactl not installed on this device"}
    try:
        if sink:
            subprocess.run(["pactl", "set-default-sink", sink], check=True, timeout=3)
            subprocess.run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "0"], timeout=2)
            subprocess.run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", "85%"], timeout=2)
        if source:
            subprocess.run(["pactl", "set-default-source", source], check=True, timeout=3)
            subprocess.run(["pactl", "set-source-mute", "@DEFAULT_SOURCE@", "0"], timeout=2)
        if play_test and sink and shutil.which("paplay"):
            rate = 24000
            buf = b"".join(struct.pack("<h", int(6500 * math.sin(2.0 * math.pi * 660.0 * i / rate))) for i in range(int(rate * 0.25)))
            subprocess.run(["paplay", "--raw", "--format=s16le", "--channels=1", f"--rate={rate}"], input=buf, timeout=4, check=False)
        return {"ok": True, **list_audio_devices_pactl()}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _read_csv_matrix(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"headers": [], "rows": []}
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    return {"headers": rows[0], "rows": rows[1:]} if rows else {"headers": [], "rows": []}


def load_ai_reports_payload() -> dict[str, Any]:
    cfg.REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    sp = cfg.REPORTS_DIR / "metrics_summary.json"
    summary = json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else {}
    images, files = [], []
    for p in sorted(cfg.REPORTS_DIR.iterdir()):
        if not p.is_file() or p.suffix == ".zip":
            continue
        info = {
            "name": p.name,
            "size_kb": round(p.stat().st_size / 1024.0, 1),
            "url": f"/reports/{p.name}",
            "download_url": f"/reports/{p.name}?download=1",
            "ext": p.suffix.lower(),
        }
        files.append(info)
        if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
            title = p.stem.split("_", 1)[-1].replace("_", " ").title()
            images.append({**info, "title": title})
    return {
        "summary": summary,
        "cm_8class": _read_csv_matrix(cfg.REPORTS_DIR / "confusion_matrix_8class.csv"),
        "cm_binary": _read_csv_matrix(cfg.REPORTS_DIR / "confusion_matrix_binary.csv"),
        "classification_report": _read_csv_matrix(cfg.REPORTS_DIR / "classification_report.csv"),
        "images": images,
        "files": files,
    }


def build_excel_bytes(app) -> tuple[str, bytes]:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    db = memory_store.get_full_dashboard_state()
    reports = load_ai_reports_payload()
    curr = db["curriculum"]
    rep_s = reports.get("summary") or {}
    m8 = rep_s.get("metrics_8class") or {}
    mb = rep_s.get("metrics_binary") or {}

    if openpyxl is None:
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["Timestamp", "Language", "Mode", "Lesson/Sensor", "Code"])
        for c in db["code_logs"]:
            w.writerow([c["created_at"], c["prog_lang"], c["mode"], c["lesson_title"] or c["sensor_name"], c["code_text"]])
        return f"NEXTRONIC_SensorCoach_Report_{stamp}.csv", buf.getvalue().encode("utf-8-sig")

    wb = openpyxl.Workbook()
    hdr_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
    hdr_font = Font(color="FFFFFF", bold=True, size=11)
    title_font = Font(color="0F172A", bold=True, size=14)
    ok_fill = PatternFill(start_color="DCFCE7", end_color="DCFCE7", fill_type="solid")
    warn_fill = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
    thin = Border(left=Side(style="thin", color="CBD5E1"), right=Side(style="thin", color="CBD5E1"), top=Side(style="thin", color="CBD5E1"), bottom=Side(style="thin", color="CBD5E1"))

    def style_hdr(ws, ri, cols):
        for ci, h in enumerate(cols, 1):
            c = ws.cell(row=ri, column=ci, value=h)
            c.fill = hdr_fill; c.font = hdr_font; c.border = thin
            c.alignment = Alignment(horizontal="center", vertical="center")

    def auto_fit(ws):
        for col in ws.columns:
            ml = max((len(str(c.value or "")) for c in col), default=10)
            ws.column_dimensions[col[0].column_letter].width = min(max(ml + 4, 13), 48)

    # Sheet 1: Executive Summary
    ws1 = wb.active; ws1.title = "Executive_Summary"
    ws1["A1"] = "SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM Sensor & Coding Coach — Comprehensive Progress & AI Report"
    ws1["A1"].font = title_font
    ws1["A2"] = f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | Mode: {app.engine.coach_mode.upper()} | Active Language: {app.engine.prog_lang}"
    style_hdr(ws1, 4, ["Metric", "Value", "Details"])
    rows1 = [
        ("Overall Engineering Rank", curr["overall_rank"], f"{curr['completed_total']}/{curr['lessons_total']} lessons ({curr['overall_pct']}%)"),
        ("Learned Sensors Catalog", db["stats"]["learned_sensors"], "Saved with pinout, pros, cons & safety warnings"),
        ("Code Snippets Logged", db["stats"]["code_logs"], "Tagged with programming language & LCD history"),
        ("Voice Quizzes Passed", f"{db['stats']['quizzes_passed']} / {db['stats']['quizzes']}", "Persistent SQLite assessment log"),
        ("8-Class Sensor AI Accuracy", f"{float(m8.get('accuracy', 0))*100:.2f}%" if m8 else "Run train_model.py", f"Macro F1={m8.get('macro_f1', 'N/A')} | ROC-AUC={m8.get('macro_roc_auc', 'N/A')}"),
        ("Binary Fault Detector Accuracy", f"{float(mb.get('accuracy', 0))*100:.2f}%" if mb else "N/A", f"Brier={mb.get('brier_score', 'N/A')}"),
        ("Edge Response Time (Fast-Forest)", f"{rep_s.get('fast_inference_ms', 'N/A')} ms/sample", f"Compiled bytecode (sklearn: {rep_s.get('sklearn_inference_ms', 'N/A')} ms)"),
    ]
    for ri, row in enumerate(rows1, 5):
        for ci, v in enumerate(row, 1):
            ws1.cell(row=ri, column=ci, value=v).border = thin
    auto_fit(ws1)

    # Sheet 2: Curriculum Progress
    ws2 = wb.create_sheet("Curriculum_Progress")
    style_hdr(ws2, 1, ["Language", "Rank", "Lesson ID", "Lesson Title", "Level", "Status", "Score %", "Updated"])
    ri = 2
    for lang, ldata in curr["languages"].items():
        for les in ldata["lessons"]:
            for ci, v in enumerate([lang, ldata["rank"], les["lesson_id"], les["title"], les["level"], les["status"], les["score_pct"], les["updated_at"]], 1):
                c = ws2.cell(row=ri, column=ci, value=v); c.border = thin
                if les["status"] == "completed":
                    c.fill = ok_fill
                elif les["status"] == "in_progress":
                    c.fill = warn_fill
            ri += 1
    auto_fit(ws2)

    # Sheet 3: Learned Sensors
    ws3 = wb.create_sheet("Learned_Sensors")
    style_hdr(ws3, 1, ["Sensor Name", "Category", "Protocol", "Voltage", "Pinout", "Pros", "Cons", "Safety Warnings", "Sample Lang", "Times Studied"])
    for ri, s in enumerate(db["learned_sensors"], 2):
        vals = [s["sensor_name"], s["category"], s["protocol"], s["voltage"], s["pinout"], s["pros"], s["cons"], s["warnings"], s["sample_lang"], s["times_studied"]]
        for ci, v in enumerate(vals, 1):
            ws3.cell(row=ri, column=ci, value=v).border = thin
    auto_fit(ws3)

    # Sheet 4: Language-Tagged Code Snippets Log
    ws4 = wb.create_sheet("Code_Snippets_Log")
    style_hdr(ws4, 1, ["Timestamp", "Programming Language", "Mode", "Lesson / Sensor", "Code Snippet", "Displayed on LCD"])
    for ri, c_item in enumerate(db["code_logs"], 2):
        vals = [c_item["created_at"], c_item["prog_lang"], c_item["mode"], c_item["lesson_title"] or c_item["sensor_name"], c_item["code_text"], "Yes" if c_item["displayed_on_lcd"] else "No"]
        for ci, v in enumerate(vals, 1):
            ws4.cell(row=ri, column=ci, value=v).border = thin
    auto_fit(ws4)

    # Sheet 5: AI Classification Report
    ws5 = wb.create_sheet("AI_Classification_Report")
    cr = reports.get("classification_report") or {}
    if cr.get("headers"):
        style_hdr(ws5, 1, cr["headers"])
        for ri, row in enumerate(cr["rows"], 2):
            for ci, v in enumerate(row, 1):
                ws5.cell(row=ri, column=ci, value=v).border = thin
    auto_fit(ws5)

    # Sheet 6: 8-Class Confusion Matrix
    ws6 = wb.create_sheet("Confusion_Matrix_8Class")
    cm8 = reports.get("cm_8class") or {}
    if cm8.get("headers"):
        style_hdr(ws6, 1, cm8["headers"])
        for ri, row in enumerate(cm8["rows"], 2):
            for ci, v in enumerate(row, 1):
                val = int(v) if ci > 1 and str(v).isdigit() else v
                c = ws6.cell(row=ri, column=ci, value=val); c.border = thin
                if ci > 1 and (ci - 1) == (ri - 1):
                    c.fill = ok_fill
    auto_fit(ws6)

    # Sheet 7: Voice Memory Log
    ws7 = wb.create_sheet("Voice_Memory_Log")
    style_hdr(ws7, 1, ["Timestamp", "Language", "Mode", "Role", "Transcript"])
    for ri, m in enumerate(db["messages"], 2):
        for ci, v in enumerate([m["created_at"], m.get("prog_lang", "Python"), m.get("mode", "combined"), m["role"], m["content"]], 1):
            ws7.cell(row=ri, column=ci, value=v).border = thin
    auto_fit(ws7)

    buf = io.BytesIO()
    wb.save(buf)
    return f"NEXTRONIC_SensorCoach_FullReport_{stamp}.xlsx", buf.getvalue()


def _build_minimal_pdf_bytes(lines: list[str]) -> bytes:
    """Zero-dependency valid PDF 1.4 fallback so PDF export ALWAYS works even without reportlab."""
    def esc_pdf(s: str) -> str:
        safe = "".join(ch if 32 <= ord(ch) <= 126 else " " for ch in s)
        return safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    pages_lines = [lines[i:i + 44] for i in range(0, max(1, len(lines)), 44)]
    objs: list[bytes] = []

    def add_obj(body: bytes) -> int:
        objs.append(body)
        return len(objs)

    font_id = add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    pages_placeholder_id = add_obj(b"")  # filled after pages
    page_ids = []
    for plines in pages_lines:
        cmds = [b"BT", b"/F1 10 Tf", b"42 792 Td", b"16 TL"]
        for ln in plines:
            cmds.append(f"({esc_pdf(ln[:98])}) Tj T*".encode("latin-1"))
        cmds.append(b"ET")
        stream = b"\n".join(cmds)
        cid = add_obj(f"<< /Length {len(stream)} >>\nstream\n".encode("latin-1") + stream + b"\nendstream")
        pid = add_obj(f"<< /Type /Page /Parent {pages_placeholder_id} 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 {font_id} 0 R >> >> /Contents {cid} 0 R >>".encode("latin-1"))
        page_ids.append(pid)

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objs[pages_placeholder_id - 1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("latin-1")
    cat_id = add_obj(f"<< /Type /Catalog /Pages {pages_placeholder_id} 0 R >>".encode("latin-1"))

    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out.extend(f"{i} 0 obj\n".encode("latin-1") + body + b"\nendobj\n")
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs)+1}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    out.extend(f"trailer\n<< /Size {len(objs)+1} /Root {cat_id} 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1"))
    return bytes(out)


def build_pdf_bytes(app) -> tuple[str, bytes]:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    fname = f"NEXTRONIC_SensorCoach_Report_{stamp}.pdf"
    db = memory_store.get_full_dashboard_state()
    curr = db["curriculum"]
    reports = load_ai_reports_payload()
    rep_s = reports.get("summary") or {}
    m8 = rep_s.get("metrics_8class") or {}
    mb = rep_s.get("metrics_binary") or {}

    if HAS_REPORTLAB:
        buf = io.BytesIO()
        doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=36, rightMargin=36, topMargin=36, bottomMargin=36)
        styles = getSampleStyleSheet()
        h1 = ParagraphStyle("H1", parent=styles["Heading1"], textColor=colors.HexColor("#0F172A"), fontSize=16, spaceAfter=8)
        h2 = ParagraphStyle("H2", parent=styles["Heading2"], textColor=colors.HexColor("#0284C7"), fontSize=12, spaceBefore=10, spaceAfter=5)
        body_st = ParagraphStyle("B", parent=styles["Normal"], fontSize=9, leading=13)
        story = [
            Paragraph("SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM Sensor &amp; Coding Coach — Student &amp; Edge-AI Report", h1),
            Paragraph(f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | Mode: {app.engine.coach_mode.upper()} | Active Language: {app.engine.prog_lang}", body_st),
            Spacer(1, 10),
        ]

        # Summary KPI Table
        kpi_data = [
            ["Metric", "Result", "Details"],
            ["Engineering Rank", curr["overall_rank"], f"{curr['completed_total']} / {curr['lessons_total']} lessons ({curr['overall_pct']}%)"],
            ["Learned Sensors", str(db["stats"]["learned_sensors"]), "Saved with pros, cons, pinout & warnings"],
            ["Code Snippets Logged", str(db["stats"]["code_logs"]), "Tagged by programming language"],
            ["8-Class Sensor AI Acc", f"{float(m8.get('accuracy', 0))*100:.2f}%" if m8 else "N/A", f"Macro F1={m8.get('macro_f1', 'N/A')} | ROC-AUC={m8.get('macro_roc_auc', 'N/A')}"],
            ["Edge Response Time", f"{rep_s.get('fast_inference_ms', 'N/A')} ms", f"Binary Fault Acc={float(mb.get('accuracy', 0))*100:.2f}%" if mb else "Compiled Fast-Forest"],
        ]
        t1 = Table(kpi_data, colWidths=[140, 110, 270])
        t1.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0F172A")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 8.5),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
        ]))
        story.extend([t1, Spacer(1, 10), Paragraph("1. Programming Curriculum Progress", h2)])

        cur_rows = [["Language", "Rank", "Completed", "Current Topic"]]
        for lang, ldata in curr["languages"].items():
            cur_rows.append([lang, ldata["rank"], f"{ldata['completed']}/{ldata['total']} ({ldata['pct']}%)", ldata["current_lesson"]])
        t2 = Table(cur_rows, colWidths=[90, 50, 100, 280])
        t2.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0284C7")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 8.5),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
        ]))
        story.extend([t2, Spacer(1, 10), Paragraph("2. Learned Sensors & Safety Notes", h2)])

        for s in db["learned_sensors"][:10]:
            story.append(Paragraph(f"<b>{s['sensor_name']}</b> ({s['protocol']} | {s['voltage']}) — Pros: {s['pros'][:150]} | Warning: {s['warnings'][:160]}", body_st))
            story.append(Spacer(1, 3))

        story.append(Paragraph("3. Recent Language-Tagged Code Snippets", h2))
        for c_item in db["code_logs"][:8]:
            first = (c_item["code_text"] or "").splitlines()[0][:85] if c_item["code_text"] else ""
            story.append(Paragraph(f"<b>[{c_item['prog_lang']}]</b> {c_item['lesson_title'] or c_item['sensor_name']} ({c_item['created_at']}): <font name='Courier'>{first}</font>", body_st))
            story.append(Spacer(1, 2))

        doc.build(story)
        return fname, buf.getvalue()

    # Pure-Python PDF fallback
    lines = [
        "SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM SENSOR & CODING COACH - FULL LEARNING & AI REPORT",
        f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | Mode: {app.engine.coach_mode.upper()} | Lang: {app.engine.prog_lang}",
        "-" * 78,
        f"Overall Rank: {curr['overall_rank']} ({curr['completed_total']}/{curr['lessons_total']} lessons - {curr['overall_pct']}%)",
        f"8-Class AI Accuracy: {float(m8.get('accuracy', 0))*100:.2f}% | Edge Response: {rep_s.get('fast_inference_ms', 'N/A')} ms",
        "",
        "PROGRAMMING CURRICULUM:",
    ]
    for lang, ldata in curr["languages"].items():
        lines.append(f"  - {lang}: Rank {ldata['rank']} | {ldata['completed']}/{ldata['total']} done | Next: {ldata['current_lesson']}")
    lines.extend(["", "LEARNED SENSORS CATALOG:"])
    for s in db["learned_sensors"][:12]:
        lines.append(f"  * {s['sensor_name']} ({s['protocol']}): {s['pros'][:70]}")
        lines.append(f"    Warning: {s['warnings'][:80]}")
    lines.extend(["", "RECENT CODE LOGS (LANGUAGE-TAGGED):"])
    for c_item in db["code_logs"][:12]:
        first = (c_item["code_text"] or "").splitlines()[0][:65] if c_item["code_text"] else ""
        lines.append(f"  [{c_item['prog_lang']}] {c_item['lesson_title'] or c_item['sensor_name']}: {first}")
    return fname, _build_minimal_pdf_bytes(lines)


class SensorCoachWebPlatform:
    def __init__(self, app, http_port: int = cfg.HTTP_PORT, ws_port: int = cfg.WS_PORT):
        self.app = app
        self.http_port = int(http_port)
        self.ws_port = int(ws_port)
        self.httpd: ThreadingHTTPServer | None = None
        self.ws_clients: set[Any] = set()
        self.telemetry_ring: deque[dict[str, Any]] = deque(maxlen=120)

    def broadcast_threadsafe(self, payload: dict[str, Any]) -> None:
        if self.app.loop and self.ws_clients:
            asyncio.run_coroutine_threadsafe(self.broadcast(payload), self.app.loop)

    async def broadcast(self, payload: dict[str, Any]) -> None:
        if not self.ws_clients:
            return
        raw = json.dumps(payload, ensure_ascii=False)
        await asyncio.gather(*(c.send(raw) for c in list(self.ws_clients)), return_exceptions=True)

    def get_full_state(self) -> dict[str, Any]:
        snap = self.app.engine.get_snapshot()
        return {
            "brand": {"name": cfg.BRAND_NAME, "title": cfg.APP_TITLE, "badge": cfg.BRAND_BADGE},
            "telemetry": snap,
            "states": self.app.engine.list_states(),
            "voice": self.app.get_voice_status(),
            "audio_devices": list_audio_devices_pactl(),
            "memory": memory_store.get_full_dashboard_state(),
            "reports": load_ai_reports_payload(),
            "config": self.app.get_public_config(),
            "network": {"ip": get_lan_ip(), "http_port": self.http_port, "ws_port": self.ws_port},
        }

    def execute_command(self, body: dict[str, Any]) -> dict[str, Any]:
        act = str(body.get("action") or "").lower()
        eng = self.app.engine
        if act == "simulate":
            res = eng.start_simulation(body.get("state", 0), body.get("duration", 60), load_lcd=True)
            if res.get("ok"):
                self.broadcast_threadsafe({"type": "toast", "message": f"Simulating: {res['display_name']} (Code sent to LCD)"})
            return res
        if act == "stop_simulation":
            res = eng.stop_simulation()
            self.broadcast_threadsafe({"type": "toast", "message": "Returned to Live Sensor Diagnostics."})
            return res
        if act == "manual_eval":
            return eng.evaluate_manual_readings(body)
        if act == "manual_inject":
            res = eng.inject_manual_readings(body, body.get("duration", 60))
            self.broadcast_threadsafe({"type": "toast", "message": f"Live Injected: {res['snapshot']['display_name']}"})
            return res
        if act == "lcd_load":
            code = str(body.get("code") or "").strip()
            lang = str(body.get("prog_lang") or eng.prog_lang)
            title = str(body.get("title") or "Code Lesson")
            st = eng.lcd.load_code_lesson(code, prog_lang=lang, title=title, auto_play=bool(body.get("auto_play", True)), step_seconds=body.get("step_seconds"))
            memory_store.log_code_snippet(code, prog_lang=lang, mode=eng.coach_mode, lesson_title=title, session_id=self.app.session_id, displayed_on_lcd=True)
            self.broadcast_threadsafe({"type": "lcd_update", "lcd": st})
            self.broadcast_threadsafe({"type": "memory_update", "memory": memory_store.get_full_dashboard_state()})
            return {"ok": True, "lcd": st}
        if act == "lcd_next":
            st = eng.lcd.next_line()
            self.broadcast_threadsafe({"type": "lcd_update", "lcd": st})
            return {"ok": True, "lcd": st}
        if act == "lcd_prev":
            st = eng.lcd.prev_line()
            self.broadcast_threadsafe({"type": "lcd_update", "lcd": st})
            return {"ok": True, "lcd": st}
        if act == "lcd_repeat":
            st = eng.lcd.repeat_line()
            self.broadcast_threadsafe({"type": "lcd_update", "lcd": st})
            self.broadcast_threadsafe({"type": "toast", "message": f"LCD Repeated Line {st['line_index']+1}"})
            return {"ok": True, "lcd": st}
        if act == "lcd_playback":
            st = eng.lcd.set_playback(auto_play=body.get("auto_play"), step_seconds=body.get("step_seconds"))
            self.broadcast_threadsafe({"type": "lcd_update", "lcd": st})
            return {"ok": True, "lcd": st}
        if act == "ask_voice":
            txt = str(body.get("text") or "").strip()
            if not txt:
                return {"ok": False, "error": "Empty message"}
            self.app.send_web_prompt(txt)
            return {"ok": True, "message": "Sent to Coding Coach."}
        if act == "proactive_continue":
            curr = memory_store.get_curriculum_summary()
            li = curr["languages"].get(eng.prog_lang, {})
            prompt = f"Continue my {eng.prog_lang} lesson: '{li.get('current_lesson', 'Intro')}'. Explain slowly step-by-step and show short code lines on the LCD."
            self.app.send_web_prompt(prompt)
            return {"ok": True, "message": "Continuing your current lesson with Coach!"}
        if act == "proactive_quiz":
            curr = memory_store.get_curriculum_summary()
            li = curr["languages"].get(eng.prog_lang, {})
            prompt = f"Start an interactive voice quiz on my recent {eng.prog_lang} lesson ('{li.get('current_lesson', 'Basics')}') and my learned sensors. Ask one question at a time."
            self.app.send_web_prompt(prompt)
            return {"ok": True, "message": "Voice Quiz started!"}
        if act == "wake_voice":
            self.app.request_voice_wake()
            return {"ok": True, "message": "Starting Gemini Live Coding Coach..."}
        if act == "sleep_voice":
            self.app.request_voice_sleep()
            return {"ok": True, "message": "Coach entered Standby (say 'Coding Coach' or click Start to wake)."}
        if act == "toggle_mute":
            muted = self.app.toggle_mic_mute()
            return {"ok": True, "mic_muted": muted, "message": "Mic Muted" if muted else "Mic Active"}
        return {"ok": False, "error": f"Unknown action '{act}'"}

    def start_http(self) -> None:
        platform = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def _cors(self):
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")

            def _send_json(self, obj: Any, code: int = 200):
                body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                self.send_response(code); self._cors()
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers(); self.wfile.write(body)

            def do_OPTIONS(self):
                self.send_response(204); self._cors(); self.end_headers()

            def do_GET(self):
                parsed = urlparse(self.path)
                path = parsed.path
                qs = parse_qs(parsed.query)

                if path in ("/", "/index.html"):
                    idx = cfg.BASE_DIR / "index.html"
                    if idx.exists():
                        data = idx.read_bytes()
                        self.send_response(200)
                        self.send_header("Content-Type", "text/html; charset=utf-8")
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers(); self.wfile.write(data)
                    else:
                        self._send_json({"error": "index.html missing"}, 404)
                    return

                if path == "/api/state":
                    self._send_json(platform.get_full_state()); return
                if path == "/api/reports":
                    self._send_json(load_ai_reports_payload()); return
                if path == "/api/memory":
                    self._send_json(memory_store.get_full_dashboard_state()); return
                if path == "/api/audio/devices":
                    self._send_json(list_audio_devices_pactl()); return
                if path == "/api/export/excel":
                    fname, data = build_excel_bytes(platform.app)
                    mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" if fname.endswith(".xlsx") else "text/csv"
                    self.send_response(200); self._cors()
                    self.send_header("Content-Type", mime)
                    self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers(); self.wfile.write(data)
                    return
                if path == "/api/export/pdf":
                    fname, data = build_pdf_bytes(platform.app)
                    self.send_response(200); self._cors()
                    self.send_header("Content-Type", "application/pdf")
                    self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers(); self.wfile.write(data)
                    return
                if path.startswith("/reports/"):
                    fname = Path(path.split("/reports/", 1)[1]).name
                    fp = (cfg.REPORTS_DIR / fname).resolve()
                    if not fp.exists() or not fp.is_file() or fp.parent != cfg.REPORTS_DIR.resolve():
                        self._send_json({"error": "Report not found"}, 404); return
                    data = fp.read_bytes()
                    mime = mimetypes.guess_type(fp.name)[0] or "application/octet-stream"
                    self.send_response(200); self._cors()
                    self.send_header("Content-Type", mime)
                    if qs.get("download") == ["1"]:
                        self.send_header("Content-Disposition", f'attachment; filename="{fp.name}"')
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers(); self.wfile.write(data)
                    return
                if path.startswith("/uploads/"):
                    fname = Path(path.split("/uploads/", 1)[1]).name
                    fp = (cfg.UPLOADS_DIR / fname).resolve()
                    if not fp.exists() or not fp.is_file() or fp.parent != cfg.UPLOADS_DIR.resolve():
                        self._send_json({"error": "Upload not found"}, 404); return
                    data = fp.read_bytes()
                    mime = mimetypes.guess_type(fp.name)[0] or "image/jpeg"
                    self.send_response(200); self._cors()
                    self.send_header("Content-Type", mime)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers(); self.wfile.write(data)
                    return
                self._send_json({"error": "Not found"}, 404)

            def do_POST(self):
                parsed = urlparse(self.path)
                ln = int(self.headers.get("Content-Length", "0") or 0)
                try:
                    raw = self.rfile.read(min(ln, 25 * 1024 * 1024)) if ln > 0 else b"{}"
                    body = json.loads(raw.decode("utf-8"))
                except Exception as exc:
                    self._send_json({"ok": False, "error": str(exc)}, 400); return

                if parsed.path == "/api/command":
                    self._send_json(platform.execute_command(body)); return
                if parsed.path == "/api/config":
                    updated = platform.app.update_config(body)
                    platform.broadcast_threadsafe({"type": "config_updated", "config": updated})
                    self._send_json({"ok": True, "config": updated}); return
                if parsed.path == "/api/curriculum/update":
                    res = memory_store.update_lesson_status(str(body.get("lesson_id") or ""), str(body.get("status") or "completed"), body.get("score_pct"))
                    platform.broadcast_threadsafe({"type": "memory_update", "memory": memory_store.get_full_dashboard_state()})
                    self._send_json(res); return
                if parsed.path == "/api/audio/default":
                    res = apply_default_audio_pactl(str(body.get("sink") or "").strip(), str(body.get("source") or "").strip(), bool(body.get("test_beep", True)))
                    if res.get("ok"):
                        if res.get("default_sink"):
                            platform.app.engine.speaker_online = True
                            platform.app.engine.speaker_name = res["default_sink"]
                        if res.get("default_source"):
                            platform.app.engine.mic_online = True
                            platform.app.engine.mic_name = res["default_source"]
                        platform.broadcast_threadsafe({"type": "toast", "message": "Default audio updated!"})
                    self._send_json(res); return
                if parsed.path == "/api/vision/analyze":
                    b64 = str(body.get("image_base64") or "")
                    mime = "image/jpeg"
                    if "," in b64 and b64.startswith("data:"):
                        hdr_p, b64 = b64.split(",", 1)
                        if ":" in hdr_p and ";" in hdr_p:
                            mime = hdr_p.split(":", 1)[1].split(";", 1)[0]
                    raw_img = base64.b64decode(b64)
                    res = analyze_sensor_image(
                        raw_img,
                        filename=str(body.get("filename") or "camera_capture.jpg"),
                        prog_lang=str(body.get("prog_lang") or platform.app.engine.prog_lang),
                        spoken_lang=platform.app.engine.spoken_lang,
                        source=str(body.get("source") or "browser_camera"),
                        mime_type=mime,
                        session_id=platform.app.session_id,
                    )
                    if res.get("ok") and res.get("sensor"):
                        sen = res["sensor"]
                        if sen.get("sample_code"):
                            st = platform.app.engine.lcd.load_code_lesson(sen["sample_code"], prog_lang=sen.get("sample_lang", platform.app.engine.prog_lang), title=sen["sensor_name"], auto_play=True)
                            platform.broadcast_threadsafe({"type": "lcd_update", "lcd": st})
                        platform.broadcast_threadsafe({"type": "memory_update", "memory": memory_store.get_full_dashboard_state()})
                        platform.broadcast_threadsafe({"type": "toast", "message": f"Identified: {sen['sensor_name']} (Saved & Loaded on LCD!)"})
                        if body.get("speak_result") and res.get("coach_summary"):
                            platform.app.send_web_prompt(f"I just scanned {sen['sensor_name']} with Gemini Vision. Briefly introduce it, highlight its pros, cons, and main safety warning, and offer to walk through its {sen.get('sample_lang')} code line-by-line on the LCD.")
                    self._send_json(res); return
                if parsed.path == "/api/camera/capture":
                    ok, img_bytes, info_msg = capture_from_pi_camera()
                    if not ok or not img_bytes:
                        self._send_json({"ok": False, "error": info_msg}); return
                    res = analyze_sensor_image(
                        img_bytes,
                        filename=info_msg,
                        prog_lang=str(body.get("prog_lang") or platform.app.engine.prog_lang),
                        spoken_lang=platform.app.engine.spoken_lang,
                        source="pi_camera",
                        mime_type="image/jpeg",
                        session_id=platform.app.session_id,
                    )
                    if res.get("ok") and res.get("sensor"):
                        sen = res["sensor"]
                        if sen.get("sample_code"):
                            st = platform.app.engine.lcd.load_code_lesson(sen["sample_code"], prog_lang=sen.get("sample_lang", platform.app.engine.prog_lang), title=sen["sensor_name"], auto_play=True)
                            platform.broadcast_threadsafe({"type": "lcd_update", "lcd": st})
                        platform.broadcast_threadsafe({"type": "memory_update", "memory": memory_store.get_full_dashboard_state()})
                        platform.broadcast_threadsafe({"type": "toast", "message": f"Pi Camera Identified: {sen['sensor_name']}!"})
                    self._send_json(res); return
                self._send_json({"error": "Not found"}, 404)

        self.httpd = ThreadingHTTPServer(("0.0.0.0", self.http_port), Handler)
        threading.Thread(target=self.httpd.serve_forever, name="SensorCoachHTTP", daemon=True).start()
        print(f"[WEB] Dashboard ready on http://{get_lan_ip()}:{self.http_port}/ (and http://localhost:{self.http_port}/)", flush=True)

    async def _ws_handler(self, websocket) -> None:
        self.ws_clients.add(websocket)
        try:
            await websocket.send(json.dumps({"type": "init", "payload": self.get_full_state()}, ensure_ascii=False))
            async for raw in websocket:
                try: cmd = json.loads(raw)
                except Exception: continue
                res = self.execute_command(cmd)
                await websocket.send(json.dumps({"type": "command_result", "result": res}, ensure_ascii=False))
        except Exception:
            pass
        finally:
            self.ws_clients.discard(websocket)

    async def run_ws_and_broadcaster(self, stop_event: asyncio.Event) -> None:
        async def broadcaster():
            tick = 0
            while not stop_event.is_set():
                await asyncio.sleep(0.5)
                tick += 1
                snap = self.app.engine.get_snapshot()
                if not snap:
                    continue
                self.telemetry_ring.append(snap)
                if tick % 12 == 0:
                    try: memory_store.log_telemetry(self.app.session_id, snap)
                    except Exception: pass
                if self.ws_clients:
                    await self.broadcast({"type": "telemetry", "data": snap, "voice": self.app.get_voice_status()})

        bc_task = asyncio.create_task(broadcaster())
        try:
            if websockets is not None:
                print(f"[WS] Live WebSocket listening on ws://0.0.0.0:{self.ws_port}", flush=True)
                async with websockets.serve(self._ws_handler, "0.0.0.0", self.ws_port, ping_interval=20, ping_timeout=20):
                    await stop_event.wait()
            else:
                await stop_event.wait()
        finally:
            bc_task.cancel()
            await asyncio.gather(bc_task, return_exceptions=True)

    def stop_http(self) -> None:
        if self.httpd is not None:
            try: self.httpd.shutdown(); self.httpd.server_close()
            except Exception: pass
