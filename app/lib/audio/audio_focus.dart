import 'package:audio_session/audio_session.dart';
import 'package:flutter/foundation.dart';

/// 主動介紹與固定短句共用的 audio session 設定：播放時其他 App（音樂、Podcast）調小聲，
/// 播完要呼叫 [releaseAudioFocus] 才會恢復。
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

/// 啟用 audio session；系統不讓（例如通話中）就回傳 false，不丟例外。
Future<bool> activateAudioFocus() async {
  try {
    return await (await AudioSession.instance).setActive(true);
  } on Exception catch (error) {
    debugPrint('啟用 audio session 失敗：$error');
    return false;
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
        .timeout(const Duration(seconds: 5));
  } on Exception catch (error) {
    debugPrint('釋放 audio session 失敗：$error');
  }
}
