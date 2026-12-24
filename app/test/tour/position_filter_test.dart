import 'package:buddy_tour/tour/location_source.dart';
import 'package:buddy_tour/tour/position_filter.dart';
import 'package:flutter_test/flutter_test.dart';

final t0 = DateTime.utc(2026, 12, 25, 7);

/// 從原點往北 [meters] 公尺、出發後 [seconds] 秒的一筆定位。
RawFix at(double meters, num seconds, {double? accuracy = 10}) => RawFix(
  25.0 + meters / 111195,
  121.5,
  accuracy: accuracy,
  time: t0.add(Duration(milliseconds: (seconds * 1000).round())),
);

void main() {
  late PositionFilter filter;
  setUp(() => filter = PositionFilter());

  List<String?> all(List<RawFix> fixes) => fixes.map(filter.reject).toList();

  test('ordinary walking is accepted', () {
    expect(all([at(0, 0), at(6, 5), at(12, 10)]), [null, null, null]);
  });

  test('a fix that is off by more than 100 m is not trusted', () {
    expect(filter.reject(at(0, 0, accuracy: 100)), isNull);
    expect(filter.reject(at(0, 5, accuracy: 101)), 'inaccurate');
  });

  test('iOS marks an invalid position with a negative accuracy', () {
    expect(filter.reject(at(0, 0, accuracy: -1)), 'inaccurate');
  });

  test('an unknown accuracy is not held against it', () {
    expect(filter.reject(at(0, 0, accuracy: null)), isNull);
  });

  test('one fix that jumped 570 m and came back is ignored', () {
    expect(all([at(0, 0), at(570, 5), at(12, 10)]), [null, 'jump', null]);
  });

  test('a cached position older than the last one is ignored', () {
    expect(all([at(0, 60), at(-800, 0), at(5, 65)]), [null, 'jump', null]);
  });

  test('being wrong about a jump lasts two fixes at most', () {
    expect(all([at(0, 0), at(5000, 1), at(5001, 2), at(5002, 3)]), [
      null,
      'jump',
      'jump',
      null,
    ]);
  });

  test('a jump that comes and goes never adds up', () {
    expect(all([at(0, 0), at(900, 1), at(2, 2), at(900, 3), at(4, 4)]), [
      null,
      'jump',
      null,
      'jump',
      null,
    ]);
  });

  test('a bus, a car and the train are followed all the way', () {
    for (final speed in [12, 25, 36]) {
      filter = PositionFilter();
      expect(
        all([for (var s = 0; s <= 600; s += 5) at(speed * s.toDouble(), s)]),
        everyElement(isNull),
      );
    }
  });

  test('the high speed rail does not get it stuck either', () {
    final results = all([for (var s = 0; s <= 300; s += 5) at(83.0 * s, s)]);
    // 每三筆至少採用一筆
    for (var i = 0; i + 3 <= results.length; i++) {
      expect(results.sublist(i, i + 3), contains(isNull));
    }
  });

  test('coming out of the metro far away is accepted at once', () {
    // 地下十分鐘沒有定位，出站在三公里外
    expect(all([at(0, 0), at(3000, 600)]), [null, null]);
  });

  group('only rough fixes', () {
    test('far from the last good one: we have left it', () {
      filter.reject(at(0, 0));
      filter.reject(at(400, 60, accuracy: 300)); // 也可能還在原地
      expect(filter.leftBehind, isFalse);
      filter.reject(at(1500, 120, accuracy: 300));
      expect(filter.leftBehind, isTrue);

      filter.reject(at(3000, 600)); // 出站
      expect(filter.leftBehind, isFalse);
    });

    test('are only worth mentioning when they keep coming', () {
      filter.reject(at(0, 0));
      filter.reject(at(0, 5, accuracy: 500));
      filter.reject(at(0, 10, accuracy: 500));
      expect(filter.poor, isFalse);
      filter.reject(at(0, 15, accuracy: 500));
      expect(filter.poor, isTrue);
      filter.reject(at(0, 20));
      expect(filter.poor, isFalse);
    });

    test('right from the start: worth mentioning at once', () {
      filter.reject(at(0, 0, accuracy: 3000));
      expect(filter.poor, isTrue);
    });
  });
}
