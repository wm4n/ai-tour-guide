import 'package:buddy_tour/tour/playback_policy.dart';
import 'package:flutter_test/flutter_test.dart';

final t0 = DateTime(2026, 10, 20, 15, 0);

// 25.0 / 121.5 往北每 0.0001 度約 11.1 公尺
PositionFix at(double metersNorth, {DateTime? time, double? heading}) =>
    PositionFix(
      lat: 25.0 + metersNorth / 111195,
      lon: 121.5,
      time: time ?? t0,
      heading: heading,
    );

QueuedNarration queued(
  String id, {
  double metersNorth = 0,
  int seq = 1,
  DateTime? receivedAt,
  Duration? freshFor,
}) => QueuedNarration(
  NarrationInfo(
    seq: seq,
    id: id,
    name: id,
    lat: 25.0 + metersNorth / 111195,
    lon: 121.5,
    audioSeconds: 30,
    freshFor: freshFor,
  ),
  receivedAt ?? t0,
);

QueuedNarration? decide(
  PlaybackPolicy policy,
  List<QueuedNarration> queue, {
  PositionFix? position,
  DateTime? now,
  DateTime? lastFinishedAt,
  bool paused = false,
  bool busy = false,
}) => policy.decide(
  now: now ?? t0,
  position: position ?? at(0),
  queue: queue,
  lastFinishedAt: lastFinishedAt,
  paused: paused,
  busy: busy,
);

void main() {
  const policy = PlaybackPolicy();

  test('plays a narration once the user is close to the place', () {
    final result = decide(policy, [queued('A', metersNorth: 100)]);

    expect(result?.info.id, 'A');
  });

  test('does not play while the place is still far away, but keeps it', () {
    final result = decide(policy, [queued('A', metersNorth: 300)]);

    expect(result, isNull);
  });

  test('the nearest of several nearby places goes first', () {
    final result = decide(policy, [
      queued('far', metersNorth: 140, seq: 1),
      queued('near', metersNorth: 30, seq: 2),
    ]);

    expect(result?.info.id, 'near');
  });

  group('minimum gap between two narrations', () {
    final finished = t0;

    test('waits until 3 minutes after the last one finished', () {
      final queue = [queued('A')];

      final early = decide(
        policy,
        queue,
        now: finished.add(const Duration(minutes: 2, seconds: 59)),
        lastFinishedAt: finished,
      );
      final due = decide(
        policy,
        queue,
        now: finished.add(const Duration(minutes: 3)),
        lastFinishedAt: finished,
      );

      expect(early, isNull);
      expect(due?.info.id, 'A');
    });

    test('the first narration of a tour has no gap to wait for', () {
      expect(decide(policy, [queued('A')]), isNotNull);
    });

    test('the gap is configurable', () {
      const quick = PlaybackPolicy(minGap: Duration(seconds: 20));

      final result = decide(
        quick,
        [queued('A')],
        now: t0.add(const Duration(seconds: 20)),
        lastFinishedAt: t0,
      );

      expect(result, isNotNull);
    });

    test('the default gap is 3 minutes', () {
      expect(const PlaybackPolicy().minGap, const Duration(minutes: 3));
    });
  });

  group('pausing proactive narration', () {
    test('nothing is played while paused', () {
      final result = decide(policy, [queued('A')], paused: true);

      expect(result, isNull);
    });

    test('nothing new starts while another narration is playing', () {
      expect(decide(policy, [queued('A')], busy: true), isNull);
    });
  });

  group('waiting too long, or too far away', () {
    test('far away it is put away, and taken out again well inside', () {
      bool tooFar(double meters) =>
          policy.isTooFar(queued('A').info, at(meters));
      bool back(double meters) => policy.isBack(queued('A').info, at(meters));

      expect([tooFar(499), tooFar(501)], [false, true]);
      expect([back(349), back(351)], [true, false]);
    });

    test('the script would no longer be true', () {
      final queue = [queued('A', freshFor: const Duration(minutes: 45))];
      QueuedNarration? after(int minutes) =>
          decide(policy, queue, now: t0.add(Duration(minutes: minutes)));

      expect(after(44), isNotNull);
      expect(after(45), isNull);
    });

    test('one that stays true is played however long it waited', () {
      final result = decide(policy, [
        queued('A'),
      ], now: t0.add(const Duration(hours: 5)));

      expect(result?.info.id, 'A');
    });

    test('a stale one never blocks a fresh one in the same decision', () {
      final result = decide(policy, [
        queued('old', freshFor: Duration.zero),
        queued('fresh', metersNorth: 100, seq: 2),
      ]);
      expect(result?.info.id, 'fresh');
    });
  });

  group('driving', () {
    const driving = PlaybackPolicy.driving();
    const north = 0.0;

    /// 往 [heading] 開、景點在北邊 [metersNorth] 公尺（負的是南邊）時播不播。
    bool plays(double metersNorth, {double? heading = north}) =>
        decide(driving, [
          queued('A', metersNorth: metersNorth),
        ], position: at(0, heading: heading)) !=
        null;

    test('plays up to 500 m ahead', () {
      expect([plays(499), plays(501)], [true, false]);
    });

    test('plays up to 300 m behind', () {
      expect([plays(-299), plays(-301)], [true, false]);
    });

    test('what is ahead follows the heading, also across north', () {
      expect(plays(450, heading: 180), isFalse);
      expect(plays(-450, heading: 180), isTrue);
      expect(plays(450, heading: 350), isTrue);
      expect([plays(450, heading: 85), plays(450, heading: 95)], [true, false]);
      expect(
        [plays(450, heading: 275), plays(450, heading: 265)],
        [true, false],
      );
    });

    test('without a heading 300 m counts in every direction', () {
      expect(
        [
          for (final meters in [299.0, 301.0, -299.0, -301.0])
            plays(meters, heading: null),
        ],
        [true, false, true, false],
      );
    });

    String? first(List<double> places, {double? heading = north}) => decide(
      driving,
      [for (final m in places) queued('$m', metersNorth: m)],
      position: at(0, heading: heading),
    )?.info.id;

    test('a place ahead goes before a nearer one behind', () {
      expect(first([-50, 400]), '400.0');
      expect(first([400, -50]), '400.0');
    });

    test('in the same direction the nearest goes first', () {
      expect(first([400, 200, 300]), '200.0');
      expect(first([-250, -100, -200]), '-100.0');
    });

    test('without a heading the nearest goes first', () {
      expect(first([-50, 200], heading: null), '-50.0');
    });

    test('put away beyond 1500 m, taken out again within 1200 m', () {
      bool tooFar(double m) => driving.isTooFar(queued('A').info, at(m));
      bool back(double m) => driving.isBack(queued('A').info, at(m));

      expect([tooFar(1499), tooFar(1501)], [false, true]);
      expect([back(1199), back(1201)], [true, false]);
    });

    test('waits 1 minute after the last one finished', () {
      QueuedNarration? after(int seconds) => decide(
        driving,
        [queued('A')],
        now: t0.add(Duration(seconds: seconds)),
        lastFinishedAt: t0,
      );

      expect([after(59), after(60)?.info.id], [null, 'A']);
    });
  });

  test('walking does not care about the heading', () {
    final result = decide(policy, [
      queued('ahead', metersNorth: 140),
      queued('behind', metersNorth: -30, seq: 2),
    ], position: at(0, heading: 0));

    expect(result?.info.id, 'behind');
    expect(
      decide(policy, [
        queued('A', metersNorth: 151),
      ], position: at(0, heading: 0)),
      isNull,
    );
  });

  test('without a position nothing is played', () {
    final result = policy.decide(
      now: t0,
      position: null,
      queue: [queued('A')],
      lastFinishedAt: null,
      paused: false,
      busy: false,
    );

    expect(result, isNull);
  });
}
