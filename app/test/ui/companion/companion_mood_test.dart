import 'package:buddy_tour/host/host_client.dart';
import 'package:buddy_tour/qa/qa_controller.dart';
import 'package:buddy_tour/stories/stories_controller.dart';
import 'package:buddy_tour/tour/tour_controller.dart';
import 'package:buddy_tour/ui/companion/companion_mood.dart';
import 'package:flutter_test/flutter_test.dart';

import '../../stories/fakes.dart';

void main() {
  CompanionMood mood({
    ConnectionStatus status = ConnectionStatus.connected,
    TourState tour = const TourState(active: true),
    QaState qa = const QaState(),
  }) => companionMood(status, tour, qa);

  test('before a tour the companion is up only when the host is there', () {
    const idle = TourState();
    expect(mood(tour: idle), CompanionMood.ready);
    for (final status in [
      ConnectionStatus.unreachable,
      ConnectionStatus.unauthorized,
      ConnectionStatus.notConfigured,
      ConnectionStatus.checking,
    ]) {
      expect(
        mood(tour: idle, status: status),
        CompanionMood.asleep,
        reason: '$status',
      );
    }
    expect(mood(tour: const TourState(error: '主機沒有回應')), CompanionMood.sorry);
  });

  test('during a tour it looks around, and talks when a story plays', () {
    expect(mood(), CompanionMood.waiting);
    expect(
      mood(tour: const TourState(active: true, nowPlaying: '龍山寺')),
      CompanionMood.telling,
    );
  });

  test('anything that keeps the story quiet closes its eyes', () {
    for (final tour in const [
      TourState(active: true, nowPlaying: '龍山寺', paused: true),
      TourState(active: true, nowPlaying: '龍山寺', headphonesLost: true),
      TourState(active: true, nowPlaying: '龍山寺', audioInterrupted: true),
    ]) {
      expect(mood(tour: tour), CompanionMood.resting);
    }
  });

  test(
    'a question comes before the story it interrupted, even when paused',
    () {
      const tour = TourState(active: true, nowPlaying: '龍山寺', paused: true);
      for (final (phase, expected) in [
        (QaPhase.listening, CompanionMood.listening),
        (QaPhase.photographing, CompanionMood.winking),
        (QaPhase.asking, CompanionMood.thinking),
        (QaPhase.answering, CompanionMood.answering),
      ]) {
        expect(
          mood(
            tour: tour,
            qa: QaState(phase: phase),
          ),
          expected,
        );
      }
    },
  );

  test('an answer that cannot be heard does not move the mouth', () {
    expect(
      mood(
        tour: const TourState(active: true, headphonesLost: true),
        qa: const QaState(phase: QaPhase.answering),
      ),
      CompanionMood.resting,
    );
  });

  test('looks sorry about a problem, but not while telling a story', () {
    for (final qa in const [
      QaState(error: '沒聽清楚，再說一次'),
      QaState(quotaExhausted: true),
    ]) {
      expect(mood(qa: qa), CompanionMood.sorry);
      expect(
        mood(
          tour: const TourState(active: true, nowPlaying: '龍山寺'),
          qa: qa,
        ),
        CompanionMood.telling,
      );
    }
    expect(
      mood(tour: const TourState(active: true, stoppedReason: 'quota')),
      CompanionMood.sorry,
    );
  });

  test('the sky follows the time of day', () {
    expect(skyAt(DateTime(2026, 12, 30, 5, 30)), Sky.night);
    expect(skyAt(DateTime(2026, 12, 30, 9)), Sky.day);
    expect(skyAt(DateTime(2026, 12, 30, 16, 30)), Sky.dusk);
    expect(skyAt(DateTime(2026, 12, 30, 18, 30)), Sky.night);
  });

  test('a story from the list is told too, with or without a tour', () {
    final current = StoriesState(current: story('A'));
    final paused = StoriesState(current: story('A'), paused: true);
    for (final tour in const [
      TourState(),
      TourState(active: true),
      TourState(active: true, paused: true), // 暫停的是主動介紹
    ]) {
      CompanionMood of(StoriesState stories) => companionMood(
        ConnectionStatus.connected,
        tour,
        const QaState(),
        stories,
      );
      expect(of(current), CompanionMood.telling);
      expect(of(paused), CompanionMood.resting);
    }
  });
}
