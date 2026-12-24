import 'dart:async';

import 'package:audio_session/audio_session.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../diagnostics/app_log.dart';

/// 在 main() 以接上系統 audio session 的那一份覆寫。
final audioInterruptionsProvider = Provider<AudioInterruptions>(
  (ref) => AudioInterruptions(),
);

/// 系統打斷聲音的時候：中斷（來電、Siri）的開始與結束，以及耳機斷線。所有播放器共用一份。
class AudioInterruptions {
  AudioInterruptions({
    this.log = const NoAppLog(),
    Future<bool> Function()? phoneSpeakersOnly,
    this.confirmAfter = const Duration(milliseconds: 500),
  }) : _phoneSpeakersOnly = phoneSpeakersOnly ?? _currentlyPhoneSpeakersOnly;

  final AppLog log;

  /// 接下來的聲音是不是只能從手機自己的喇叭出來。
  final Future<bool> Function() _phoneSpeakersOnly;

  /// 看起來斷線了，隔多久再確認一次：藍牙耳機換模式的瞬間也會短暫落到手機喇叭。
  final Duration confirmAfter;

  static const _routeTimeout = Duration(seconds: 2);

  // 同步送出：耳機一斷就要停，不能等到下一輪事件
  final _changes = StreamController<bool>.broadcast(sync: true);
  final _headphonesLost = StreamController<void>.broadcast(sync: true);
  final _routeChecks = StreamController<bool>.broadcast(sync: true);
  int _checks = 0;

  /// 中斷中，系統不讓我們出聲。iOS 不保證會通知結束，所以使用者要聽的時候
  /// （按繼續、發問、出發）也由旅程呼叫 [end]。
  bool get interrupted => _interrupted;
  bool _interrupted = false;

  /// true＝中斷開始，false＝中斷結束。
  Stream<bool> get changes => _changes.stream;

  /// 耳機斷線，接下來的聲音會從手機喇叭出來。
  Stream<void> get headphonesLost => _headphonesLost.stream;

  /// 正在確認耳機還在不在：這段時間不可以出聲。
  bool get checkingRoute => _checkingRoute;
  bool _checkingRoute = false;

  /// true＝開始確認，播放器要馬上停住；false＝確認完了，沒斷線的話接著播
  /// （斷線時 [headphonesLost] 會先送出）。
  Stream<bool> get routeChecks => _routeChecks.stream;

  /// 耳機在不在確認完了才完成。
  Future<void> get routeSettled async {
    if (_checkingRoute) await routeChecks.firstWhere((checking) => !checking);
  }

  void begin() => _set(true);

  void end() => _set(false);

  void _set(bool interrupted) {
    if (interrupted == _interrupted) return;
    _interrupted = interrupted;
    log.add('audio_interruption', {'began': interrupted});
    _changes.add(interrupted);
  }

  void loseHeadphones() {
    log.add('headphones_lost');
    _headphonesLost.add(null);
  }

  /// 接上系統的通知：[deviceGone] 是「原本的輸出裝置不見了」。
  void listenTo({
    required Stream<AudioInterruptionEvent> interruptions,
    required Stream<void> deviceGone,
  }) {
    interruptions.listen((event) {
      if (event.type == AudioInterruptionType.duck) return;
      // 結束時不管系統有沒有建議接著播都接：這一趟還在進行，使用者等的就是下一句
      event.begin ? begin() : end();
    });
    deviceGone.listen((_) => unawaited(_checkRoute()));
  }

  /// 現在出聲的話會從手機喇叭出來（讀不到就當作是）。
  Future<bool> get onPhoneSpeaker => _seemsLost();

  Future<void> _checkRoute() async {
    final check = ++_checks;
    _setChecking(true);
    var lost = await _seemsLost();
    if (lost) {
      await Future<void>.delayed(confirmAfter);
      lost = await _seemsLost();
    }
    if (check != _checks) return; // 期間又有變化：由最後那一次決定
    if (lost) loseHeadphones();
    _setChecking(false);
  }

  void _setChecking(bool checking) {
    if (checking == _checkingRoute) return;
    _checkingRoute = checking;
    _routeChecks.add(checking);
  }

  Future<bool> _seemsLost() async {
    try {
      return await _phoneSpeakersOnly().timeout(_routeTimeout);
    } catch (error) {
      debugPrint('讀不到目前的音訊輸出，當作耳機斷線：$error');
      return true;
    }
  }

  static Future<bool> _currentlyPhoneSpeakersOnly() async {
    final route = await AVAudioSession().currentRoute;
    return onlyPhoneSpeakers(route.outputs.map((port) => port.portType));
  }
}

/// 只剩手機自己的喇叭或聽筒。iOS 說「舊的裝置不見了」不一定是耳機斷線：
/// 開麥克風時藍牙耳機會換成通話模式，也可能這樣回報，那時輸出還是耳機。
bool onlyPhoneSpeakers(Iterable<AVAudioSessionPort> outputs) => outputs.every(
  (port) =>
      port == AVAudioSessionPort.builtInSpeaker ||
      port == AVAudioSessionPort.builtInReceiver,
);
