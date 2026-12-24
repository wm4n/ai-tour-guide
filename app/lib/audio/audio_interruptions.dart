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
  AudioInterruptions({this.log = const NoAppLog()});

  final AppLog log;
  // 同步送出：耳機一斷就要停，不能等到下一輪事件
  final _changes = StreamController<bool>.broadcast(sync: true);
  final _headphonesLost = StreamController<void>.broadcast(sync: true);

  /// 中斷中，系統不讓我們出聲。
  bool get interrupted => _interrupted;
  bool _interrupted = false;

  /// true＝中斷開始，false＝中斷結束。
  Stream<bool> get changes => _changes.stream;

  /// 耳機斷線，接下來的聲音會從手機喇叭出來。
  Stream<void> get headphonesLost => _headphonesLost.stream;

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

  void listenTo(AudioSession session) {
    session.interruptionEventStream.listen((event) {
      if (event.type == AudioInterruptionType.duck) return;
      // 結束時不管系統有沒有建議接著播都接：這一趟還在進行，使用者等的就是下一句
      event.begin ? begin() : end();
    });
    session.becomingNoisyEventStream.listen((_) async {
      if (await _phoneSpeakersOnly()) loseHeadphones();
    });
  }

  static Future<bool> _phoneSpeakersOnly() async {
    try {
      final route = await AVAudioSession().currentRoute;
      return onlyPhoneSpeakers(route.outputs.map((port) => port.portType));
    } catch (error) {
      debugPrint('讀不到目前的音訊輸出，當作耳機斷線：$error');
      return true;
    }
  }
}

/// 只剩手機自己的喇叭或聽筒。iOS 說「舊的裝置不見了」不一定是耳機斷線：
/// 開麥克風時藍牙耳機會換成通話模式，也可能這樣回報，那時輸出還是耳機。
bool onlyPhoneSpeakers(Iterable<AVAudioSessionPort> outputs) => outputs.every(
  (port) =>
      port == AVAudioSessionPort.builtInSpeaker ||
      port == AVAudioSessionPort.builtInReceiver,
);
