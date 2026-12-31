import 'package:shared_preferences/shared_preferences.dart';

/// 聽完了、主機還不知道的（故事或介紹的 id → 什麼時候聽完），存在手機上直到送達。
class HeardStore {
  HeardStore(this._prefs) {
    final saved = _prefs.get(key);
    if (saved is! List) return;
    for (final entry in saved.whereType<String>()) {
      final match = RegExp(r'^(\d{1,15}) (.+)$').firstMatch(entry);
      if (match == null) continue;
      _heard[match[2]!] = DateTime.fromMillisecondsSinceEpoch(
        int.parse(match[1]!),
      );
    }
  }

  static const key = 'stories.heard';
  static const _max = 100; // 主機一直不收也不無限累積

  final SharedPreferences _prefs;
  final _heard = <String, DateTime>{};

  Map<String, DateTime> get all => Map.unmodifiable(_heard);

  bool contains(String id) => _heard.containsKey(id);

  void add(String id, DateTime at) {
    _heard[id] = at;
    if (_heard.length > _max) _heard.remove(_heard.keys.first);
    _save();
  }

  void remove(String id) {
    if (_heard.remove(id) != null) _save();
  }

  void _save() => _prefs.setStringList(key, [
    for (final MapEntry(key: id, value: at) in _heard.entries)
      '${at.millisecondsSinceEpoch} $id',
  ]);
}
