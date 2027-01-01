import 'dart:convert';
import 'dart:math' as math;

import 'package:http/http.dart' as http;

import '../host/host_http.dart';
import '../host/host_settings.dart';

/// Claude 可以用幾次、用了幾次（主機的 `GET /v1/claude`）。
class ClaudeLimits {
  const ClaudeLimits({
    required this.perTrip,
    required this.total,
    required this.totalUsed,
    this.tripUsed,
  });

  final int perTrip;
  final int total;
  final int totalUsed;

  /// 這一趟用了幾次；沒有旅程時是 null。
  final int? tripUsed;

  int get totalLeft => math.max(0, total - totalUsed);

  /// 這一趟照「每一趟最多」還剩幾次；沒有旅程時是整趟的次數。
  int get tripLeft => math.max(0, perTrip - (tripUsed ?? 0));

  /// 現在還能用幾次。
  int get left => math.min(tripLeft, totalLeft);

  ClaudeLimits copyWith({int? perTrip, int? total}) => ClaudeLimits(
    perTrip: perTrip ?? this.perTrip,
    total: total ?? this.total,
    totalUsed: totalUsed,
    tripUsed: tripUsed,
  );

  factory ClaudeLimits.fromJson(Map<String, dynamic> json) => ClaudeLimits(
    perTrip: json['per_trip'] as int,
    total: json['total'] as int,
    totalUsed: json['total_used'] as int,
    tripUsed: json['trip_used'] as int?,
  );
}

abstract class ClaudeApi {
  Future<ClaudeLimits> read(HostSettings settings);

  /// 改上限，沒給的維持原樣；回傳改好之後的。
  Future<ClaudeLimits> change(
    HostSettings settings, {
    int? perTrip,
    int? total,
  });
}

class HttpClaudeApi implements ClaudeApi {
  HttpClaudeApi(http.Client client) : _host = HostHttp(client);

  static const _path = '/v1/claude';

  final HostHttp _host;

  @override
  Future<ClaudeLimits> read(HostSettings settings) async =>
      _parse(await _host.get(settings, _path));

  @override
  Future<ClaudeLimits> change(
    HostSettings settings, {
    int? perTrip,
    int? total,
  }) async => _parse(
    await _host.post(
      settings,
      _path,
      body: {'per_trip': ?perTrip, 'total': ?total},
    ),
  );

  static ClaudeLimits _parse(http.Response response) {
    try {
      return ClaudeLimits.fromJson(
        jsonDecode(utf8.decode(response.bodyBytes)) as Map<String, dynamic>,
      );
    } on FormatException catch (error) {
      throw TourApiException('$_path 看不懂：$error');
    } on TypeError catch (error) {
      throw TourApiException('$_path 看不懂：$error');
    }
  }
}
