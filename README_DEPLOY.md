# SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM Sensor & Coding Coach — Complete Raspberry Pi Zero 2 W Deployment

## Architecture & Included Files (13 Clean Files)
1. `config.py` — Full settings, 4-language curriculum (Python, C++, Arduino, MicroPython), I2C LCD config, Gemini Live/Vision models & Wake Words.
2. `memory_store.py` — Local SQLite WAL database (`sensor_coach_memory.sqlite3`) storing curriculum progress (A1..C1), learned sensors (pros, cons, pinout, warnings), language-tagged code logs, voice quizzes, and conversation transcripts.
3. `lcd_controller.py` — Real PCF8574 I2C 16x2/20x4 LCD driver (`0x27`/`0x3F`) + slow line-by-line code player with Repeat/Next/Pace control & live virtual web mirror.
4. `generate_dataset.py` — Generates the 8-Class Sensor Electrical/Signal & Wiring Fault dataset (`120,000` rows by default, Pi Zero 2 W friendly).
5. `train_model.py` — Trains the 8-Class RandomForestClassifier, compiles **Fast-Forest (`models/fast_forest.py`, < 0.3 ms inference)**, and exports Confusion Matrices (8-Class & Binary), Classification Reports, and **9 High-DPI PNG Charts**.
6. `vision_sensor_ai.py` — Multi-source Gemini Vision sensor scanner (Mobile/Laptop Camera, Raspberry Pi Camera, or File Upload) that auto-saves pros, cons, pinout, safety warnings & starter code.
7. `core_engine.py` — Background Fast-Forest Edge AI inference engine, 8-state interactive simulator, Manual Signal Lab & I2C hardware scanner.
8. `coach_web.py` — HTTP Dashboard (`:8080`), WebSocket (`:8765`), Vision API, LCD API, Curriculum API, PipeWire Web Audio Switcher, **7-Sheet Excel Export (.xlsx)** & **Printable PDF Export (.pdf)**.
9. `coach_live.py` — Main runner with Gemini Live real-time voice coach, Standby wake-word mode (`--voice-mode wake`), proactive lesson/quiz mentor, full LCD/sensor/curriculum function tools, and Pi Zero 2 W safe drop-oldest audio.
10. `index.html` — Modern dark glassmorphic 5-tab dashboard with Prototype Hardware Box, Live Virtual LCD Mirror, 3-Source Vision Scanner, Curriculum A1..C1 Roadmap, Manual Signal Lab, and Confusion Matrix + 9-Chart Gallery.
11. `setup_audio_pi.sh` & `run_coach.sh` & `requirements.txt` — One-command Raspberry Pi PipeWire/Bluetooth setup and launcher.

## Quick Setup on Raspberry Pi Zero 2 W
```bash
unzip nextronic-sensor-coding-coach-complete.zip -d ~
cd ~/nextronic-sensor-coding-coach
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Set your Gemini API key (for Gemini Live Voice + Gemini Vision)
echo 'GEMINI_API_KEY="YOUR_API_KEY_HERE"' > .env

# 1) Generate dataset & train Edge AI model (<0.3 ms Fast-Forest + Confusion Matrix + 9 Charts)
python3 generate_dataset.py
python3 train_model.py

# 2) Setup PipeWire Bluetooth audio & I2C permissions (once, then reboot)
bash setup_audio_pi.sh
sudo reboot
```

## Run After Reboot
```bash
cd ~/nextronic-sensor-coding-coach
# Optional: connect Bluetooth headset
bluetoothctl connect <HEADSET_MAC>
# Launch in Live Voice Mode (or add --voice-mode wake for Standby Wake Mode)
bash run_coach.sh
```
Open on laptop or phone: `http://<PI_IP>:8080/`
