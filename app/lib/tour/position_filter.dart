import 'dart:math' as math;

import 'geo.dart';
import 'location_source.dart';

/// 定位可不可信：太粗的、跳得太快的不採用。
///
/// 真的搭車、出捷運站時不能卡在舊位置，所以跳動只是先不信：連續 [convincedAfter] 筆都說跳過去了就認了；
/// 中間隔得夠久（地下沒有定位）、換算下來不算快的，第一筆就採用。
class PositionFilter {
  PositionFilter({
    this.maxErrorM = 100,
    this.maxSpeedMps = 40,
    this.jumpSlackM = 100,
    this.convincedAfter = 3,
  });

  /// 誤差比這個大就不採用：介紹要走到 150 公尺內才講。
  final double maxErrorM;

  /// 比這個快（每小時 144 公里）就先當作漂移。
  final double maxSpeedMps;

  /// 兩筆之間不管隔多短，都容許差這麼多（兩邊的誤差）。
  final double jumpSlackM;
  final int convincedAfter;

  RawFix? _last; // 最近一筆採用的
  int _jumps = 0;
  int _rough = 0;
  bool _leftBehind = false;

  /// 太粗的定位也看得出已經離開最後採用的位置（例如搭上捷運）：不要再講那裡的事。
  bool get leftBehind => _leftBehind;

  /// 一直只有太粗的定位（或還沒有過夠準的）：值得讓使用者知道。
  bool get poor => _rough >= convincedAfter || (_last == null && _rough > 0);

  /// 不採用的原因；null＝採用。
  String? reject(RawFix fix) {
    final last = _last;
    final distance = last == null
        ? 0.0
        : haversineM(last.lat, last.lon, fix.lat, fix.lon);
    final error = fix.accuracy; // iOS 用負的表示這個座標無效
    if (error != null && (error < 0 || error > maxErrorM)) {
      _rough++;
      if (error > 0 && distance - error > 3 * maxErrorM) _leftBehind = true;
      return 'inaccurate';
    }
    if (_tooFast(last, fix, distance) && ++_jumps < convincedAfter) {
      return 'jump';
    }
    _last = fix;
    _jumps = 0;
    _rough = 0;
    _leftBehind = false;
    return null;
  }

  bool _tooFast(RawFix? last, RawFix fix, double distance) {
    final from = last?.time;
    final to = fix.time;
    if (from == null || to == null) return false;
    final seconds = to.difference(from).inMilliseconds / 1000;
    // 比上一筆還舊的是系統快取的位置：離得遠就不信
    return distance > jumpSlackM + maxSpeedMps * math.max(0, seconds);
  }
}
