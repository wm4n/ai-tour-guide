import 'dart:async';
import 'dart:io';

import 'package:audio_session/audio_session.dart';
import 'package:flutter/foundation.dart';

import '../diagnostics/app_log.dart';

/// 原生端可能一直不回應；等太久會擋住排在後面的聲音。
const _timeout = Duration(seconds: 5);

/// 主動介紹與固定短句共用的 audio session 設定：鎖螢幕也繼續播；播放時其他 App（音樂、Podcast）
/// 調小聲，播完要呼叫 [releaseAudioFocus] 才會恢復。
Future<void> configureAudioSession() async {
  final session = await AudioSession.instance;
  await session.configure(
    const AudioSessionConfiguration(
      avAudioSessionCategory: AVAudioSessionCategory.playback,
      avAudioSessionCategoryOptions: AVAudioSessionCategoryOptions.duckOthers,
      avAudioSessionMode: AVAudioSessionMode.spokenAudio,
      androidAudioAttributes: AndroidAudioAttributes(
        contentType: AndroidAudioContentType.speech,
        usage: AndroidAudioUsage.media,
      ),
      androidAudioFocusGainType: AndroidAudioFocusGainType.gainTransientMayDuck,
      androidWillPauseWhenDucked: false,
    ),
  );
}

/// iOS 偶爾會重啟聲音服務，App 的設定跟著消失：馬上設回來。
StreamSubscription<void> watchAudioServices(Stream<void> resets, AppLog log) =>
    resets.listen((_) {
      log.add('audio_services_reset');
      unawaited(_configureAgain());
    });

/// 啟用 audio session；系統不讓（例如通話中）或一直沒回應就回傳 false，不丟例外。
///
/// 每次都重新設定：類別可能在途中掉回系統預設（聲音服務重啟），那種類別一鎖螢幕就沒有聲音，
/// 在背景也啟用不了（!pla），而且不會自己好（#116）。
Future<bool> activateAudioFocus({Duration timeout = _timeout}) async {
  var gaveUp = false;
  Future<bool> activate() async {
    await _configureAgain();
    // 已經回報失敗了才輪到這裡：沒有人會來釋放，啟用的話其他 App 會一直被壓低
    if (gaveUp) return false;
    return (await AudioSession.instance).setActive(true);
  }

  try {
    return await activate().timeout(timeout);
  } catch (error) {
    // 外掛讀不到值時丟的是 Error：也要接住，不然播放器會一直等下去
    gaveUp = true;
    debugPrint('啟用 audio session 失敗：$error');
    return false;
  }
}

/// 失敗只記下來：設定可能本來就是對的，能不能出聲由啟用的結果決定。
Future<void> _configureAgain() async {
  try {
    if (!kIsWeb && Platform.isIOS) {
      final category = await AVAudioSession().category;
      if (category != AVAudioSessionCategory.playback) {
        debugPrint('audio session 的類別變成 ${category.rawValue}，設回 playback');
      }
    }
    await configureAudioSession();
  } catch (error) {
    debugPrint('設定 audio session 失敗：$error');
  }
}

/// 播完要停用 audio session；不釋放的話其他 App 會一直被壓低音量。
/// 要帶 notifyOthersOnDeactivation，其他 App 才會收到通知把音量調回來。
/// 失敗或一直沒回應（例如中斷中、別的播放器還在播）只記下來：最多是音量晚點恢復，不能讓播放跟著失敗。
Future<void> releaseAudioFocus() async {
  try {
    final session = await AudioSession.instance;
    await session
        .setActive(
          false,
          avAudioSessionSetActiveOptions:
              AVAudioSessionSetActiveOptions.notifyOthersOnDeactivation,
        )
        .timeout(_timeout);
  } on Exception catch (error) {
    debugPrint('釋放 audio session 失敗：$error');
  }
}
