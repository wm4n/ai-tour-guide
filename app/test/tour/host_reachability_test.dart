import 'package:buddy_tour/tour/host_reachability.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  final t0 = DateTime(2026, 10, 20, 15, 0);

  test('starts reachable and may always try', () {
    final link = HostReachability();

    expect(link.reachable, isTrue);
    expect(link.canTry(t0), isTrue);
  });

  test('only the first failure of an outage is reported as the start', () {
    final link = HostReachability();

    expect(link.recordFailure(t0), isTrue);
    expect(link.reachable, isFalse);
    expect(link.recordFailure(t0.add(const Duration(seconds: 10))), isFalse);
    expect(link.recordFailure(t0.add(const Duration(seconds: 30))), isFalse);
  });

  group('telling the user', () {
    DateTime at(int seconds) => t0.add(Duration(seconds: seconds));

    test('waits until the host has been gone for a minute', () {
      final link = HostReachability()..recordFailure(at(0));
      expect(link.shouldAnnounce(at(0)), isFalse);

      link.recordFailure(at(59));
      expect(link.shouldAnnounce(at(59)), isFalse);
      // 時間到了、但還沒有再試過：可能早就連得上了
      expect(link.shouldAnnounce(at(65)), isFalse);

      link.recordFailure(at(70));
      expect(link.shouldAnnounce(at(70)), isTrue);
    });

    test('happens once per outage', () {
      final link = HostReachability()
        ..recordFailure(at(0))
        ..recordFailure(at(60))
        ..announced(at(60))
        ..recordFailure(at(3600));

      expect(link.shouldAnnounce(at(3600)), isFalse);
    });

    test('saying it while the host is back does not mute the next outage', () {
      // 發問失敗時念的，念到一半背景可能已經連上了
      final link = HostReachability()
        ..announced(at(0))
        ..recordFailure(at(600))
        ..recordFailure(at(660));

      expect(link.shouldAnnounce(at(660)), isTrue);
    });

    test('a single success starts the minute over', () {
      final link = HostReachability()
        ..recordFailure(at(0))
        ..recordFailure(at(50))
        ..recordSuccess()
        ..recordFailure(at(55))
        ..recordFailure(at(100));

      expect(link.shouldAnnounce(at(100)), isFalse);
    });

    test('a new outage waits until ten minutes after the last time', () {
      final link = HostReachability()
        ..recordFailure(at(0))
        ..recordFailure(at(60))
        ..announced(at(60))
        ..recordSuccess()
        ..recordFailure(at(120))
        ..recordFailure(at(200));
      expect(link.shouldAnnounce(at(200)), isFalse);

      link.recordFailure(at(659));
      expect(link.shouldAnnounce(at(659)), isFalse);
      expect(link.shouldAnnounce(at(660)), isTrue);
    });
  });

  test('retry delay doubles after each failure and stops at the cap', () {
    final link = HostReachability(
      firstDelay: const Duration(seconds: 10),
      maxDelay: const Duration(seconds: 60),
    );
    final delays = <int>[];
    var now = t0;
    for (var i = 0; i < 6; i++) {
      link.recordFailure(now);
      // 找出最早可以重試的時間
      var seconds = 0;
      while (!link.canTry(now.add(Duration(seconds: seconds)))) {
        seconds++;
      }
      delays.add(seconds);
      now = now.add(Duration(seconds: seconds));
    }

    expect(delays, [10, 20, 40, 60, 60, 60]);
  });

  test('does not allow a retry before the delay has passed', () {
    final link = HostReachability(firstDelay: const Duration(seconds: 10));

    link.recordFailure(t0);

    expect(link.canTry(t0.add(const Duration(seconds: 9))), isFalse);
    expect(link.canTry(t0.add(const Duration(seconds: 10))), isTrue);
  });

  test('a success after an outage is reported once and resets the backoff', () {
    final link = HostReachability(firstDelay: const Duration(seconds: 10));
    link.recordFailure(t0);
    link.recordFailure(t0.add(const Duration(seconds: 10)));

    expect(link.recordSuccess(), isTrue);
    expect(link.reachable, isTrue);
    expect(link.recordSuccess(), isFalse);

    // 下一次斷線又從最短的間隔開始，而且會再被當成新的斷線
    final later = t0.add(const Duration(minutes: 5));
    expect(link.recordFailure(later), isTrue);
    expect(link.canTry(later.add(const Duration(seconds: 10))), isTrue);
    expect(link.canTry(later.add(const Duration(seconds: 9))), isFalse);
  });
}
