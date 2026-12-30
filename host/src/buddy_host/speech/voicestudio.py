"""OmniVoice：透過這台 Mac 上的 VoiceStudio 合成。

VoiceStudio 附的後端可以單獨執行，不必開桌面 App；由主機啟動、看管、當掉時重啟。
只在本機：綁 127.0.0.1，而且不准引擎連外（`HF_HUB_OFFLINE`）。

模型授權是非商用，要由使用者自己在 VoiceStudio 裡接受；紀錄在 VoiceStudio 自己的資料夾，
所以後端用它預設的資料夾，這裡不代為接受。
"""

import atexit
import io
import logging
import os
import shutil
import signal
import subprocess
import threading
import time
import wave
from pathlib import Path

import httpx2
import numpy as np
from opencc import OpenCC

from buddy_host.speech.voice import ReferenceVoice

logger = logging.getLogger(__name__)

PROJECT = Path.home() / "Library/Application Support/VoiceStudio/runtime/project"
HOST = "127.0.0.1"
PORT = 3911  # 桌面 App 用 3900，兩邊可以同時開
MARKER_HEADER = "x-omnivoice-backend"  # VoiceStudio 的每個回應都有；用來認出占著 port 的是誰
SAMPLE_RATE = 24000
MAX_LOG_BYTES = 10 * 1024 * 1024
BACKEND_ENV = {
    "OMNIVOICE_BIND_HOST": HOST,
    "OMNIVOICE_MCP_DISABLE": "1",
    "OMNIVOICE_PRELOAD_CAPTURE_ASR": "0",
    "OMNIVOICE_PRELOAD_WATERMARK": "0",
    # 整趟都不卸載模型，不然久坐後的第一題要多等十幾秒。有兩個時限：後端自己的（預設 15 分鐘），
    # 和裝著模型的子程序的（預設 5 分鐘，Mac 上模型其實在這裡）
    "OMNIVOICE_IDLE_TIMEOUT_S": "86400",
    "OMNIVOICE_SIDECAR_IDLE_TIMEOUT_S": "86400",
    "OMNIVOICE_ANALYTICS_DISABLED": "1",
    "HF_HUB_OFFLINE": "1",
    "PYTHONDONTWRITEBYTECODE": "1",  # 不在 VoiceStudio 的資料夾裡留檔案
    "PYTHONUNBUFFERED": "1",
}
_T2S = OpenCC("t2s")


class VoiceStudioError(RuntimeError):
    pass


class VoiceStudioMissingError(VoiceStudioError):
    pass


class LicenceNotAcceptedError(VoiceStudioError):
    pass


class _BackendBrokenError(VoiceStudioError):
    """後端本身壞了（斷線、逾時、一直回 5xx）：重啟可能有用。"""


class VoiceStudioServer:
    """後端程序。已經有一個在跑（上次留下的、或另一個 buddy_host 工具開的）就共用，不重複載入模型。

    合成由一個執行緒依序呼叫；只有 `close()` 會從別的執行緒來。
    """

    def __init__(
        self,
        project: Path | None = None,
        *,
        log_path: Path,
        port: int = PORT,
        ready_timeout: float = 90,
        stop_timeout: float = 10,
    ):
        project = project or PROJECT
        self._python = project / ".venv" / "bin" / "python"
        self._main = project / "backend" / "main.py"
        self._log_path = log_path
        self._port = port
        self._ready_timeout = ready_timeout
        self._stop_timeout = stop_timeout
        self._process: subprocess.Popen | None = None
        self._lock = threading.Lock()  # 啟動與關閉不能交錯，否則會留下沒人管的程序
        self._closed = threading.Event()
        # trust_env=False：連自己這台不走系統代理
        self.http = httpx2.Client(base_url=f"http://{HOST}:{port}", trust_env=False)
        atexit.register(self.close)

    def check_installed(self) -> None:
        if not (self._python.is_file() and self._main.is_file()):
            raise VoiceStudioMissingError(
                "找不到 VoiceStudio 的後端。請照 docs/home-mac-setup.md 安裝，"
                '或在 config.toml 設 speech_engine = "kitten" 改用 KittenTTS 2'
            )

    def ensure_ready(self) -> bool:
        """沒在跑就啟動，等到可以接受請求。回傳這次是不是新啟動的（模型還沒載入）。"""
        deadline = time.monotonic() + self._ready_timeout
        started = False
        while not self._closed.is_set():
            state = self._state()
            if state == "ready":
                return started
            if state == "down" and not self._own_is_running():
                if started:
                    raise VoiceStudioError(f"VoiceStudio 後端一啟動就結束，見 {self._log_path}")
                self._start()
                started = True
            if time.monotonic() > deadline:
                self.stop()  # 卡住的不留著，下一次才會重新啟動
                raise VoiceStudioError(
                    f"VoiceStudio 後端 {self._ready_timeout:g} 秒內沒有就緒，見 {self._log_path}"
                )
            self._closed.wait(0.2)
        raise VoiceStudioError("主機正在結束，不再合成")

    def stop(self) -> None:
        """關掉占著 port 的後端，不論是不是自己啟動的；下次 `ensure_ready` 會重新啟動。"""
        with self._lock:
            self._stop_own()
        for pid in self._leftover_pids():
            logger.warning("關掉先前留下的 VoiceStudio 後端（pid %d）", pid)
            _stop_tree(pid, self._stop_timeout)

    def close(self) -> None:
        """主機結束時呼叫：關掉自己啟動的後端，之後不再啟動。

        沿用上次主機留下的（父程序已經不在），也由這裡關掉，不然模型會一直占著數 GB。
        剛好還有別的程式也在沿用它的話，那一方會自己重啟一個。
        """
        if self._closed.is_set():
            return
        self._closed.set()
        with self._lock:
            self._stop_own()
        for pid in self._leftover_pids():
            if _output("/bin/ps", "-o", "ppid=", "-p", str(pid)).strip() == "1":
                _stop_tree(pid, self._stop_timeout)

    def wait(self, seconds: float) -> None:
        """重試之間等一下；主機要結束時立刻放棄。"""
        if self._closed.wait(seconds):
            raise VoiceStudioError("主機正在結束，不再合成")

    def _state(self) -> str:
        try:
            response = self.http.get("/health", timeout=5)
        except httpx2.ConnectError:
            return "down"
        except httpx2.TransportError:
            return "starting"  # 連得上但沒有回應
        if MARKER_HEADER not in response.headers:
            raise VoiceStudioError(f"port {self._port} 被別的程式占用，VoiceStudio 後端無法啟動")
        return "ready" if response.status_code == 200 else "starting"

    def _own_is_running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def _start(self) -> None:
        self.check_installed()
        with self._lock:
            if self._closed.is_set():
                return
            self._log_path.parent.mkdir(parents=True, exist_ok=True)
            if self._log_path.exists() and self._log_path.stat().st_size > MAX_LOG_BYTES:
                os.replace(self._log_path, self._log_path.with_name(f"{self._log_path.name}.1"))
            logger.info("啟動 VoiceStudio 後端")
            with self._log_path.open("ab") as log:
                try:
                    # 不另開 process group：launchd 停主機時會把同一組的一起收掉
                    self._process = subprocess.Popen(
                        [str(self._python), str(self._main)],
                        cwd=self._main.parents[1],
                        env={**os.environ, **BACKEND_ENV, "OMNIVOICE_PORT": str(self._port)},
                        stdin=subprocess.DEVNULL,
                        stdout=log,
                        stderr=subprocess.STDOUT,
                    )
                except OSError as error:
                    raise VoiceStudioError(f"啟動不了 VoiceStudio 後端：{error}") from error

    def _stop_own(self) -> None:
        """（持有 `_lock`）"""
        process, self._process = self._process, None
        if process is None or process.poll() is not None:
            return
        _stop_tree(process.pid, self._stop_timeout, process)

    def _leftover_pids(self) -> list[int]:
        """占著 port 的程序裡，確定是這個 VoiceStudio 後端的（別的程式不能動）。"""
        lsof = shutil.which("lsof", path=f"{os.environ.get('PATH', '')}:/usr/sbin:/usr/bin")
        if lsof is None:
            return []
        listeners = _output(lsof, "-nP", "-t", f"-iTCP:{self._port}", "-sTCP:LISTEN")
        return [
            int(pid)
            for pid in listeners.split()
            if str(self._main) in _output("/bin/ps", "-ww", "-o", "command=", "-p", pid)
        ]


class OmniVoiceSynthesizer:
    sample_rate = SAMPLE_RATE

    def __init__(
        self,
        voice: ReferenceVoice,
        server: VoiceStudioServer,
        *,
        request_timeout: float = 45,
        first_timeout: float = 90,  # 啟動後第一次要先載入模型
        retry_delay: float = 4,
        tries: int = 3,
    ):
        server.check_installed()
        self._voice = voice
        self._server = server
        self._request_timeout = request_timeout
        self._first_timeout = max(first_timeout, request_timeout)
        self._loaded = False
        self._retry_delay = retry_delay
        self._tries = tries

    def use_voice(self, voice: ReferenceVoice) -> None:
        """參考錄音與語速每次請求都會帶，換掉就好。"""
        self._voice = voice

    def warm_up(self) -> None:
        """先把後端與模型載起來，第一段才不用多等十幾秒。失敗不擋主機啟動：之後每一段都會再試。"""
        try:
            self.synthesize("你好。", 1)
        except VoiceStudioError as error:
            logger.error("VoiceStudio 還不能合成，之後每一段會再試：%s", error)

    def close(self) -> None:
        self._server.close()

    def synthesize(self, text: str, seed: int) -> np.ndarray:
        """後端壞了就重啟、再試一次；還是不行才拋例外，交給主機既有的失敗退避。"""
        self._get_ready()
        try:
            return self._generate(text, seed)
        except _BackendBrokenError as error:
            logger.warning("%s，重新啟動後端再試一次", error)
        self._server.stop()
        self._get_ready()
        return self._generate(text, seed)

    def _get_ready(self) -> None:
        if self._server.ensure_ready():
            self._loaded = False

    def _generate(self, text: str, seed: int) -> np.ndarray:
        """剛就緒時套件還沒載完，會先回幾次 400，所以失敗的狀態碼隔一下再試。"""
        for left in reversed(range(self._tries)):
            response = self._post(text, seed)
            if response.status_code < 400:
                break
            # 有些錯誤會把送去的文字（轉成簡體的）原樣附回來
            detail = response.text.replace(_T2S.convert(text), "（原文）")
            message = f"VoiceStudio 回應 {response.status_code}：{detail[:200]}"
            if response.status_code == 403:
                raise LicenceNotAcceptedError(
                    f"{message}。請開啟 VoiceStudio，在模型目錄接受 OmniVoice 的授權"
                )
            if not left:
                broken = response.status_code >= 500
                raise _BackendBrokenError(message) if broken else VoiceStudioError(message)
            self._server.wait(self._retry_delay)
        self._loaded = True
        self._forget(response.headers.get("X-Audio-Id"))
        return _decode(response.content)

    def _post(self, text: str, seed: int) -> httpx2.Response:
        voice = self._voice
        fields = {
            "engine": "omnivoice",
            # OmniVoice 讀繁體會唸歪（誰、連），只有送進引擎的字轉簡體
            "text": _T2S.convert(text),
            "ref_text": _T2S.convert(voice.text),
            "language": "Chinese",
            "speed": str(voice.speed),
            "seed": str(seed),
            "effect_preset": "raw",
            # 沒帶的話會用桌面 App 裡的設定：在那邊調過，主機的聲音就跟著變
            "num_step": "16",
            "postprocess_output": "true",
            "pronounce": "false",
        }
        reference = {"ref_audio": ("ref.wav", voice.wav_path.read_bytes(), "audio/wav")}
        try:
            return self._server.http.post(
                "/generate",
                data=fields,
                files=reference,
                timeout=self._request_timeout if self._loaded else self._first_timeout,
            )
        except httpx2.TransportError as error:
            raise _BackendBrokenError(f"VoiceStudio 沒有回應（{type(error).__name__}）") from error

    def _forget(self, clip_id: str | None) -> None:
        """VoiceStudio 會留下每次合成的音檔；拿到就刪，不讓去過的地方堆在它的紀錄裡。"""
        if not clip_id:
            return
        try:
            self._server.http.delete(f"/history/{clip_id}", timeout=10).raise_for_status()
        except httpx2.HTTPError as error:
            logger.warning("刪不掉 VoiceStudio 的合成紀錄 %s：%s", clip_id, error)


def _decode(content: bytes) -> np.ndarray:
    try:
        with wave.open(io.BytesIO(content)) as wav:
            shape = (wav.getframerate(), wav.getnchannels(), wav.getsampwidth())
            pcm = wav.readframes(wav.getnframes())
    except (wave.Error, EOFError) as error:
        raise VoiceStudioError(f"VoiceStudio 回傳的不是 WAV：{error}") from error
    if shape != (SAMPLE_RATE, 1, 2):
        raise VoiceStudioError(f"VoiceStudio 回傳的音檔格式變了（取樣率、聲道、位元組）：{shape}")
    return np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768


def _output(*command: str) -> str:
    return subprocess.run(command, capture_output=True, text=True, check=False).stdout


def _descendants(pid: int) -> list[int]:
    children: dict[int, list[int]] = {}
    for line in _output("/bin/ps", "-axo", "pid=,ppid=").splitlines():
        child, parent = map(int, line.split())
        children.setdefault(parent, []).append(child)
    found, queue = [], [pid]
    while queue:
        below = children.get(queue.pop(), [])
        found += below
        queue += below
    return found


def _stop_tree(pid: int, timeout: float, process: subprocess.Popen | None = None) -> None:
    """請後端自己收尾，逾時才強制結束。模型在它的子程序裡（數 GB），卡住時也要一起收掉。"""
    pids = [pid, *_descendants(pid)]
    _signal(pid, signal.SIGTERM)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process is not None:
            process.poll()  # 收掉結束的子程序，不然它會一直看起來還在
        if not any(_signal(each, 0) for each in pids):
            return
        time.sleep(0.05)
    for each in pids:
        _signal(each, signal.SIGKILL)
    if process is not None:
        process.wait()


def _signal(pid: int, number: int) -> bool:
    """送訊號（0 只是看看還在不在）；程序已經結束就回傳 False。"""
    try:
        os.kill(pid, number)
    except ProcessLookupError:
        return False
    return True
