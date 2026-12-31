import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:just_audio/just_audio.dart';

import '../diagnostics/app_log.dart';
import 'audio_focus.dart';
import 'audio_interruptions.dart';
import 'fixed_phrase.dart';

abstract class PhrasePlayer {
  /// 念完才完成。[releaseFocus] 為 false 時念完先不恢復其他 App 的音量（後面緊接著還有答案要播）。
  Future<void> play(FixedPhrase phrase, {bool releaseFocus = true});

  /// 立刻停下正在念與排隊中的短句；完成時 audio session 已經放掉。
  Future<void> stop();

  Future<void> dispose();
}

/// 優先念手機裡「目前聲音」的短句（從主機下載的）；沒有才念 App 內建的。
/// 內建的音檔是被 git 忽略的本機資源；沒放進來時靜靜略過，App 其餘功能照常。
///
/// 只有一個播放器：短句一句一句排隊念。同時來兩句（例如剛念完「出發」就發問）若直接對同一個播放器
/// 重新載入，前一句會被打斷（Loading interrupted）。
class JustAudioPhrasePlayer implements PhrasePlayer {
  JustAudioPhrasePlayer({
    String? Function(FixedPhrase phrase)? localFile,
    Future<bool> Function()? activateFocus,
    Future<void> Function()? releaseFocus,
    this.grace = const Duration(seconds: 2),
    this.loadTimeout = const Duration(seconds: 10),
    this.log = const NoAppLog(),
    AudioInterruptions? interruptions,
  }) : _localFile = localFile,
       _activateFocus = activateFocus ?? activateAudioFocus,
       _releaseFocus = releaseFocus ?? releaseAudioFocus,
       _interruptions = interruptions ?? AudioInterruptions() {
    _subscriptions = [
      // 來電或耳機斷線：短句過了就過了，不補念，也不從喇叭念
      _interruptions.changes.listen((began) {
        if (began) unawaited(stop());
      }),
      _interruptions.headphonesLost.listen((_) => unawaited(stop())),
      _interruptions.routeChecks.listen((checking) {
        if (!checking) return;
        _held = true;
        unawaited(_player.pause());
      }),
    ];
  }

  /// 念完該到的時間之後再等多久；還沒念完就當作被系統掐斷。
  final Duration grace;

  /// 載入最多等多久：卡住的話，排在後面的短句和答案就全部出不來。
  final Duration loadTimeout;
  final AppLog log;

  /// 念的當下才問：換了聲音，下一句就念新聲音的。
  final String? Function(FixedPhrase phrase)? _localFile;
  final Future<bool> Function() _activateFocus;
  final Future<void> Function() _releaseFocus;
  final AudioInterruptions _interruptions;
  late final List<StreamSubscription<void>> _subscriptions;
  // audio session 和介紹走同一條路啟用（見 [activateAudioFocus]）
  final AudioPlayer _player = AudioPlayer(
    handleInterruptions: false,
    handleAudioSessionActivation: false,
  );
  bool _held = false; // 念到一半停下來確認耳機還在不在
  Future<void> _tail = Future.value();
  int _stops = 0; // stop() 的次數：排隊中的短句看到它變了就不念

  @override
  Future<void> play(FixedPhrase phrase, {bool releaseFocus = true}) {
    final stops = _stops;
    final next = _tail.then((_) async {
      // 排隊的時候已經被 stop() 取消了；中斷中（例如通話）也不念
      if (stops != _stops || _interruptions.interrupted) return;
      try {
        final local = _localFile?.call(phrase);
        final length =
            await (local != null
                    ? _player.setFilePath(local)
                    : _player.setAsset(phrase.assetPath))
                .timeout(loadTimeout);
        if (stops != _stops) return; // 載入的時候被 stop() 取消了
        var activated = false;
        var started = false;
        try {
          // audio session 在途中被停用（語音辨識收尾、來電）時，原生端不會回報念完；
          // 一直等下去，排在後面的短句和答案就全部出不來
          do {
            await _interruptions.routeSettled; // 耳機可能剛斷線：確認還在才出聲
            if (stops != _stops) break;
            _held = false; // 之後又懷疑耳機斷線的話會變回 true，再等一次
            activated = true; // 就算失敗也可能啟用到一半，最後一律放掉
            if (!await _activateFocus()) {
              debugPrint('固定短句 ${phrase.number} 略過：啟用不了 audio session');
              break;
            }
            if (stops != _stops) break;
            if (_interruptions.checkingRoute) continue;
            if (!started) log.add('phrase_start', {'number': phrase.number});
            started = true;
            await _player.play().timeout(
              (length ?? const Duration(seconds: 8)) + grace,
              onTimeout: () => debugPrint('固定短句 ${phrase.number} 沒有念完，略過'),
            );
          } while (_held &&
              _player.processingState != ProcessingState.completed);
        } finally {
          // just_audio 念完仍算「播放中」：不停下的話，下一句的 play() 會立刻返回，
          // 緊接著放掉 audio focus，iOS 就把那句掐斷
          await _player.stop();
          if (started) log.add('phrase_end', {'number': phrase.number});
          if (releaseFocus && activated) await _releaseFocus();
        }
      } catch (error) {
        unawaited(_player.stop()); // 載入卡住的話丟掉原生播放器，下一句才載得進來
        debugPrint(
          '固定短句 ${phrase.number} 無法播放（手機裡沒有、也沒放進 assets/phrases/？）：$error',
        );
      }
    });
    _tail = next; // 內部已經接住所有錯誤，這一列不會因為某一句失敗而斷掉
    return next;
  }

  @override
  Future<void> stop() async {
    _stops++;
    final stopping = _tail; // 之後才排進來的不等
    await _player.stop();
    await stopping; // 等它把 audio session 也放掉：接著要錄音的話，晚到的停用會把錄音切斷
  }

  @override
  Future<void> dispose() async {
    for (final subscription in _subscriptions) {
      await subscription.cancel();
    }
    await _player.dispose();
  }
}

final phrasePlayerProvider = Provider<PhrasePlayer>((ref) {
  final player = JustAudioPhrasePlayer();
  ref.onDispose(player.dispose);
  return player;
});
