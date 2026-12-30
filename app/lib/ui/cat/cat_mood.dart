import '../../host/host_client.dart';
import '../../qa/qa_controller.dart';
import '../../tour/tour_controller.dart';

/// 石虎現在的樣子；對照表見 docs/superpowers/specs/2026-12-30-second-outing-feedback-design.md（F）。
enum CatMood {
  ready, // 可以出發
  asleep, // 連不上主機
  waiting, // 旅程中，還沒開口
  telling, // 介紹中
  resting, // 暫停、耳機斷線、來電
  listening, // 按住說話
  winking, // 拍照
  thinking, // 等答案、上網查
  answering, // 回答
  sorry, // 出錯、額度用完
}

CatMood catMood(ConnectionStatus status, TourState tour, QaState qa) {
  if (!tour.active) {
    if (tour.error != null) return CatMood.sorry;
    return status == ConnectionStatus.connected
        ? CatMood.ready
        : CatMood.asleep;
  }
  switch (qa.phase) {
    case QaPhase.listening:
      return CatMood.listening;
    case QaPhase.photographing:
      return CatMood.winking;
    case QaPhase.asking:
      return CatMood.thinking;
    case QaPhase.answering:
      // 耳機斷了或通話中：答案在等，沒有真的在講
      return tour.headphonesLost || tour.audioInterrupted
          ? CatMood.resting
          : CatMood.answering;
    case QaPhase.idle:
      break;
  }
  if (tour.paused || tour.headphonesLost || tour.audioInterrupted) {
    return CatMood.resting;
  }
  if (tour.nowPlaying != null) return CatMood.telling;
  if (tour.error != null ||
      tour.stoppedReason != null ||
      qa.error != null ||
      qa.quotaExhausted) {
    return CatMood.sorry;
  }
  return CatMood.waiting;
}

/// 臉後面的天色。
enum Sky { day, dusk, night }

Sky skyAt(DateTime time) {
  final minutes = time.hour * 60 + time.minute;
  if (minutes < 6 * 60 || minutes >= 18 * 60 + 30) return Sky.night;
  return minutes >= 16 * 60 + 30 ? Sky.dusk : Sky.day;
}
