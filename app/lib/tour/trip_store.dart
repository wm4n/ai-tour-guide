import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../host/host_connection.dart';

/// 還沒按「結束」的一趟：App 被系統關掉、重開時據此接續。
class OpenTrip {
  const OpenTrip({
    required this.aliveAt,
    this.paused = false,
    this.speaker = false,
    this.heard = const [],
  });

  /// App 最後確定還在跑的時間。
  final DateTime aliveAt;

  /// 使用者暫停中（含耳機斷線而暫停）：接續時也要維持暫停。
  final bool paused;

  /// 使用者就是用手機喇叭聽的；不是的話，接續時只剩喇叭就不能直接出聲。
  final bool speaker;

  /// 播完了、主機還不知道的介紹：接續後要補報，也不能再播一次。
  final List<String> heard;
}

final tripStoreProvider = Provider<TripStore>(
  (ref) => TripStore(ref.watch(sharedPreferencesProvider)),
);

/// 旅程跨 App 重啟要記得的事，存在手機上。
class TripStore {
  TripStore(this._prefs);

  static const aliveAtKey = 'trip.alive_at';
  static const pausedKey = 'trip.paused';
  static const speakerKey = 'trip.speaker';
  static const heardKey = 'trip.heard';
  static const endPendingKey = 'trip.end_pending_since';

  /// 和主機同一個規則（`journey.py` 的 `RESUME_WINDOW_S`）：隔這麼久就不再是同一趟。
  static const resumeWindow = Duration(hours: 2);

  final SharedPreferences _prefs;

  OpenTrip? load() {
    final aliveAt = _time(aliveAtKey);
    if (aliveAt == null) return null;
    return OpenTrip(
      aliveAt: aliveAt,
      paused: _read<bool>(pausedKey) ?? false,
      speaker: _read<bool>(speakerKey) ?? false,
      heard: [...?_read<List<Object?>>(heardKey)?.whereType<String>()],
    );
  }

  void save(OpenTrip trip) {
    _prefs.setBool(pausedKey, trip.paused);
    _prefs.setBool(speakerKey, trip.speaker);
    _prefs.setStringList(heardKey, trip.heard);
    _prefs.setInt(aliveAtKey, trip.aliveAt.millisecondsSinceEpoch);
  }

  void clear() => _prefs.remove(aliveAtKey);

  /// 使用者按了「結束」、主機還沒收到：按下的時間。
  DateTime? get endPendingSince => _time(endPendingKey);

  set endPendingSince(DateTime? value) {
    if (value == null) {
      _prefs.remove(endPendingKey);
    } else {
      _prefs.setInt(endPendingKey, value.millisecondsSinceEpoch);
    }
  }

  DateTime? _time(String key) {
    final value = _read<int>(key);
    if (value == null || value.abs() > _maxMs) return null;
    return DateTime.fromMillisecondsSinceEpoch(value);
  }

  static const _maxMs = 8640000000000000; // DateTime 能表示的範圍

  /// 型別不對的當作沒有：`getInt` 這類方法會丟例外，一個壞掉的值會讓人永遠出不了門。
  T? _read<T>(String key) {
    final value = _prefs.get(key);
    return value is T ? value : null;
  }
}
