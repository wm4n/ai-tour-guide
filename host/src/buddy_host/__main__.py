"""啟動 Buddy Host。

介紹準備器有兩種，都要明確指定，沒指定時旅程端點回 503：
- `--replay-dir`：重播先前做好的介紹，不呼叫 Claude，用來在桌上跑通 App 流程；
  問答也開放，但答案是固定的假答案（`qa.replay`）、語音是提示音。
- `--live`：真的寫稿與合成，同時開放問答；launchd 常駐服務用這個。每次呼叫都消耗 Claude Pro 額度，
  寫稿與問答共用每一趟與總共的次數上限，在 App 的設定頁調整（`llm.allowance`）。還沒調過時，
  每一趟取 `config.toml` 的 `max_llm_calls`（預設 40）。
- `--max-llm-calls N`：同上，但這次執行每一趟最多 N 次（在 App 改了就以 App 的為準）。
"""

import argparse
import dataclasses
import logging
import sys
from pathlib import Path

import uvicorn

from buddy_host import __version__
from buddy_host.app import create_app
from buddy_host.config import HostConfig, default_home, load_config
from buddy_host.llm.allowance import ClaudeAllowance
from buddy_host.llm.claude_cli import ClaudeSettings
from buddy_host.logs import configure_logging, hide_from_logs
from buddy_host.speech.phrases import warn_if_phrases_missing
from buddy_host.speech.voice import find_voice, read_current_voice, voice_key
from buddy_host.speech.voicestudio import VoiceStudioMissingError
from buddy_host.tour.journey import JourneyMemory
from buddy_host.tour.shelf import StoryShelf

logger = logging.getLogger("buddy_host.main")  # 以 python -m 執行時 __name__ 是 __main__

PERSONA = Path(__file__).resolve().parents[2] / "config" / "buddy.md"
DAY = 24 * 3600
QA_LATENCY_LOG = "qa-latency.jsonl"
QA_HISTORY = "qa-history.jsonl"
GOOGLE_KEY = "google-maps-key"  # 沒有這個檔也能用：找吃的就由 Claude 上網查
# 閒置連線要比 App 留得久（dart:io HttpClient 閒置 15 秒才關），讓 App 先關。uvicorn 預設 5 秒
# 正好撞上 App 每 5 秒的輪詢：App 拿剛被主機關掉的連線送出，就會斷線
KEEP_ALIVE_SECONDS = 30


def read_google_key(home: Path) -> str | None:
    """查店家的金鑰：只在主機，不進設定檔、日誌與 App。"""
    try:
        key = (home / GOOGLE_KEY).read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as error:
        logger.warning("讀不到 %s：%s", GOOGLE_KEY, type(error).__name__)
        return None
    if key:
        hide_from_logs(key)
    return key or None


def open_photo_store():
    """拍照提問的照片存放處（在 repo 外、有保留期限）；啟動時順便清掉過期的。"""
    from buddy_host.qa.photos import PhotoStore

    store = PhotoStore(default_home() / "photos")
    store.purge()
    return store


def build_real_services(allowance: ClaudeAllowance, config: HostConfig, journey: JourneyMemory):
    """回傳（介紹準備器, 問答服務的工廠, 換聲音, 結束時要做的事）。

    介紹與問答共用同一個有上限的 Claude 客戶端，這一趟用了幾次記在旅程記憶裡。
    """
    import httpx2
    import truststore

    from buddy_host.llm.budget import BudgetedLlm
    from buddy_host.llm.claude_cli import ClaudeCliClient
    from buddy_host.llm.usage_log import UsageLog
    from buddy_host.narration.preparer import AreaPreparer
    from buddy_host.places.cache import JsonCache
    from buddy_host.places.eateries import EateryFinder
    from buddy_host.places.fetch import RetryingHttp
    from buddy_host.places.google_allowance import GoogleAllowance
    from buddy_host.places.overpass import OverpassClient
    from buddy_host.places.sights import SightFinder
    from buddy_host.places.whereabouts import WhereaboutsFinder
    from buddy_host.places.wikipedia import WikipediaClient
    from buddy_host.qa.history import QaHistory
    from buddy_host.qa.service import QaService
    from buddy_host.speech.engines import WhisperRecognizer, create_synthesizer
    from buddy_host.speech.pipeline import PipelineConfig, SpeechPipeline
    from buddy_host.speech.scheduler import SpeechScheduler
    from buddy_host.speech.voice import load_reference

    truststore.inject_into_ssl()
    home = default_home()
    # 介紹與問答共用同一顆 GPU 與同一組模型：問答優先，介紹在合成單位之間讓路
    voice = load_reference(home / "voice" / config.voice, config.speech_engine)
    synthesizer = create_synthesizer(voice)
    speech = SpeechScheduler(
        SpeechPipeline(
            synthesizer,
            WhisperRecognizer(home / "cache" / "whisper"),
            PipelineConfig(answer_max_pause_seconds=voice.answer_max_pause_seconds),
        )
    )
    http = RetryingHttp(httpx2.AsyncClient(timeout=30))
    llm = BudgetedLlm(
        ClaudeCliClient(ClaudeSettings.for_home(home)), allowance=allowance, counter=journey
    )
    preparer = AreaPreparer(
        OverpassClient(http, JsonCache(home / "cache" / "overpass", DAY)),
        WikipediaClient(http, JsonCache(home / "cache" / "wikipedia", 7 * DAY)),
        llm,
        speech.narration,
        persona_path=PERSONA,
        out_dir=home / "out" / "narrations",
        voice_key=voice.key,
        whereabouts=WhereaboutsFinder(http, JsonCache(home / "cache" / "whereabouts", 30 * DAY)),
    )

    google_key = read_google_key(home)

    def answerer(quota, journey):
        service = QaService(
            llm,
            preparer,
            speech.answers,
            persona_path=PERSONA,
            out_dir=home / "out" / "answers",
            quota=quota,
            journey=journey,
            latency_log=UsageLog(home / QA_LATENCY_LOG),
            photos=open_photo_store(),
            history=QaHistory(home / QA_HISTORY),
            sights=SightFinder(http, JsonCache(home / "cache" / "sights", DAY)),
            eateries=EateryFinder(http, google_key, GoogleAllowance(home)) if google_key else None,
        )
        service.purge_expired()
        service.clear_stored_audio()  # 上次執行留下的答案音檔
        return service

    # 合成器在下一個合成單位才換；介紹的聲音鍵（音檔放哪個聲音底下）由旅程跟著換
    return preparer, answerer, speech.change_voice, synthesizer.close


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="buddy_host")
    parser.add_argument("--replay-dir", type=Path, help="重播這個資料夾裡的介紹，不呼叫 Claude")
    parser.add_argument(
        "--live",
        action="store_true",
        help="真實準備與問答，次數上限在 App 調整（常駐服務用這個）",
    )
    parser.add_argument(
        "--max-llm-calls",
        type=int,
        help="真實準備時每一趟 Claude 呼叫次數的上限（每次都耗額度）；只在這次執行有效",
    )
    return parser


def check_exclusive(args: argparse.Namespace) -> None:
    if args.replay_dir and (args.live or args.max_llm_calls is not None):
        sys.exit("--replay-dir 與 --live／--max-llm-calls 擇一")


def uses_claude(args: argparse.Namespace) -> bool:
    """不帶旗標時維持閒置，不會不小心開始耗額度。"""
    return args.live or args.max_llm_calls is not None


def ensure_bindable(host: str, port: int) -> None:
    """綁不到就立刻結束，不要先載入語音模型。

    launchd 常駐時，開機那段 Tailscale 還沒拿到位址，主機會一直綁不到、每 10 秒重啟一次；
    若每次都先載完模型才失敗，就會白耗 GPU、log 一直長大。設定與 uvicorn 一樣用 SO_REUSEADDR。
    """
    import socket

    try:
        family, kind, proto, _, address = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)[0]
        with socket.socket(family, kind, proto) as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(address)
    except OSError as error:
        logger.error(
            "綁不到 %s:%d（%s）；開機時 Tailscale 可能還沒拿到位址，"
            "launchd 會再重試；也可能是 port 已被另一個主機占用（scripts/host-service.sh status）",
            host,
            port,
            error,
        )
        sys.exit(1)


def main() -> None:
    args = build_parser().parse_args()
    check_exclusive(args)

    home = default_home()
    configure_logging(home)  # 最先做：設定檔寫壞這類啟動失敗也要留下時間與原因
    config = load_config()
    if config.token:
        hide_from_logs(config.token)
    ensure_bindable(config.listen_host, config.listen_port)
    # App 最後選的聲音（voice/current）優先於 config.toml；只在這裡解析一次
    config = dataclasses.replace(config, voice=read_current_voice(home, config.voice))
    warn_if_phrases_missing(home, config.voice, config.speech_engine)
    # 重播模式只在桌上跑通流程，不寫進真實的「講過哪些地方」
    journey = JourneyMemory(None if args.replay_dir else home / "journey.json")
    allowance = ClaudeAllowance(
        None if args.replay_dir else home,
        per_trip=config.max_llm_calls,
        this_run=args.max_llm_calls,
    )
    shelf = StoryShelf(None if args.replay_dir else home / "shelf")
    preparer = None
    answerer = None
    change_voice = None
    on_shutdown = None
    if args.replay_dir:
        from buddy_host.qa.replay import CannedLlm, NoNearby, ToneSpeech
        from buddy_host.qa.service import QaService
        from buddy_host.tour.replay import ReplayPreparer

        profile = find_voice(home / "voice", config.voice, config.speech_engine)
        preparer = ReplayPreparer(
            args.replay_dir,
            voice_key=(
                profile.key if profile else voice_key(config.voice, 1.0, config.speech_engine)
            ),
        )

        def answerer(quota, journey):
            service = QaService(
                CannedLlm(),
                NoNearby(),
                ToneSpeech(),
                persona_path=PERSONA,
                out_dir=default_home() / "out" / "answers-replay",
                quota=quota,
                journey=journey,
                photos=open_photo_store(),
            )
            service.clear_stored_audio()
            return service

    elif uses_claude(args):
        try:
            preparer, answerer, change_voice, on_shutdown = build_real_services(
                allowance, config, journey
            )
        except VoiceStudioMissingError as error:
            logger.error("%s", error)
            sys.exit(1)

    limits = f"每趟上限 {allowance.per_trip} 次、累計 {allowance.total_used}/{allowance.total}"
    logger.info(
        "主機啟動：版本 %s，%s，聲音 %s（%s）",
        __version__,
        "重播模式" if args.replay_dir else f"Claude {limits}" if preparer else "閒置模式",
        config.voice,
        config.speech_engine,
    )
    app = create_app(
        config,
        preparer,
        usage_log_path=ClaudeSettings.for_home(home).usage_log_path,
        reports_dir=home / "out" / "reports",
        qa_latency_log_path=home / QA_LATENCY_LOG,
        journey=journey,
        shelf=shelf,
        allowance=allowance,
        answerer_factory=answerer,
        on_voice_change=change_voice,
        on_shutdown=on_shutdown,
    )
    uvicorn.run(
        app,
        host=config.listen_host,
        port=config.listen_port,
        timeout_keep_alive=KEEP_ALIVE_SECONDS,
        log_config=None,  # 用我們的格式（logs.py）；uvicorn 預設的沒有時間
    )


if __name__ == "__main__":
    main()
