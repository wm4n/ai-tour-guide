import 'package:buddy_tour/tour/playback_policy.dart';
import 'package:flutter_test/flutter_test.dart';

final t0 = DateTime(2026, 10, 20, 15, 0);

// 25.0 / 121.5 往北每 0.0001 度約 11.1 公尺
/// 沒給 [course] 就是一直往同一個方向走。
PositionFix at(
  double metersNorth, {
  DateTime? time,
  double? heading,
  double? course,
  double? speedKmh,
}) => PositionFix(
  lat: 25.0 + metersNorth / 111195,
  lon: 121.5,
  time: time ?? t0,
  heading: heading,
  course: course ?? heading,
  speedKmh: speedKmh,
);

QueuedNarration queued(
  String id, {
  double metersNorth = 0,
  int seq = 1,
  DateTime? receivedAt,
  Duration? freshFor,
  double? reachM,
}) => QueuedNarration(
  NarrationInfo(
    seq: seq,
    id: id,
    name: id,
    lat: 25.0 + metersNorth / 111195,
    lon: 121.5,
    audioSeconds: 30,
    freshFor: freshFor,
    reachM: reachM,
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

    test('waits until 90 seconds after the last one finished', () {
      final queue = [queued('A')];

      final early = decide(
        policy,
        queue,
        now: finished.add(const Duration(seconds: 89)),
        lastFinishedAt: finished,
      );
      final due = decide(
        policy,
        queue,
        now: finished.add(const Duration(seconds: 90)),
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

    test('what he already passed is told until it is put away', () {
      expect([plays(-301), plays(-1500), plays(-1501)], [true, true, false]);
    });

    test('what is ahead follows the heading, also across north', () {
      // 900 公尺：在前方的等靠近，已經過了的現在就講
      expect(plays(900, heading: 180), isTrue);
      expect(plays(-900, heading: 180), isFalse);
      expect(plays(900, heading: 350), isFalse);
      expect([plays(900, heading: 85), plays(900, heading: 95)], [false, true]);
      expect(
        [plays(900, heading: 275), plays(900, heading: 265)],
        [false, true],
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

    test('what is further ahead waits; meanwhile one behind is told', () {
      expect(first([-900, 600]), '-900.0');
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

    test('waits 30 seconds after the last one finished', () {
      QueuedNarration? after(int seconds) => decide(
        driving,
        [queued('A')],
        now: t0.add(Duration(seconds: seconds)),
        lastFinishedAt: t0,
      );

      expect([after(29), after(30)?.info.id], [null, 'A']);
    });
  });

  group('driving faster', () {
    const driving = PlaybackPolicy.driving();

    bool plays(double metersNorth, double? kmh, {int gap = 0}) =>
        decide(
          driving.at(kmh),
          [queued('A', metersNorth: metersNorth)],
          position: at(0, heading: 0),
          now: t0.add(Duration(seconds: gap)),
          lastFinishedAt: gap == 0 ? null : t0,
        ) !=
        null;

    test('in town, or when the speed is not known, nothing changes', () {
      for (final kmh in [null, 20.0, 44.0]) {
        expect([plays(499, kmh), plays(501, kmh)], [true, false]);
        expect([plays(-1499, kmh), plays(-1501, kmh)], [true, false]);
      }
    });

    test('from 45 km/h places are told further ahead and further behind', () {
      for (final kmh in [45.0, 100.0]) {
        expect([plays(999, kmh), plays(1001, kmh)], [true, false]);
        expect([plays(-2499, kmh), plays(-2501, kmh)], [true, false]);
      }
    });

    test('from 75 km/h two minutes of quiet between stories', () {
      expect([plays(0, 74, gap: 30), plays(0, 75, gap: 30)], [true, false]);
      expect([plays(0, 75, gap: 119), plays(0, 75, gap: 120)], [false, true]);
    });

    test('a walker stays a walker whatever the speed', () {
      expect(policy.at(100), same(policy));
    });
  });

  group('a story about the whole area', () {
    test('is told anywhere within its reach, ahead or behind', () {
      bool plays(double metres, {double? heading}) =>
          decide(policy, [
            queued('area', metersNorth: metres, reachM: 2000),
          ], position: at(0, heading: heading)) !=
          null;

      expect([plays(1999, heading: 0), plays(-1999, heading: 0)], [true, true]);
      expect(plays(1999), isTrue);
      expect(plays(2001), isFalse);
    });

    test('a place that can be told now goes first', () {
      final result = decide(policy, [
        queued('area', reachM: 2000),
        queued('passed', metersNorth: -400),
      ], position: at(0, heading: 0));

      expect(result?.info.id, 'passed');
    });

    test('is put away only beyond its reach', () {
      final area = queued('area', reachM: 2000).info;

      expect(
        [policy.isTooFar(area, at(1999)), policy.isTooFar(area, at(2001))],
        [false, true],
      );
      expect(
        [policy.isBack(area, at(1599)), policy.isBack(area, at(1601))],
        [true, false],
      );
    });
  });

  group('walking, with a heading', () {
    String? first(List<double> places, {double? heading = 0}) => decide(
      policy,
      [for (final m in places) queued('$m', metersNorth: m)],
      position: at(0, heading: heading),
    )?.info.id;

    test('within 150 m the nearest goes first, whichever way he faces', () {
      expect(first([140, -30]), '-30.0');
      expect(first([30, -140]), '30.0');
    });

    test('further ahead waits until he gets there', () {
      expect(first([151]), isNull);
      expect(first([499]), isNull);
    });

    test('what he passed is told until it is put away', () {
      expect(first([-151]), '-151.0');
      expect(first([-500]), '-500.0');
      expect(first([-501]), isNull);
    });

    test('what is right here goes before what he passed', () {
      expect(first([-151, 149]), '149.0');
      expect(first([-400, -200, 300]), '-200.0');
    });

    test('it is passed only when he has walked away for a while too', () {
      bool plays(double heading, double course) =>
          decide(policy, [
            queued('A', metersNorth: 400),
          ], position: at(0, heading: heading, course: course)) !=
          null;

      expect(plays(180, 180), isTrue);
      expect(plays(180, 0), isFalse); // 剛轉向、或只是定位飄了一下
      expect(plays(0, 180), isFalse); // 轉身往回走：等靠近
    });

    test('without a heading only what is right here is told', () {
      expect(first([-151, 151], heading: null), isNull);
    });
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
