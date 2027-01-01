import 'package:flutter/foundation.dart';
import 'package:flutter_local_notifications/flutter_local_notifications.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:timezone/timezone.dart' as tz;

/// App 在背景被系統關掉時，用本機通知請使用者點回來。
///
/// 被關掉的當下沒有機會執行任何程式，所以反過來做：旅程進行中一直把一則幾分鐘後的通知往後延，
/// App 不在了就沒有人延，系統照時間送出。
///
/// 只是提醒：任何失敗（使用者不允許通知、系統拒絕）都不丟例外，旅程照常。
abstract class StopReminder {
  /// 請使用者允許通知；iOS 只會問一次，之後呼叫不會再跳出來。
  Future<void> askPermission();

  /// 延到 [until] 才提醒，取代之前排的。
  Future<void> postpone(DateTime until);

  /// 介紹停著、人卻還在走：馬上提醒一次。
  Future<void> remindPaused();

  /// 介紹又接著講了：把 [remindPaused] 的收掉。
  Future<void> clearPaused();

  /// Claude 次數用完、不再準備介紹：手機在口袋裡的人只會覺得沒話講，提醒一次。
  Future<void> remindOutOfCalls();

  /// 又可以準備了：把 [remindOutOfCalls] 的收掉。
  Future<void> clearOutOfCalls();

  /// 不提醒了；已經顯示的也收掉。
  Future<void> cancel();
}

/// 在 main() 以 [LocalNotificationReminder] 覆寫。
final stopReminderProvider = Provider<StopReminder>(
  (ref) => const NoStopReminder(),
);

class NoStopReminder implements StopReminder {
  const NoStopReminder();

  @override
  Future<void> askPermission() async {}

  @override
  Future<void> postpone(DateTime until) async {}

  @override
  Future<void> remindPaused() async {}

  @override
  Future<void> clearPaused() async {}

  @override
  Future<void> remindOutOfCalls() async {}

  @override
  Future<void> clearOutOfCalls() async {}

  @override
  Future<void> cancel() async {}
}

class LocalNotificationReminder implements StopReminder {
  final _plugin = IOSFlutterLocalNotificationsPlugin();
  static const _id = 1;
  static const _pausedId = 2;
  static const _callsId = 3;
  Future<void>? _ready;
  Future<void> _tail = Future.value(); // 照順序來：結束時的取消不能被還沒排完的蓋過

  /// 準備好但不詢問權限。
  Future<void> _init() => _ready ??= _plugin.initialize(
    settings: const DarwinInitializationSettings(
      requestAlertPermission: false,
      requestSoundPermission: false,
      requestBadgePermission: false,
    ),
  );

  @override
  Future<void> askPermission() => _run(() async {
    final granted = await _plugin.requestPermissions(alert: true, sound: true);
    debugPrint('通知權限：${granted == true ? '允許' : '不允許'}');
  });

  @override
  Future<void> postpone(DateTime until) => _run(
    () => _plugin.zonedSchedule(
      id: _id,
      title: '剛才的旅程停住了',
      body: '我這邊斷掉了，點一下就接著陪你走。',
      // 用 UTC 表示同一個時刻，不必載入時區資料
      scheduledDate: tz.TZDateTime.from(until, tz.UTC),
      notificationDetails: const DarwinNotificationDetails(),
    ),
  );

  @override
  Future<void> remindPaused() => _run(
    () => _plugin.show(
      id: _pausedId,
      title: '介紹還停著',
      body: '你還在走，要我接著講嗎？點開按「繼續」。',
      notificationDetails: const DarwinNotificationDetails(),
    ),
  );

  @override
  Future<void> clearPaused() => _run(() => _plugin.cancel(id: _pausedId));

  @override
  Future<void> remindOutOfCalls() => _run(
    () => _plugin.show(
      id: _callsId,
      title: 'Claude 次數用完了',
      body: '準備好的會播完，之後先安靜陪你走。到設定調高就接著講。',
      notificationDetails: const DarwinNotificationDetails(),
    ),
  );

  @override
  Future<void> clearOutOfCalls() => _run(() => _plugin.cancel(id: _callsId));

  @override
  Future<void> cancel() => _run(() async {
    await _plugin.cancel(id: _id);
    await _plugin.cancel(id: _pausedId);
    await _plugin.cancel(id: _callsId);
  });

  Future<void> _run(Future<void> Function() task) =>
      _tail = _tail.then((_) async {
        try {
          await _init();
          await task();
        } catch (error) {
          debugPrint('旅程中斷提醒失敗（旅程照常）：$error');
        }
      });
}
