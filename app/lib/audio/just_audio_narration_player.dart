import 'dart:async';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:just_audio/just_audio.dart';

import '../tour/resume_point.dart';
import 'audio_focus.dart';
import 'audio_interruptions.dart';
import 'narration_player.dart';

class JustAudioNarrationPlayer implements NarrationPlayer {
  /// [fileName]：暫存音檔的名字。介紹與問答各用一個播放器，檔名要分開才不會互相覆蓋。
  JustAudioNarrationPlayer({
    this.fileName = 'buddy_narration.wav',
    AudioInterruptions? interruptions,
    Future<bool> Function()? activateFocus,
    Future<void> Function()? releaseFocus,
    this.grace = const Duration(seconds: 5),
    this.retryEvery = const Duration(minutes: 1),
    this.stepTimeout = const Duration(seconds: 10),
  }) : _interruptions = interruptions ?? AudioInterruptions(),
       _activateFocus = activateFocus ?? activateAudioFocus,
       _releaseFocus = releaseFocus ?? releaseAudioFocus {
    _subscriptions = [
      _interruptions.changes.listen(
        (began) => began ? _onInterrupted() : unawaited(_start()),
      ),
      // 可能是耳機斷線：先停住，確認還在才接著播（真的斷線時旅程會叫我們暫停）
      _interruptions.routeChecks.listen(
        (checking) => checking ? _halt() : unawaited(_start()),
      ),
    ];
  }

  final String fileName;

  /// 該播完的時間之後再等多久；還沒播完就當作被系統停掉了，收尾讓下一段能播。
  final Duration grace;

  /// 不在中斷中卻啟用不了 audio session 時，多久再試一次。
  final Duration retryEvery;

  /// 載入、啟用 audio session、跳位置各自最多等多久：原生端可能一直不回應。
  final Duration stepTimeout;

  /// 啟用不了 audio session，試這麼多次就放棄這一段。
  static const _maxFailures = 3;

  /// 載入後讀不到音檔長度時，逾時保險用的長度（介紹約一兩分鐘）。
  static const _unknownLength = Duration(minutes: 5);

  final AudioInterruptions _interruptions;
  final Future<bool> Function() _activateFocus;
  final Future<void> Function() _releaseFocus;
  late final List<StreamSubscription<bool>> _subscriptions;

  // 中斷與 audio session 由這裡處理：just_audio 自己處理的話，沒有「可以接著播」的通知就
  // 永遠不會再播，而且 session 啟用不了時 play() 永遠不返回
  final AudioPlayer _player = AudioPlayer(
    handleInterruptions: false,
    handleAudioSessionActivation: false,
  );
  Completer<void>? _done;
  bool _paused = false;
  bool _stopped = false; // 這一次是被 stop() 打斷的
  bool _abandoned = false; // 這一次播不下去，放棄了
  bool _releaseOnStop = true; // 被 stop() 打斷時要不要釋放 audio focus
  int _plays = 0; // 第幾次播放；收尾時用來確認自己沒有被下一次取代
  bool _loaded = false; // 這一次的音檔載入好了
  Duration _from = Duration.zero; // 這一次從哪裡開始播
  int _starts = 0; // 第幾次開始播或接著播
  int _failures = 0; // 連續幾次啟用不了 audio session
  Future<void>? _releasing; // 最近一次釋放 audio focus
  List<double> _unitStarts = const [];
  Duration? _resumeAt; // 中斷後要從這裡接著播
  Timer? _timer; // 播放中＝逾時保險，啟用失敗＝下一次重試；暫停與中斷時沒有

  @override
  Future<bool> play(
    Uint8List wav, {
    required String title,
    Duration start = Duration.zero,
    List<double> unitStarts = const [],
    bool releaseFocus = true,
  }) async {
    // 一開始（寫檔之前）就把狀態立好：寫檔與載入的空檔 stop() 進來也要有效，
    // 不然那次打斷會被吞掉，介紹照樣播完
    final id = ++_plays;
    _timer?.cancel();
    _paused = false;
    _stopped = false;
    _abandoned = false;
    _releaseOnStop = true;
    _loaded = false;
    _from = start;
    _failures = 0;
    _unitStarts = unitStarts;
    _resumeAt = null;
    final done = _done = Completer<void>();
    final file = File('${Directory.systemTemp.path}/$fileName');
    final finished = _player.processingStateStream.listen((state) {
      if (state == ProcessingState.completed && !done.isCompleted) {
        done.complete();
      }
    });
    try {
      await file.writeAsBytes(wav, flush: true);
      if (!_stopped) {
        await _player.setFilePath(file.path).timeout(stepTimeout);
        if (start > Duration.zero && !_stopped) {
          await _player.seek(start).timeout(stepTimeout);
        }
        _loaded = true;
        // 寫檔與載入的空檔使用者可能已按暫停：此時不開始播，等 resume()
        unawaited(_start());
      }
      await done.future;
      return !_stopped && !_abandoned;
    } finally {
      if (_plays == id) _timer?.cancel();
      await finished.cancel();
      await _player.stop();
      // 被下一次播放取代了、或打斷的人說先別釋放（接著還有聲音要播）時，不恢復其他 App 的音量
      if (releaseFocus && _plays == id && _releaseOnStop) {
        await _release();
      }
      if (_plays == id) {
        _done = null;
        try {
          await file.delete();
        } on FileSystemException catch (error) {
          debugPrint('刪除暫存音檔失敗：$error');
        }
      }
    }
  }

  /// 開始播，或從中斷的地方接著播。現在不能出聲就什麼都不做，等能出聲時再被呼叫一次。
  Future<void> _start() async {
    final id = _plays;
    final attempt = ++_starts; // 按繼續和中斷結束可能同時來：只留最後一次
    final done = _done;
    // 等 audio session 或跳位置的時候，可能已經被暫停、停下、中斷或被下一次播放取代
    bool wanted() =>
        _plays == id &&
        attempt == _starts &&
        _loaded &&
        !_paused &&
        !_interruptions.interrupted &&
        !_interruptions.checkingRoute &&
        done != null &&
        !done.isCompleted;

    if (!wanted()) return;
    _timer?.cancel();
    final ready = await _prepare(wanted);
    if (!wanted()) {
      // 啟用的時候使用者按了暫停：pause() 已經釋放過，這裡再補一次
      if (ready && _plays == id && _paused) await _release();
      return;
    }
    if (!ready) {
      if (++_failures >= _maxFailures) return _abandon('啟用不了 audio session');
      return _schedule(retryEvery, () => unawaited(_start()));
    }
    _failures = 0;
    // play() 在暫停時就會回傳，所以不等它，改等「播完」或被 stop()
    unawaited(
      _player.play().catchError((Object error) => debugPrint('播放失敗：$error')),
    );
    final left = (_player.duration ?? _unknownLength) - _player.position;
    _schedule(left + grace, () => _abandon('時間到了還沒播完'));
  }

  /// 啟用 audio session，並跳到中斷後該接著播的地方。失敗或一直沒回應是 false。
  Future<bool> _prepare(bool Function() wanted) async {
    try {
      await _releasing; // 剛按過暫停：先等它放完，不然會把接下來的聲音掐掉
      if (!await _activateFocus().timeout(stepTimeout)) return false;
      final resumeAt = _resumeAt;
      if (resumeAt != null && wanted()) {
        await _player.seek(resumeAt).timeout(stepTimeout);
        if (wanted()) _resumeAt = null;
      }
      return true;
    } on Exception catch (error) {
      debugPrint('準備播放失敗：$error');
      return false;
    }
  }

  void _schedule(Duration after, void Function() action) {
    _timer?.cancel();
    _timer = Timer(after, action);
  }

  /// 收尾但不算播完，讓下一段能開始。
  void _abandon(String why) {
    debugPrint('放棄 $fileName：$why');
    _abandoned = true;
    _finish();
  }

  void _finish() {
    final done = _done;
    if (done != null && !done.isCompleted) done.complete();
  }

  bool get _underway => _loaded && _done?.isCompleted == false;

  /// 系統中斷：停下，記住從哪一句接著播。結束前不自己重試：我們的 session 可以和別人混音，
  /// 通話中也可能啟用得了，「啟用得了」不代表通話結束。
  void _onInterrupted() {
    if (!_underway || _paused) return; // 本來就沒有在播；恢復時從暫停的位置接
    _resumeAt ??= resumePoint(_player.position, _unitStarts);
    _halt();
  }

  void _halt() {
    if (!_underway) return;
    _timer?.cancel();
    unawaited(_player.pause());
  }

  @override
  Future<void> release() => _release();

  Future<void> _release() => _releasing = _releaseFocus();

  @override
  Future<void> pause() async {
    _paused = true;
    if (_done == null) return; // 沒有在播：別動 audio session，可能正在錄音或播別的
    _timer?.cancel();
    await _player.pause();
    if (!_paused) return; // 馬上又按了繼續
    // 暫停是「想安靜」：其他 App 的音量要先恢復，繼續時會重新啟用 session
    await _release();
  }

  @override
  Future<void> resume() async {
    _paused = false;
    unawaited(_start());
  }

  @override
  Duration get position =>
      // 載入好之前，播放器的位置還是上一個檔案的
      _done != null && !_loaded ? _from : _resumeAt ?? _player.position;

  @override
  Future<void> stop({bool releaseFocus = true}) async {
    _stopped = true;
    _releaseOnStop = releaseFocus;
    _finish();
    await _player.stop();
  }

  @override
  Future<void> dispose() async {
    _timer?.cancel();
    for (final subscription in _subscriptions) {
      await subscription.cancel();
    }
    await _player.dispose();
  }
}
