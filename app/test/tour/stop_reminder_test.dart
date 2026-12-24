import 'dart:async';

import 'package:buddy_tour/tour/stop_reminder.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

/// 接在套件的原生通道上，看真的送出去的是什麼。
void main() {
  final binding = TestWidgetsFlutterBinding.ensureInitialized();
  const channel = MethodChannel('dexterous.com/flutter/local_notifications');
  late List<MethodCall> calls;
  Object? Function(MethodCall call)? answer;
  Completer<void>? gate; // 卡住排程，看後面的有沒有等

  setUp(() {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    calls = [];
    answer = null;
    gate = null;
    binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, (
      call,
    ) async {
      calls.add(call);
      if (call.method == 'zonedSchedule') await gate?.future;
      return answer?.call(call) ?? (call.method == 'cancel' ? null : true);
    });
  });
  tearDown(() {
    debugDefaultTargetPlatformOverride = null;
    binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, null);
  });

  final until = DateTime.now().add(const Duration(minutes: 3));

  test('getting ready does not ask for anything', () async {
    await LocalNotificationReminder().postpone(until);

    final settings = calls.first.arguments as Map;
    expect(calls.first.method, 'initialize');
    expect(
      settings.entries.where((e) => '${e.key}'.startsWith('request')),
      everyElement(
        predicate<MapEntry<Object?, Object?>>((e) => e.value == false),
      ),
    );
  });

  test('postponing replaces the one before, at that very moment', () async {
    final reminder = LocalNotificationReminder();
    await reminder.postpone(until);
    await reminder.postpone(until.add(const Duration(minutes: 1)));

    final scheduled = calls.where((c) => c.method == 'zonedSchedule').toList();
    expect(
      scheduled.map((c) => (c.arguments as Map)['id']).toSet(),
      hasLength(1),
    );
    final sent = (scheduled.first.arguments as Map)['scheduledDateTimeISO8601'];
    expect(
      DateTime.parse('$sent').toUtc().difference(until.toUtc()).inSeconds.abs(),
      lessThan(2),
    );
    expect(calls.where((c) => c.method == 'initialize'), hasLength(1));
  });

  test('cancelling right after postponing wins', () async {
    gate = Completer<void>();
    final reminder = LocalNotificationReminder();
    final postponed = reminder.postpone(until);
    final cancelled = reminder.cancel();
    await pumpEventQueue();
    expect(calls.map((c) => c.method), ['initialize', 'zonedSchedule']);

    gate!.complete();
    await Future.wait([postponed, cancelled]);
    expect(calls.last.method, 'cancel');
  });

  test('a phone that refuses never gets in the way', () async {
    answer = (call) => throw PlatformException(code: 'denied');
    final reminder = LocalNotificationReminder();

    await reminder.askPermission();
    await reminder.postpone(until);
    await reminder.cancel();
  });

  test('asks for alerts and sound only', () async {
    await LocalNotificationReminder().askPermission();

    final asked = calls.last.arguments as Map;
    expect(calls.last.method, 'requestPermissions');
    expect(asked['alert'], isTrue);
    expect(asked['sound'], isTrue);
    expect(asked['badge'], isFalse);
  });
}
