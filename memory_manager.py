#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Inspect/export the standalone SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM Sensor Coding Coach memory."""
from __future__ import annotations
import argparse, json
from pathlib import Path
import learning_store

def main() -> int:
    parser = argparse.ArgumentParser(description="SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM Coding Coach memory tools")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="Show local memory database counts")
    for name in ("lessons", "projects", "sessions", "scans"):
        item = sub.add_parser(name, help=f"Show saved {name}")
        item.add_argument("--limit", type=int, default=20)
    exp = sub.add_parser("export", help="Export local learning data to JSON")
    exp.add_argument("--output", default="data/nextronic_coding_coach_export.json")
    args = parser.parse_args()
    if args.command == "status":
        print(json.dumps(learning_store.status_report(), ensure_ascii=False, indent=2)); return 0
    if args.command == "export":
        output = Path(args.output)
        if not output.is_absolute(): output = Path(__file__).resolve().parent / output
        learning_store.export_json(output); print(f"Exported: {output}"); return 0
    table = {"lessons":"lessons", "projects":"code_projects", "sessions":"sessions", "scans":"component_scans"}[args.command]
    learning_store.init_db()
    with learning_store.connect() as conn:
        rows = conn.execute(f"SELECT * FROM {table} ORDER BY rowid DESC LIMIT ?", (max(1,min(200,args.limit)),)).fetchall()
    print(json.dumps([dict(r) for r in rows], ensure_ascii=False, indent=2)); return 0

if __name__ == "__main__": raise SystemExit(main())
