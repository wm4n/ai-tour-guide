import 'package:buddy_tour/tour/speed_meter.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  final t0 = DateTime(2027, 1, 1, 15);
  late SpeedMeter meter;
  setUp(() => meter = SpeedMeter());

  /// 從 [from] 秒起以時速 [kmh] 往北開 [seconds] 秒，回傳（開到哪裡, 最後算出的時速）。
  (double, double?) drive(
    double metres, {
    required int from,
    required int seconds,
    required double kmh,
  }) {
    double? speed;
    for (var s = 5; s <= seconds; s += 5) {
      speed = meter.add(
        25 + (metres + s * kmh / 3.6) / 111195,
        121.5,
        t0.add(Duration(seconds: from + s)),
      );
    }
    return (metres + seconds * kmh / 3.6, speed);
  }

  test('a minute of driving is enough to tell, less is not', () {
    final (at, early) = drive(0, from: 0, seconds: 40, kmh: 100);
    expect(early, isNull);

    final (_, speed) = drive(at, from: 40, seconds: 60, kmh: 100);
    expect(speed, closeTo(100, 2));
  });

  test('red lights count: the phone reports nothing while the car stands', () {
    final (at, _) = drive(0, from: 0, seconds: 60, kmh: 50);
    final (_, speed) = drive(at, from: 120, seconds: 60, kmh: 50);

    expect(speed, closeTo(25, 2));
  });

  test('leaving the motorway shows after a few minutes', () {
    final (at, _) = drive(0, from: 0, seconds: 300, kmh: 100);
    final (there, soon) = drive(at, from: 300, seconds: 30, kmh: 30);
    expect(soon, greaterThan(75));

    final (_, later) = drive(there, from: 330, seconds: 180, kmh: 30);
    expect(later, closeTo(30, 4));
  });
}
