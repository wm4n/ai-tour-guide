"""VoiceStudio 後端的看管與合成。假後端是真的子程序，所以啟動、當掉、重啟都是真的發生。"""

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import numpy as np
import pytest

from buddy_host.speech.voice import ReferenceVoice
from buddy_host.speech.voicestudio import (
    BACKEND_ENV,
    LicenceNotAcceptedError,
    OmniVoiceSynthesizer,
    VoiceStudioError,
    VoiceStudioMissingError,
    VoiceStudioServer,
)

FAKE = Path(__file__).with_name("fake_voicestudio.py")


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class Backend:
    """一個假的 VoiceStudio 安裝，加上看它做了什麼的小工具。"""

    def __init__(self, root: Path):
        self.root = root
        self.port = free_port()
        self.servers: list[VoiceStudioServer] = []
        (root / "backend").mkdir(parents=True)
        shutil.copy(FAKE, root / "backend" / "main.py")
        python = root / ".venv" / "bin" / "python"
        python.parent.mkdir(parents=True)
        python.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
        python.chmod(0o755)

    def server(self, **options) -> VoiceStudioServer:
        options = {"ready_timeout": 10, "stop_timeout": 3, **options}
        server = VoiceStudioServer(
            self.root, port=self.port, log_path=self.root / "backend.log", **options
        )
        self.servers.append(server)
        return server

    def configure(self, *actions, **start) -> None:
        (self.root / "script.json").write_text(json.dumps(actions))
        (self.root / "start.json").write_text(json.dumps(start))

    def _lines(self, name: str) -> list[str]:
        path = self.root / name
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

    @property
    def starts(self) -> list[str]:
        return self._lines("starts.log")

    @property
    def requests(self) -> list[dict]:
        return [json.loads(line) for line in self._lines("requests.jsonl")]

    @property
    def generated(self) -> list[dict]:
        return [r["generate"] for r in self.requests if "generate" in r]


@pytest.fixture
def backend(tmp_path: Path):
    fake = Backend(tmp_path / "VoiceStudio")
    yield fake
    for server in fake.servers:
        server.close()
    for line in fake.starts:  # 刻意留下的孤兒程序也要收掉
        try:
            os.kill(int(line.split()[0]), signal.SIGKILL)
        except ProcessLookupError:
            pass


@pytest.fixture
def voice(tmp_path: Path) -> ReferenceVoice:
    wav = tmp_path / "ref.wav"
    wav.write_bytes(b"RIFF-fake")
    return ReferenceVoice(wav, "誰在訊號這邊", "M1", 1.2, engine="omnivoice")


def synthesizer(backend: Backend, voice: ReferenceVoice, **options) -> OmniVoiceSynthesizer:
    options = {"request_timeout": 5, "retry_delay": 0.05, **options}
    options.setdefault("first_timeout", options["request_timeout"])
    return OmniVoiceSynthesizer(voice, backend.server(), **options)


def wait_for_port(port: int) -> None:
    for _ in range(200):
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.05)
    raise AssertionError(f"port {port} 一直沒有人聽")


def alive(line: str) -> bool:
    """殭屍不算：假後端是測試行程的子程序，沒人收屍時會留下空殼。"""
    state = subprocess.run(
        ["ps", "-o", "stat=", "-p", line.split()[0]], capture_output=True, text=True
    ).stdout.strip()
    return bool(state) and not state.startswith("Z")


def test_it_starts_the_backend_and_returns_the_audio(backend, voice):
    synth = synthesizer(backend, voice)

    audio = synth.synthesize("等連上了。", 7)

    assert synth.sample_rate == 24000
    assert audio.dtype == np.float32
    np.testing.assert_allclose(audio, [0, 0.5, -0.5, 0], atol=1e-3)
    assert len(backend.starts) == 1
    assert backend.starts[0].endswith("offline=1")  # 絕不連外


def test_text_and_reference_reach_the_engine_in_simplified_chinese(backend, voice):
    """OmniVoice 讀繁體會唸歪（誰、連）。"""
    synthesizer(backend, voice).synthesize("誰等連上了。", 7)

    [sent] = backend.generated
    assert sent["text"] == "谁等连上了。"
    assert sent["ref_text"] == "谁在讯号这边"
    assert (sent["engine"], sent["language"]) == ("omnivoice", "Chinese")
    assert (sent["speed"], sent["seed"], sent["effect_preset"]) == ("1.2", "7", "raw")
    assert sent["ref_audio"] == "RIFF-fake"
    # 沒帶的參數會跟著桌面 App 的設定變
    assert (sent["num_step"], sent["postprocess_output"], sent["pronounce"]) == (
        "16",
        "true",
        "false",
    )


def test_each_clip_is_deleted_from_the_voicestudio_history(backend, voice):
    synthesizer(backend, voice).synthesize("你好。", 7)

    assert [r["delete"] for r in backend.requests if "delete" in r] == ["/history/clip1"]


def test_changing_voice_changes_the_reference_and_speed(backend, voice, tmp_path):
    synth = synthesizer(backend, voice)
    other = tmp_path / "other.wav"
    other.write_bytes(b"RIFF-other")

    synth.use_voice(ReferenceVoice(other, "另一個", "F3", 1.0, engine="omnivoice"))
    synth.synthesize("你好。", 7)

    [sent] = backend.generated
    assert (sent["ref_audio"], sent["ref_text"], sent["speed"]) == ("RIFF-other", "另一个", "1.0")


def test_a_backend_that_is_still_starting_is_waited_for(backend, voice):
    backend.configure(delay=0.6)

    assert len(synthesizer(backend, voice).synthesize("你好。", 7)) == 4
    assert len(backend.starts) == 1


def test_errors_right_after_start_are_retried_without_a_restart(backend, voice):
    """剛就緒時套件還沒載完，第一次請求會回 400。"""
    backend.configure(400, 400)

    assert len(synthesizer(backend, voice).synthesize("你好。", 7)) == 4
    assert len(backend.starts) == 1


def test_a_crash_in_the_middle_restarts_the_backend(backend, voice):
    synth = synthesizer(backend, voice)
    synth.synthesize("第一段。", 7)
    backend.configure("die")

    assert len(synth.synthesize("第二段。", 7)) == 4
    assert len(backend.starts) == 2
    assert [sent["text"] for sent in backend.generated] == ["第一段。", "第二段。", "第二段。"]


def test_a_hung_request_restarts_the_backend(backend, voice):
    backend.configure("hang")
    synth = synthesizer(backend, voice, request_timeout=0.5)

    assert len(synth.synthesize("你好。", 7)) == 4
    assert len(backend.starts) == 2
    assert not alive(backend.starts[0])


def test_repeated_server_errors_restart_the_backend_once(backend, voice):
    backend.configure(500, 500, 500)

    assert len(synthesizer(backend, voice).synthesize("你好。", 7)) == 4
    assert len(backend.starts) == 2


def test_it_gives_up_when_a_restart_does_not_help(backend, voice):
    """放棄要拋例外：主機既有的失敗退避會接手，不能一直卡在這一段。"""
    backend.configure(*[500] * 20)

    with pytest.raises(VoiceStudioError, match="500"):
        synthesizer(backend, voice).synthesize("你好。", 7)
    assert len(backend.starts) == 2


def test_rejected_requests_do_not_restart_the_backend(backend, voice):
    backend.configure(*[422] * 20)

    with pytest.raises(VoiceStudioError, match="422") as caught:
        synthesizer(backend, voice).synthesize("這間廟。", 7)
    assert "fake failure" in str(caught.value)
    # 錯誤會進日誌，要唸的原文不可以跟著進去；送去的是轉成簡體的
    assert "這間廟" not in str(caught.value) and "这间庙" not in str(caught.value)
    assert len(backend.starts) == 1


def test_an_unaccepted_licence_is_not_retried(backend, voice):
    backend.configure(403, 403)

    with pytest.raises(LicenceNotAcceptedError, match="接受"):
        synthesizer(backend, voice).synthesize("你好。", 7)
    assert len(backend.generated) == 1


def test_a_backend_that_dies_at_startup_fails_without_waiting(backend, voice):
    backend.configure(crash=True)
    started = time.monotonic()

    with pytest.raises(VoiceStudioError, match=r"backend\.log"):
        synthesizer(backend, voice).synthesize("你好。", 7)
    assert time.monotonic() - started < 8  # 沒有等滿就緒時限


def test_it_recovers_once_the_backend_can_start_again(backend, voice):
    backend.configure(crash=True)
    synth = synthesizer(backend, voice)
    with pytest.raises(VoiceStudioError):
        synth.synthesize("你好。", 7)

    backend.configure()

    assert len(synth.synthesize("你好。", 7)) == 4


def test_a_running_backend_is_shared_and_left_running(backend, voice):
    """主機開著時跑命令列工具：共用同一個後端，工具結束時不能把主機的關掉。"""
    synthesizer(backend, voice).synthesize("主機。", 7)
    tool = synthesizer(backend, voice)

    tool.synthesize("工具。", 7)
    tool.close()

    assert len(backend.starts) == 1
    assert alive(backend.starts[0])


@pytest.mark.skipif(not shutil.which("lsof"), reason="靠 lsof 找占著 port 的程序")
def test_a_hung_backend_left_by_an_earlier_host_is_replaced(backend, voice):
    """上次主機被強制結束，留下的後端還占著 port 而且卡住。"""
    synthesizer(backend, voice).synthesize("上次的主機。", 7)
    backend.configure("hang")

    assert len(synthesizer(backend, voice, request_timeout=0.5).synthesize("這次。", 7)) == 4
    assert len(backend.starts) == 2
    assert not alive(backend.starts[0])


def test_another_program_on_the_port_is_neither_used_nor_killed(backend, voice):
    class Other(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_):
            pass

    other = HTTPServer(("127.0.0.1", backend.port), Other)
    threading.Thread(target=other.serve_forever, daemon=True).start()
    try:
        with pytest.raises(VoiceStudioError, match="別的程式"):
            synthesizer(backend, voice).synthesize("你好。", 7)
    finally:
        other.shutdown()
        other.server_close()
    assert backend.starts == []


def test_a_backend_nobody_owns_any_more_is_stopped_on_close(backend, voice):
    """主機被強制結束留下的後端：這次沿用，結束時就要負責關掉，不然模型一直占著數 GB。"""
    if not shutil.which("lsof"):
        pytest.skip("靠 lsof 找占著 port 的程序")
    # 由一個馬上結束的程序啟動，後端就成了孤兒
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import subprocess, sys; subprocess.Popen(sys.argv[1:], start_new_session=True)",
            str(backend.root / ".venv/bin/python"),
            str(backend.root / "backend/main.py"),
        ],
        env={
            **os.environ,
            "OMNIVOICE_BIND_HOST": "127.0.0.1",
            "OMNIVOICE_PORT": str(backend.port),
        },
        check=True,
    )
    wait_for_port(backend.port)
    pid = backend.starts[0].split()[0]
    parent = subprocess.run(["ps", "-o", "ppid=", "-p", pid], capture_output=True, text=True)
    if parent.stdout.strip() != "1":
        pytest.skip("這台的孤兒程序不是由 1 號程序接手")
    synth = synthesizer(backend, voice)
    synth.synthesize("你好。", 7)

    synth.close()

    assert len(backend.starts) == 1
    assert not alive(backend.starts[0])


def test_a_stubborn_backend_is_killed_together_with_its_model_process(backend, voice):
    backend.configure(stubborn=True)
    server = backend.server(stop_timeout=0.3)
    server.ensure_ready()
    child = (backend.root / "child.pid").read_text()

    server.stop()

    assert not alive(backend.starts[0])
    assert not alive(child)


def test_stopping_never_kills_another_program_on_the_port(backend):
    other = subprocess.Popen(
        [sys.executable, "-m", "http.server", str(backend.port), "--bind", "127.0.0.1"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        wait_for_port(backend.port)

        backend.server().stop()

        assert other.poll() is None
    finally:
        other.kill()
        other.wait()


def test_a_backend_that_never_gets_ready_is_not_left_behind(backend):
    """留著的話，下一次會看到它還在「啟動中」，永遠等不到。"""
    backend.configure(delay=30)

    with pytest.raises(VoiceStudioError, match="沒有就緒"):
        backend.server(ready_timeout=1).ensure_ready()

    assert not alive(backend.starts[0])


def test_the_first_request_after_every_start_may_take_longer(backend, voice):
    """啟動後第一次要先載入模型；後端在兩次合成之間自己當掉也一樣。"""
    backend.configure("slow")
    synth = synthesizer(backend, voice, request_timeout=0.4, first_timeout=5)
    synth.synthesize("第一次。", 7)
    assert len(backend.starts) == 1

    os.kill(int(backend.starts[0].split()[0]), signal.SIGKILL)
    synth._server._process.wait()
    backend.configure("slow")
    synth.synthesize("自己當掉之後的第一次。", 7)
    assert len(backend.starts) == 2

    backend.configure("slow")
    synth.synthesize("載入之後就用一般的時限。", 7)
    assert len(backend.starts) == 3


def test_a_backend_that_cannot_be_executed_does_not_stop_the_host(backend, voice, caplog):
    (backend.root / ".venv/bin/python").chmod(0o644)

    synthesizer(backend, voice).warm_up()

    assert "VoiceStudio" in caplog.text


def test_closing_interrupts_the_wait_between_retries(backend, voice):
    backend.configure(*[500] * 20)
    synth = synthesizer(backend, voice, retry_delay=30)
    errors = []

    def speak():
        try:
            synth.synthesize("你好。", 7)
        except VoiceStudioError as error:
            errors.append(error)

    thread = threading.Thread(target=speak)
    thread.start()
    while not backend.generated:
        time.sleep(0.02)
    synth.close()
    thread.join(5)

    assert errors


def test_the_model_stays_loaded_between_syntheses():
    """VoiceStudio 有兩個閒置時限：後端自己的，和真正裝著模型的子程序的（預設只有 5 分鐘）。"""
    assert float(BACKEND_ENV["OMNIVOICE_IDLE_TIMEOUT_S"]) >= 86400
    assert float(BACKEND_ENV["OMNIVOICE_SIDECAR_IDLE_TIMEOUT_S"]) >= 86400


def test_closing_stops_the_backend_and_does_not_start_it_again(backend, voice):
    synth = synthesizer(backend, voice)
    synth.synthesize("你好。", 7)

    synth.close()

    assert not alive(backend.starts[0])
    with pytest.raises(VoiceStudioError):
        synth.synthesize("關機途中還在合成的那一段。", 7)
    assert len(backend.starts) == 1


def test_closing_does_not_wait_for_a_start_in_progress(backend, voice):
    backend.configure(delay=30)
    synth = synthesizer(backend, voice)
    errors = []

    def speak():
        try:
            synth.synthesize("你好。", 7)
        except VoiceStudioError as error:
            errors.append(error)

    thread = threading.Thread(target=speak)
    thread.start()
    while not backend.starts:
        time.sleep(0.02)
    started = time.monotonic()
    synth.close()
    thread.join(5)

    assert errors and time.monotonic() - started < 5
    assert not alive(backend.starts[0])


def test_missing_voicestudio_says_what_to_do(tmp_path, voice):
    server = VoiceStudioServer(tmp_path / "nope", port=free_port(), log_path=tmp_path / "log")

    with pytest.raises(VoiceStudioMissingError, match="speech_engine"):
        OmniVoiceSynthesizer(voice, server)


def test_warming_up_never_raises(backend, voice, caplog):
    """開機時後端起不來，主機照樣要開：之後每一段會再試。"""
    backend.configure(crash=True)

    synthesizer(backend, voice).warm_up()

    assert "VoiceStudio" in caplog.text


def test_an_unexpected_sample_rate_is_an_error(backend, voice):
    backend.configure(rate=16000)

    with pytest.raises(VoiceStudioError, match="16000"):
        synthesizer(backend, voice).synthesize("你好。", 7)
