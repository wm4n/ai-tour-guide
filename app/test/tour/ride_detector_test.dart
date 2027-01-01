import 'package:buddy_tour/tour/ride_detector.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  final t0 = DateTime(2026, 10, 20, 15);
  late RideDetector detector;
  setUp(() => detector = RideDetector());

  /// 從 [from] 秒起，每 [every] 秒回報一次、以每秒 [mps] 公尺往北走 [seconds] 秒；回傳走到哪裡。
  double go(
    double metres, {
    required int from,
    required int seconds,
    required double mps,
    int every = 5,
  }) {
    for (var s = 0; s <= seconds; s += every) {
      detector.add(
        25 + (metres + s * mps) / 111195,
        121.5,
        t0.add(Duration(seconds: from + s)),
      );
    }
    return metres + seconds * mps;
  }

  bool riding(int second) => detector.riding(t0.add(Duration(seconds: second)));

  test('a bus is noticed within a minute', () {
    go(0, from: 0, seconds: 30, mps: 8);
    expect(riding(30), isFalse);
    go(240, from: 35, seconds: 20, mps: 8);
    expect(riding(55), isTrue);
  });

  for (final (name, mps) in [('walking', 1.4), ('running', 3.5)]) {
    test('$name is not riding', () {
      go(0, from: 0, seconds: 600, mps: mps);
      expect(riding(600), isFalse);
    });
  }

  test('a red light does not end the ride; getting off does', () {
    final stop = go(0, from: 0, seconds: 120, mps: 8);
    go(stop, from: 125, seconds: 100, mps: 0);
    expect(riding(225), isTrue);

    go(stop, from: 230, seconds: 120, mps: 1.4);
    expect(riding(350), isFalse);
  });

  test('it ends without new positions too', () {
    go(0, from: 0, seconds: 120, mps: 8);
    expect([riding(290), riding(310)], [true, false]);
  });

  test('one jump of a drifting position is not a ride', () {
    go(0, from: 0, seconds: 300, mps: 0);
    detector.add(
      25 + 200 / 111195,
      121.5,
      t0.add(const Duration(seconds: 305)),
    );
    go(0, from: 310, seconds: 100, mps: 0);
    expect(riding(305), isFalse);
    expect(riding(410), isFalse);
  });

  test('two big jumps in a row are not a ride', () {
    for (final (second, metres) in [(0, 0), (25, 200), (50, 400)]) {
      detector.add(
        25 + metres / 111195,
        121.5,
        t0.add(Duration(seconds: second)),
      );
    }
    expect(riding(50), isFalse);
  });

  test('a bus is noticed with a position every 20 seconds too', () {
    go(0, from: 0, seconds: 120, mps: 8, every: 20);
    expect(riding(120), isTrue);
  });

  test('drifting far out and back is not a ride', () {
    // 2026-12-30 凌晨放在家裡的紀錄：飄出去兩百多公尺又飄回來
    final out = go(0, from: 0, seconds: 35, mps: 8);
    go(out, from: 40, seconds: 35, mps: -8);
    expect(riding(75), isFalse);
  });

  test('coming out of the underground far away is not a ride by itself', () {
    go(0, from: 0, seconds: 60, mps: 1.4);
    go(5000, from: 900, seconds: 120, mps: 1.4);
    expect(riding(1020), isFalse);
  });
}
