import 'dart:async';

import 'package:flutter_compass/flutter_compass.dart';

/// 手機的指南針。拿著手機拍照、看畫面時，「眼前、左右」以它為準，不用走路的方向
/// （設計文件第 8 節第 4 點）。
abstract class CompassSource {
  /// 手機背面（鏡頭）現在對著的方向，度（0＝北，0～360）；讀不到（沒有感測器、逾時）時是 null。
  Future<double?> cameraHeading();

  /// 拿在手上看畫面時，人面對的方向；讀不到或讀不準時是 null。
  Future<double?> facing();
}

class FlutterCompassSource implements CompassSource {
  FlutterCompassSource({this.timeout = const Duration(seconds: 2)});

  final Duration timeout;

  @override
  Future<double?> cameraHeading() async {
    final event = await _first(
      (e) => (e.headingForCameraMode ?? e.heading) != null,
    );
    if (event == null) return null;
    return normalizeHeading((event.headingForCameraMode ?? event.heading)!);
  }

  @override
  Future<double?> facing() async {
    final event = await _first((e) => e.heading != null);
    return event == null
        ? null
        : facingFrom(
            top: event.heading!,
            camera: event.headingForCameraMode,
            accuracy: event.accuracy,
          );
  }

  Future<CompassEvent?> _first(bool Function(CompassEvent) usable) async {
    final events = FlutterCompass.events;
    if (events == null) return null;
    try {
      return await events.firstWhere(usable).timeout(timeout);
    } on TimeoutException {
      return null;
    } on StateError {
      return null; // 串流沒有任何讀數就結束了
    }
  }
}

/// 手機頂端與鏡頭對著的方向一致，才是拿在手上往前看。平放、直立或垂在身邊時兩者會差很多，
/// 分不出人面對哪裡；寧可說不知道，也不要把左右講反。
double? facingFrom({required double top, double? camera, double? accuracy}) {
  if (top < 0 || camera == null) return null; // 沒有真北時 iOS 給 -1
  if (accuracy == null || accuracy > 35) return null;
  final apart = (top - camera).abs() % 360;
  return (apart > 180 ? 360 - apart : apart) > 45
      ? null
      : normalizeHeading(top);
}

/// 把角度折回 0～360（感測器有時給負數）。
double normalizeHeading(double degrees) => (degrees % 360 + 360) % 360;

/// 開發用：固定的方向（模擬器沒有指南針）。
class FixedCompassSource implements CompassSource {
  FixedCompassSource(this.degrees);

  final double degrees;

  @override
  Future<double?> cameraHeading() async => degrees;

  @override
  Future<double?> facing() async => degrees;
}
