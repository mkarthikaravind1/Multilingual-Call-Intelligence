import asyncio
import os
import glob
import time
import sqlite3
import numpy as np
import soundfile as sf
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, JSONResponse
from faster_whisper import WhisperModel

app = FastAPI(title="Hive Crest Tech - Telephony Intelligence")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
REC_DIR = os.environ.get("REC_DIR", os.path.join(BASE_DIR, "recordings"))
STATIC_DIR = os.path.join(BASE_DIR, "static")
os.makedirs(REC_DIR, exist_ok=True)
os.makedirs(STATIC_DIR, exist_ok=True)

if os.path.exists(REC_DIR):
    app.mount("/recordings", StaticFiles(directory=REC_DIR), name="recordings")

DB_PATH = os.path.join(BASE_DIR, "telephony.db")
def init_db():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute('''
        CREATE TABLE IF NOT EXISTS calls (
            call_id TEXT PRIMARY KEY,
            caller TEXT,
            receiver TEXT,
            start_time TEXT,
            end_time TEXT,
            duration REAL,
            recording_path TEXT,
            transcript TEXT,
            status TEXT
        )
    ''')
    conn.commit()
    conn.close()

init_db()

print("[ASR] Loading multilingual Faster-Whisper model...")
try:
    asr_model = WhisperModel("base", device="cpu", compute_type="int8")
    print("[ASR] Model loaded successfully.")
except Exception as e:
    print(f"[ASR] Warning: Could not pre-load model: {e}")
    asr_model = None

class ConnectionManager:
    def __init__(self):
        self.active_connections: list[WebSocket] = []

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)

    async def broadcast(self, message: dict):
        for connection in self.active_connections:
            try:
                await connection.send_json(message)
            except Exception:
                pass

manager = ConnectionManager()

active_call_state = {
    "active": False,
    "call_id": None,
    "transcripts": []
}

async def monitor_live_audio():
    while True:
        raw_files = glob.glob(os.path.join(REC_DIR, "*_customer.raw"))
        for raw_path in raw_files:
            call_id = os.path.basename(raw_path).replace("_customer.raw", "")
            if os.path.exists(raw_path) and asr_model:
                file_size = os.path.getsize(raw_path)
                if file_size > 32000:
                    try:
                        with open(raw_path, "rb") as f:
                            raw_data = f.read()
                        
                        audio_np = np.frombuffer(raw_data, dtype=np.int16).astype(np.float32) / 32768.0
                        chunk_samples = min(len(audio_np), 8000 * 5)
                        audio_chunk = audio_np[-chunk_samples:]
                        
                        segments, info = asr_model.transcribe(audio_chunk, beam_size=1, language=None)
                        text = " ".join([seg.text.strip() for seg in segments if seg.text.strip()])
                        
                        if text:
                            event = {
                                "type": "transcript",
                                "call_id": call_id,
                                "speaker": "Customer (1001)",
                                "language": info.language,
                                "text": text,
                                "timestamp": time.strftime("%H:%M:%S")
                            }
                            await manager.broadcast(event)
                    except Exception:
                        pass
        await asyncio.sleep(2.0)

@app.on_event("startup")
async def startup_event():
    asyncio.create_task(monitor_live_audio())

@app.websocket("/ws/live")
async def websocket_endpoint(websocket: WebSocket):
    await manager.connect(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket)

@app.get("/call/status")
def get_status():
    return active_call_state

@app.get("/call/history")
def get_history():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT * FROM calls ORDER BY start_time DESC LIMIT 20")
    rows = cur.fetchall()
    conn.close()
    return [{"call_id": r[0], "caller": r[1], "receiver": r[2], "start_time": r[3], "duration": r[5], "transcript": r[7]} for r in rows]

@app.get("/", response_class=HTMLResponse)
def get_dashboard():
    index_path = os.path.join(STATIC_DIR, "index.html")
    if os.path.exists(index_path):
        with open(index_path, "r") as f:
            return f.read()
    return "<h1>Hive Crest Tech Telephony Service Active</h1>"

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
