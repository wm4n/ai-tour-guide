/// 連得上主機與否、斷線時重試的退避，以及要不要跟使用者說（設計文件 12 節）。
///
/// 退避從第一次失敗就開始；開口說「連不上」則要持續連不上一陣子才值得，訊號抖一下不算。
///
/// 只記狀態與時間，不做 I/O；由呼叫端在每次請求成功或失敗時回報。
class HostReachability {
  HostReachability({
    this.firstDelay = const Duration(seconds: 10),
    this.maxDelay = const Duration(seconds: 60),
    this.announceAfter = const Duration(seconds: 60),
    this.announceGap = const Duration(minutes: 10),
  });

  /// 第一次失敗後等多久再試；之後每次失敗加倍，最長 [maxDelay]。
  final Duration firstDelay;
  final Duration maxDelay;

  /// 持續連不上這麼久才跟使用者說。
  final Duration announceAfter;

  /// 兩次提示至少隔這麼久，就算中間恢復過。
  final Duration announceGap;

  int _failures = 0;
  DateTime? _nextTryAt;
  DateTime? _firstFailureAt;
  DateTime? _lastFailureAt;
  DateTime? _announcedAt;
  bool _announced = false; // 這次斷線已經說過了

  bool get reachable => _failures == 0;

  bool canTry(DateTime now) {
    final next = _nextTryAt;
    return next == null || !now.isBefore(next);
  }

  /// 回傳 true 代表這是一次斷線的第一次失敗。
  bool recordFailure(DateTime now) {
    final firstOfOutage = _failures == 0;
    _failures++;
    _firstFailureAt ??= now;
    _lastFailureAt = now;
    final scaled = firstDelay * (1 << (_failures - 1).clamp(0, 16));
    _nextTryAt = now.add(scaled > maxDelay ? maxDelay : scaled);
    return firstOfOutage;
  }

  /// 現在該不該說「連不上」：一次斷線只說一次。
  ///
  /// 看的是第一次到最近一次失敗隔了多久，不是現在的時間：等著重試的時候，說不定早就連得上了。
  bool shouldAnnounce(DateTime now) {
    final first = _firstFailureAt;
    final last = _lastFailureAt;
    if (first == null || last == null || _announced) return false;
    final previous = _announcedAt;
    return last.difference(first) >= announceAfter &&
        (previous == null || now.difference(previous) >= announceGap);
  }

  /// 說過了。發問連不上時會直接說（不問 [shouldAnnounce]），也要算進間隔裡。
  void announced(DateTime now) {
    _announced = !reachable; // 開口時可能已經恢復：不能算到下一次斷線頭上
    _announcedAt = now;
  }

  /// 回傳 true 代表剛從斷線恢復。
  bool recordSuccess() {
    final recovered = _failures > 0;
    _failures = 0;
    _nextTryAt = null;
    _firstFailureAt = null;
    _lastFailureAt = null;
    _announced = false;
    return recovered;
  }
}
