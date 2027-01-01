import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:http/http.dart' as http;

import '../tour/playback_policy.dart';
import '../tour/traveler_state.dart';
import 'host_settings.dart';

class TourApiException implements Exception {
  TourApiException(this.message, {this.statusCode});

  final String message;

  /// 主機有回應但拒絕時的 HTTP 狀態碼；連不上、逾時等沒有回應的情況是 null。
  final int? statusCode;

  @override
  String toString() => 'TourApiException: $message';
}

/// GET，連線出錯時立刻再試一次：走在外面訊號常常只斷一下，馬上重連多半就好。
/// 只用在讀取，重送也沒有副作用。逾時不重試（已經等夠久了），兩次合計不超過 [timeout]。
Future<http.Response> getWithRetry(
  http.Client client,
  Uri uri, {
  required Map<String, String> headers,
  required Duration timeout,
}) async {
  final elapsed = Stopwatch()..start();
  try {
    return await client.get(uri, headers: headers).timeout(timeout);
  } on TimeoutException {
    rethrow;
  } on Exception {
    final left = timeout - elapsed.elapsed;
    if (left <= Duration.zero) rethrow;
    return client.get(uri, headers: headers).timeout(left);
  }
}

/// 對主機送出請求：位址正規化、帶 token、逾時，以及把所有失敗統一成 [TourApiException]。
class HostHttp {
  HostHttp(this._http, {this.timeout = const Duration(seconds: 10)});

  final http.Client _http;
  final Duration timeout;

  Future<http.Response> send(
    HostSettings settings,
    Future<http.Response> Function(Uri uri, Map<String, String> headers) call,
    String path, {
    Map<String, String>? query,
    Duration? timeout,
  }) async {
    final (uri, headers) = _target(settings, path, query);
    try {
      final response = await call(
        uri,
        headers,
      ).timeout(timeout ?? this.timeout);
      _requireOk(path, response.statusCode);
      return response;
    } on TourApiException {
      rethrow;
    } on Exception catch (error) {
      throw TourApiException('$path failed: $error');
    }
  }

  Future<http.Response> get(
    HostSettings settings,
    String path, {
    Map<String, String>? query,
  }) => send(
    settings,
    (uri, headers) =>
        getWithRetry(_http, uri, headers: headers, timeout: timeout),
    path,
    query: query,
  );

  Future<http.Response> post(
    HostSettings settings,
    String path, {
    Map<String, Object>? body,
    Map<String, String>? query,
    Duration? timeout,
  }) => send(
    settings,
    (uri, headers) => _http.post(
      uri,
      headers: {
        ...headers,
        if (body != null) 'Content-Type': 'application/json',
      },
      body: body == null ? null : jsonEncode(body),
    ),
    path,
    query: query,
    timeout: timeout,
  );

  /// 下載檔案：不限總時間，只看多久沒收到新資料（[idle]，等第一個位元組也算）。訊號弱的時候慢不等於斷線。
  ///
  /// 沒收完（斷線、比主機說的短）一律是失敗，不會回傳半個檔案。連線出錯立刻從頭再試一次（同
  /// [getWithRetry]），等太久的不重試；放棄時會中止請求，不留在背後占頻寬。
  Future<Uint8List> download(
    HostSettings settings,
    String path, {
    Map<String, String>? query,
    required Duration idle,
  }) async {
    final (uri, headers) = _target(settings, path, query);
    Future<Uint8List> attempt() async {
      final abort = Completer<void>();
      try {
        final request = http.AbortableRequest(
          'GET',
          uri,
          abortTrigger: abort.future,
        )..headers.addAll(headers);
        final response = await _http.send(request).timeout(idle);
        if (response.statusCode != 200) {
          // 沒有人讀的回應會一直占著連線（中止也要有人開始讀才生效）：不要內容，直接掛斷
          unawaited(response.stream.listen(null, onError: (_) {}).cancel());
        }
        _requireOk(path, response.statusCode);
        final bytes = BytesBuilder(copy: false);
        await for (final chunk in response.stream.timeout(idle)) {
          bytes.add(chunk);
        }
        final expected = response.contentLength;
        if (expected != null && bytes.length != expected) {
          throw http.ClientException('got ${bytes.length} of $expected bytes');
        }
        return bytes.takeBytes();
      } finally {
        abort.complete(); // 已經收完的話沒有作用
      }
    }

    try {
      try {
        return await attempt();
      } on TimeoutException {
        rethrow;
      } on TourApiException {
        rethrow; // 主機有回應，只是拒絕
      } on Exception {
        return await attempt();
      }
    } on TourApiException {
      rethrow;
    } on Exception catch (error) {
      throw TourApiException('$path failed: $error');
    }
  }

  static (Uri, Map<String, String>) _target(
    HostSettings settings,
    String path,
    Map<String, String>? query,
  ) {
    final base = Uri.tryParse(_normalise(settings.url));
    if (base == null || base.host.isEmpty) {
      throw TourApiException('host is not configured');
    }
    return (
      base.replace(path: path, queryParameters: query),
      {if (settings.token.isNotEmpty) 'X-Buddy-Token': settings.token},
    );
  }

  static void _requireOk(String path, int statusCode) {
    if (statusCode == 200) return;
    throw TourApiException(
      '$path answered $statusCode',
      statusCode: statusCode,
    );
  }

  static String _normalise(String raw) {
    var text = raw.trim();
    if (text.isEmpty) return '';
    if (!text.contains('://')) text = 'http://$text';
    return text.replaceFirst(RegExp(r'/+$'), '');
  }
}

/// 位置、行進方向、旅人狀態與當地時間：旅程回報與提問共用的欄位（主機的 `FixBody`）。
Map<String, Object> locationBody(
  PositionFix fix,
  TravelerState traveler, {
  Duration? offset,
}) => {
  'lat': fix.lat,
  'lon': fix.lon,
  if (fix.heading != null) 'heading_deg': fix.heading!,
  if (traveler.mode == TravelMode.driving && fix.speedKmh != null)
    'speed_kmh': fix.speedKmh!.round(),
  ...traveler.toJson(),
  'local_time': isoWithOffset(fix.time, offset: offset),
};
