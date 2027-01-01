import 'geo.dart';

/// 最近兩分鐘的平均時速，停紅燈也算在內：分得出市區、郊區與高速公路，又不會一停一走就變來變去。
///
/// 停著的時候手機不會回報位置，所以用時間差算，不看單筆的瞬間速度。
class SpeedMeter {
  static const _window = Duration(minutes: 2);
  static const _atLeast = Duration(minutes: 1);

  final _fixes = <({double lat, double lon, DateTime at})>[];

  /// 加一筆定位，回傳目前的平均時速；時間還不夠長是 null。
  double? add(double lat, double lon, DateTime at) {
    _fixes
      ..add((lat: lat, lon: lon, at: at))
      ..removeWhere((fix) => at.difference(fix.at) > _window);
    final took = at.difference(_fixes.first.at);
    if (took < _atLeast) return null;
    var metres = 0.0;
    for (var i = 1; i < _fixes.length; i++) {
      final (from, to) = (_fixes[i - 1], _fixes[i]);
      metres += haversineM(from.lat, from.lon, to.lat, to.lon);
    }
    return metres / (took.inMilliseconds / 1000) * 3.6;
  }
}
