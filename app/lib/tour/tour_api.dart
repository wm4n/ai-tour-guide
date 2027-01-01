import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:http/http.dart' as http;

import '../host/host_http.dart';
import '../host/host_settings.dart';
import 'playback_policy.dart';
import 'traveler_state.dart';

export '../host/host_http.dart' show TourApiException;

/// 停下來是因為使用者設的次數用完了；調高就會接著準備。
bool isOutOfCalls(String? stoppedReason) =>
    stoppedReason == 'llm_budget' || stoppedReason == 'llm_total';

class NarrationPoll {
  const NarrationPoll({
    required this.active,
    required this.preparing,
    required this.stoppedReason,
    required this.narrations,
    this.voice,
  });

  final bool active;
  final bool preparing;

  /// 主機目前的聲音（聲音鍵）；舊主機沒給就是 null。
  final String? voice;

  /// 主機停止準備的原因：`quota`（Claude 額度用完）、`llm_budget`（這一趟的呼叫次數用完）、
  /// `llm_total`（總次數用完）、`forbidden_model`、`llm_error`（寫稿連續失敗，主機仍在自己重試）。
  final String? stoppedReason;
  final List<NarrationInfo> narrations;
}

/// 本趟某個額度視窗（5 小時、7 天）的用量：結束時用了幾成、本趟增加幾成。
class WindowUse {
  const WindowUse({required this.last, required this.change});

  final double last;
  final double change;

  factory WindowUse.fromJson(Map<String, dynamic> json) => WindowUse(
    last: (json['last'] as num).toDouble(),
    change: (json['change'] as num).toDouble(),
  );
}

/// 主機在一趟結束時回報的用量摘要（完整報告留在主機上）。
class TourSummary {
  const TourSummary({
    required this.calls,
    required this.narrations,
    required this.durationSeconds,
    required this.hitLimit,
    required this.utilization,
  });

  final int calls;
  final int narrations;
  final int durationSeconds;
  final bool hitLimit;

  /// 視窗名稱（`five_hour`、`seven_day`）對應用量，順序照主機給的。
  final Map<String, WindowUse> utilization;

  factory TourSummary.fromJson(Map<String, dynamic> json) => TourSummary(
    calls: json['calls'] as int,
    narrations: json['narrations'] as int,
    durationSeconds: json['duration_seconds'] as int,
    hitLimit: json['hit_limit'] as bool,
    utilization: {
      for (final entry in (json['utilization'] as Map<String, dynamic>).entries)
        entry.key: WindowUse.fromJson(entry.value as Map<String, dynamic>),
    },
  );
}

abstract class TourApi {
  /// [listening] 為 false：使用者停著沒在聽，主機先不準備新的介紹。
  Future<void> start(
    HostSettings settings,
    PositionFix fix,
    TravelerState traveler, {
    bool listening = true,
  });
  Future<void> reportLocation(
    HostSettings settings,
    PositionFix fix,
    TravelerState traveler, {
    bool listening = true,
  });
  Future<TourSummary?> end(HostSettings settings);

  /// 這段介紹播完了，主機才把它記成「講過」。
  /// [ago] 是多久以前播完的：斷線時播完的會晚很久才送到。
  Future<void> markPlayed(
    HostSettings settings,
    String id, {
    Duration ago = Duration.zero,
  });
  Future<NarrationPoll> poll(HostSettings settings, {required int after});

  /// 這段介紹的聲音；給 [after] 就是它接在那一段之後的銜接句。
  Future<Uint8List> downloadAudio(
    HostSettings settings,
    String id, {
    String? after,
  });
}

class HttpTourApi implements TourApi {
  HttpTourApi(
    http.Client client, {
    Duration timeout = const Duration(seconds: 10),
    this.downloadIdle = const Duration(seconds: 20),
    this.offset,
  }) : _host = HostHttp(client, timeout: timeout);

  final HostHttp _host;

  /// 下載音檔（45 秒約 2.1 MB）時，這麼久沒收到新資料才放棄；不限總時間。
  final Duration downloadIdle;

  /// 回報當地時間用的時區偏移；測試時固定，平常用裝置的時區。
  final Duration? offset;

  @override
  Future<void> start(
    HostSettings settings,
    PositionFix fix,
    TravelerState traveler, {
    bool listening = true,
  }) => _host.post(
    settings,
    '/v1/tour/start',
    body: {
      ...locationBody(fix, traveler, offset: offset),
      if (!listening) 'listening': false,
    },
  );

  @override
  Future<void> reportLocation(
    HostSettings settings,
    PositionFix fix,
    TravelerState traveler, {
    bool listening = true,
  }) => _host.post(
    settings,
    '/v1/tour/location',
    body: {
      ...locationBody(fix, traveler, offset: offset),
      if (!listening) 'listening': false,
    },
  );

  @override
  Future<void> markPlayed(
    HostSettings settings,
    String id, {
    Duration ago = Duration.zero,
  }) => _host.post(
    settings,
    '/v1/tour/played',
    body: {'id': id, 'seconds_ago': ago.inSeconds},
  );

  /// 摘要只是附帶的：主機沒給或格式不對時回傳 null，不讓它擋住結束。
  @override
  Future<TourSummary?> end(HostSettings settings) async {
    final response = await _host.post(settings, '/v1/tour/end');
    try {
      final json = jsonDecode(utf8.decode(response.bodyBytes));
      final summary = json is Map<String, dynamic> ? json['summary'] : null;
      return summary is Map<String, dynamic>
          ? TourSummary.fromJson(summary)
          : null;
    } on FormatException {
      return null;
    } on TypeError {
      return null;
    }
  }

  @override
  Future<NarrationPoll> poll(
    HostSettings settings, {
    required int after,
  }) async {
    final response = await _host.get(
      settings,
      '/v1/tour/narrations',
      query: {'after': '$after'},
    );
    final json = jsonDecode(utf8.decode(response.bodyBytes));
    if (json is! Map<String, dynamic>) {
      throw TourApiException('unexpected narrations response');
    }
    return NarrationPoll(
      active: json['active'] as bool,
      preparing: json['preparing'] as bool,
      stoppedReason: json['stopped_reason'] as String?,
      voice: json['voice'] as String?,
      narrations: [
        for (final item in json['narrations'] as List)
          NarrationInfo.fromJson(item as Map<String, dynamic>),
      ],
    );
  }

  @override
  Future<Uint8List> downloadAudio(
    HostSettings settings,
    String id, {
    String? after,
  }) => _host.download(
    settings,
    '/v1/tour/audio',
    query: {'id': id, 'after': ?after},
    idle: downloadIdle,
  );
}
