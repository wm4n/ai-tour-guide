import 'geo.dart';

/// 是不是在搭車：使用者選「走路」，中途上了公車或別人的車也不會去改設定。
///
/// 看一段時間真的移動了多遠，不看單筆的速度：定位飄一下、出地下道跳一大段都不算。停紅燈不算下車，
/// 所以離開車速之後還算 [_stillRiding]。
class RideDetector {
  static const _window = Duration(seconds: 75);
  static const _atLeast = Duration(seconds: 45);
  static const _rideMps = 5.0; // 每小時 18 公里：跑步到不了
  static const _stillRiding = Duration(minutes: 3);

  final _fixes = <({double lat, double lon, DateTime at})>[];
  DateTime? _until;

  void add(double lat, double lon, DateTime at) {
    // 中間很久沒有定位（地下、關掉過）：從頭看起
    if (_fixes.isNotEmpty && at.difference(_fixes.last.at) > _atLeast) {
      _fixes.clear();
    }
    _fixes
      ..add((lat: lat, lon: lon, at: at))
      ..removeWhere((fix) => at.difference(fix.at) > _window);
    if (_isFast()) _until = at.add(_stillRiding);
  }

  /// 前半段、後半段、頭尾都要夠快：只跳一次的、飄出去又飄回來的不算。
  bool _isFast() {
    final first = _fixes.first;
    final last = _fixes.last;
    if (last.at.difference(first.at) < _atLeast) return false;
    final half = first.at.add(last.at.difference(first.at) ~/ 2);
    final middle = _fixes.firstWhere((fix) => !fix.at.isBefore(half));
    return _speed(first, middle) >= _rideMps &&
        _speed(middle, last) >= _rideMps &&
        _speed(first, last) >= _rideMps;
  }

  static double _speed(
    ({double lat, double lon, DateTime at}) from,
    ({double lat, double lon, DateTime at}) to,
  ) {
    final seconds = to.at.difference(from.at).inMilliseconds / 1000;
    if (seconds <= 0) return 0;
    return haversineM(from.lat, from.lon, to.lat, to.lon) / seconds;
  }

  bool riding(DateTime now) => _until?.isAfter(now) ?? false;
}
