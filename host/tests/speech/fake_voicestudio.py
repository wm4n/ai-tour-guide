"""假的 VoiceStudio 後端：由 `VoiceStudioServer` 當成真的程序啟動（只用標準函式庫）。

行為由旁邊的檔案決定，測試可以在程序開著時改：
- `script.json`：每次 /generate 依序拿一個動作，用完就是正常回應。動作：狀態碼（400／403／500）、
  "die"（回應前整個程序結束）、"hang"（不回應）、"slow"（一秒後才正常回應）。
- `start.json`：{"delay": 秒} 就緒前先回 503；{"crash": true} 一啟動就結束；
  {"stubborn": true} 不理會 SIGTERM，還帶著一個子程序（pid 寫進 `child.pid`）。
收到的請求寫進 `requests.jsonl`，每次啟動在 `starts.log` 加一行 pid。
"""

import io
import json
import os
import re
import signal
import struct
import subprocess
import sys
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

STATE = Path(__file__).resolve().parents[1]
STARTED = time.monotonic()


def read(name, default):
    path = STATE / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def record(entry):
    with (STATE / "requests.jsonl").open("a", encoding="utf-8") as log:
        log.write(json.dumps(entry, ensure_ascii=False) + "\n")


def wav(rate):
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(struct.pack("<4h", 0, 16384, -16384, 0))
    return out.getvalue()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, status, body=b"{}", **headers):
        self.send_response(status)
        self.send_header("x-omnivoice-backend", "0.0-fake")
        self.send_header("Content-Length", str(len(body)))
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        ready = time.monotonic() - STARTED >= read("start.json", {}).get("delay", 0)
        self.reply(200 if ready else 503, b'{"status":"ok"}' if ready else b'{"status":"starting"}')

    def do_DELETE(self):
        record({"delete": self.path, "pid": os.getpid()})
        self.reply(200)

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        fields = {
            name.decode(): value.decode("utf-8", "replace")
            for name, value in re.findall(
                rb'name="(\w+)"(?:; filename="[^"]*")?\r\n(?:[^\r\n]+\r\n)*\r\n(.*?)\r\n--',
                body,
                re.S,
            )
        }
        record({"generate": fields, "pid": os.getpid()})
        script = read("script.json", [])
        action = script.pop(0) if script else None
        (STATE / "script.json").write_text(json.dumps(script), encoding="utf-8")
        if action == "die":
            os._exit(9)
        if action == "hang":
            time.sleep(60)
        if action == "slow":
            time.sleep(1)
        if isinstance(action, int):
            # 和 FastAPI 的 422 一樣，把收到的內容附回來
            detail = {"detail": "fake failure", "input": fields.get("text", "")}
            self.reply(action, json.dumps(detail, ensure_ascii=False).encode())
            return
        self.reply(200, wav(read("start.json", {}).get("rate", 24000)), X_Audio_Id="clip1")


if __name__ == "__main__":
    with (STATE / "starts.log").open("a") as log:
        log.write(f"{os.getpid()} offline={os.environ.get('HF_HUB_OFFLINE')}\n")
    if read("start.json", {}).get("crash"):
        sys.exit(3)
    if read("start.json", {}).get("stubborn"):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        child = subprocess.Popen(["sleep", "60"])
        (STATE / "child.pid").write_text(str(child.pid))
    ThreadingHTTPServer(
        (os.environ["OMNIVOICE_BIND_HOST"], int(os.environ["OMNIVOICE_PORT"])), Handler
    ).serve_forever()
