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
    this.loadTimeout = const Duration(seconds: 10),
  }) : _interruptions = interruptions ?? AudioInterruptions(),
       _activateFocus = activateFocus ?? activateAudioFocus,
       _releaseFocus = releaseFocus ?? releaseAudioFocus {
    _interruptionChanges = _interruptions.changes.listen(
      (began) => began ? _onInterrupted() : _onInterruptionEnded(),
    );
  }

  final String fileName;

  /// 該播完的時間之後再等多久；還沒播完就當作被系統停掉了，收尾讓下一段能播。
  final Duration grace;

  /// 中斷沒有通知結束（iOS 不保證會通知）、或 audio session 啟用不了時，多久再試一次。
  final Duration retryEvery;
  final Duration loadTimeout;

  /// 不在中斷中卻啟用不了 audio session，試這麼多次就放棄這一段。
  static const _maxActivations = 3;

  /// 載入後讀不到音檔長度時，逾時保險用的長度（介紹約一兩分鐘）。
  static const _unknownLength = Duration(minutes: 5);

  final AudioInterruptions _interruptions;
  final Future<bool> Function() _activateFocus;
  final Future<void> Function() _releaseFocus;
  late final StreamSubscription<bool> _interruptionChanges;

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
  bool _held = false; // 系統不讓播：等中斷結束或下一次重試
  int _activations = 0; // 連續幾次啟用不了 audio session
  List<double> _unitStarts = const [];
  Duration? _resumeAt; // 中斷後要從這裡接著播
  Timer? _timer; // 播放中＝逾時保險，等待中＝下一次重試；使用者暫停時沒有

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
    _held = false;
    _activations = 0;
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
        await _player.setFilePath(file.path).timeout(loadTimeout);
        if (start > Duration.zero && !_stopped) await _player.seek(start);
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
        await _releaseFocus();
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

  /// 開始播，或從中斷的地方接著播。[retry]：中斷還沒通知結束也試試看。
  Future<void> _start({bool retry = false}) async {
    final id = _plays;
    final done = _done;
    // 等 audio session 或跳位置的時候，可能已經被暫停、停下、中斷或被下一次播放取代
    bool wanted() =>
        _plays == id &&
        _loaded &&
        !_paused &&
        !_held &&
        done != null &&
        !done.isCompleted;

    _held = false;
    if (!wanted()) return;
    if (_interruptions.interrupted && !retry) return _hold();
    if (!await _activated()) {
      if (!wanted()) return;
      if (!_interruptions.interrupted && ++_activations >= _maxActivations) {
        return _abandon('啟用不了 audio session');
      }
      return _hold();
    }
    if (!wanted()) {
      // 啟用的時候使用者按了暫停：pause() 已經釋放過，這裡再補一次
      if (_plays == id && _paused) await _releaseFocus();
      return;
    }
    _activations = 0;
    _interruptions.end(); // 啟用得了就是結束了；沒收到通知時由這裡告訴其他播放器
    final resumeAt = _resumeAt;
    if (resumeAt != null) {
      _resumeAt = null;
      await _player.seek(resumeAt);
      if (!wanted()) return;
    }
    // play() 在暫停時就會回傳，所以不等它，改等「播完」或被 stop()
    unawaited(
      _player.play().catchError((Object error) => debugPrint('播放失敗：$error')),
    );
    final left = (_player.duration ?? _unknownLength) - _player.position;
    _schedule(left + grace, () => _abandon('時間到了還沒播完'));
  }

  Future<bool> _activated() async {
    try {
      return await _activateFocus();
    } on Exception catch (error) {
      debugPrint('啟用 audio session 失敗：$error');
      return false;
    }
  }

  void _schedule(Duration after, void Function() action) {
    _timer?.cancel();
    _timer = Timer(after, action);
  }

  void _hold() {
    _held = true;
    _schedule(retryEvery, () => unawaited(_start(retry: true)));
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

  void _onInterrupted() {
    final done = _done;
    if (!_loaded || done == null || done.isCompleted) return;
    if (_paused) return; // 本來就沒有在播；恢復時從暫停的位置接
    _resumeAt ??= resumePoint(_player.position, _unitStarts);
    unawaited(_player.pause());
    _hold();
  }

  void _onInterruptionEnded() {
    if (_held) unawaited(_start());
  }

  @override
  Future<void> release() => _releaseFocus();

  @override
  Future<void> pause() async {
    _paused = true;
    if (_done == null) return; // 沒有在播：別動 audio session，可能正在錄音或播別的
    _timer?.cancel();
    await _player.pause();
    // 暫停是「想安靜」：其他 App 的音量要先恢復，繼續時會重新啟用 session
    await _releaseFocus();
  }

  @override
  Future<void> resume() async {
    _paused = false;
    unawaited(_start(retry: true)); // 使用者要它播：中斷還沒通知結束也試試看
  }

  @override
  Duration get position => _resumeAt ?? _player.position;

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
    await _interruptionChanges.cancel();
    await _player.dispose();
  }
}
