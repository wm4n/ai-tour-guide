import '../../host/host_client.dart';
import '../../qa/qa_controller.dart';
import '../../stories/stories_controller.dart';
import '../../tour/tour_controller.dart';

/// 陪你走的人現在的樣子；見 docs/superpowers/specs/2026-12-30-second-outing-feedback-design.md。
enum CompanionMood {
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

CompanionMood companionMood(
  ConnectionStatus status,
  TourState tour,
  QaState qa, [
  StoriesState stories = const StoriesState(),
]) {
  final story = stories.current == null
      ? null
      : stories.paused || tour.audioInterrupted
      ? CompanionMood.resting
      : CompanionMood.telling;
  if (!tour.active) {
    if (story != null) return story;
    if (tour.error != null) return CompanionMood.sorry;
    return status == ConnectionStatus.connected
        ? CompanionMood.ready
        : CompanionMood.asleep;
  }
  switch (qa.phase) {
    case QaPhase.listening:
      return CompanionMood.listening;
    case QaPhase.photographing:
      return CompanionMood.winking;
    case QaPhase.asking:
      return CompanionMood.thinking;
    case QaPhase.answering:
      // 耳機斷了或通話中：答案在等，沒有真的在講
      return tour.headphonesLost || tour.audioInterrupted
          ? CompanionMood.resting
          : CompanionMood.answering;
    case QaPhase.idle:
      break;
  }
  if (qa.awaitingReply) return CompanionMood.waiting;
  if (story != null) return story;
  if (tour.paused || tour.headphonesLost || tour.audioInterrupted) {
    return CompanionMood.resting;
  }
  if (tour.nowPlaying != null) return CompanionMood.telling;
  if (tour.error != null ||
      tour.stoppedReason != null ||
      qa.error != null ||
      qa.quotaExhausted) {
    return CompanionMood.sorry;
  }
  return CompanionMood.waiting;
}

/// 人物後面的天色。
enum Sky { day, dusk, night }

Sky skyAt(DateTime time) {
  final minutes = time.hour * 60 + time.minute;
  if (minutes < 6 * 60 || minutes >= 18 * 60 + 30) return Sky.night;
  return minutes >= 16 * 60 + 30 ? Sky.dusk : Sky.day;
}
