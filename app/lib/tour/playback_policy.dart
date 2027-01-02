import 'package:flutter/foundation.dart' show listEquals;

import 'geo.dart';

/// 一次定位：位置、時間，以及自己算出來的行進方向（可能還沒有）。
class PositionFix {
  const PositionFix({
    required this.lat,
    required this.lon,
    required this.time,
    this.heading,
    this.course,
    this.speedKmh,
  });

  final double lat;
  final double lon;
  final DateTime time;
  final double? heading;

  /// 走了一段路（40 公尺）才更新的走向：站著時定位飄動、過個馬路都不會變，用來分「已經過了沒有」。
  final double? course;

  /// 最近幾分鐘的平均時速（`SpeedMeter`）；還不知道是 null。
  final double? speedKmh;

  /// 同一個位置換一個方向（拍照時用指南針方向取代走路的方向）；[heading] 為 null 就是不帶方向。
  PositionFix withHeading(double? heading) => PositionFix(
    lat: lat,
    lon: lon,
    time: time,
    heading: heading,
    course: course,
    speedKmh: speedKmh,
  );

  /// 人還在這個位置、時間換成現在：站著不動就沒有新的定位，主機卻要靠當地時間知道已經傍晚了。
  PositionFix at(DateTime now) => PositionFix(
    lat: lat,
    lon: lon,
    time: now,
    heading: heading,
    course: course,
    speedKmh: speedKmh,
  );
}

/// 銜接句：剛聽完 [after] 那個地方的 [version] 那一份稿子時，先說這一句再開始講。
class NarrationLink {
  /// 不是接在某一段之後，而是這一段自己的開場：人還在附近時說的，與交代大概在哪裡的。
  static const near = '@near';
  static const far = '@far';

  const NarrationLink({
    required this.after,
    required this.version,
    required this.audioSeconds,
  });

  final String after;

  /// 同一個地方會換個角度重寫：講的是這一份稿子的內容。
  final String version;
  final double audioSeconds;

  @override
  bool operator ==(Object other) =>
      other is NarrationLink &&
      other.after == after &&
      other.version == version &&
      other.audioSeconds == audioSeconds;

  @override
  int get hashCode => Object.hash(after, version, audioSeconds);
}

/// 被問題打斷的介紹，與答完會從哪裡接著播；主機藉此知道他聽到哪裡。[after]：故事前面先說了哪一句
/// （[NarrationLink.after]），沒有是 null。
typedef InterruptedAt = ({String id, Duration at, String? after});

/// 主機通知「這一段準備好了」。
class NarrationInfo {
  const NarrationInfo({
    required this.seq,
    required this.id,
    required this.name,
    required this.lat,
    required this.lon,
    required this.audioSeconds,
    this.unitStarts = const [],
    this.voice,
    this.freshFor,
    this.scriptVersion,
    this.forCompany,
    this.reachM,
    this.links = const [],
  });

  factory NarrationInfo.fromJson(Map<String, dynamic> json) => NarrationInfo(
    seq: json['seq'] as int,
    id: json['id'] as String,
    name: json['name'] as String,
    lat: (json['lat'] as num).toDouble(),
    lon: (json['lon'] as num).toDouble(),
    audioSeconds: (json['audio_seconds'] as num).toDouble(),
    unitStarts: [
      for (final value in json['unit_starts'] as List? ?? const [])
        (value as num).toDouble(),
    ],
    voice: json['voice'] as String?,
    freshFor: _freshFor(json),
    scriptVersion: json['script_version'] as String?,
    forCompany: json['for_company'] as bool?,
    reachM: (json['reach_m'] as num?)?.toDouble(),
    links: [
      for (final link in json['links'] as List? ?? const [])
        NarrationLink(
          after: link['after'] as String,
          version: link['after_version'] as String,
          audioSeconds: (link['audio_seconds'] as num).toDouble(),
        ),
    ],
  );

  /// 舊主機沒說稿子會不會過期：當作 30 分鐘。
  static Duration? _freshFor(Map<String, dynamic> json) {
    if (!json.containsKey('fresh_seconds')) return const Duration(minutes: 30);
    final seconds = json['fresh_seconds'] as int?;
    return seconds == null ? null : Duration(seconds: seconds);
  }

  final int seq;
  final String id;
  final String name;
  final double lat;
  final double lon;
  final double audioSeconds;

  /// 各句（合成單位）開始播放的秒數；被問題打斷時回到那一句的開頭。舊主機沒給就是空的。
  final List<double> unitStarts;

  /// 這段是哪個聲音（聲音鍵）；舊主機沒給就是 null。
  final String? voice;

  /// 稿子從拿到起多久內不會說錯（「剛剛的某某」、時段會過期）；null＝一直都對。
  final Duration? freshFor;

  /// 是哪一份稿子；舊主機沒給就是 null。
  final String? scriptVersion;

  /// 是不是有別人一起聽時做的；null＝舊主機沒說。
  final bool? forCompany;

  /// 講的是這一帶、不是某個地方：離 [lat]、[lon] 這麼遠以內都能講。null＝講的是一個地方。
  final double? reachM;

  /// 可以接在哪幾段之後；舊主機沒給就是空的。
  final List<NarrationLink> links;

  /// 內容相同、手上的音檔可以沿用（主機重啟後會把同一份重新發布）。
  bool hasSameAudio(NarrationInfo other) =>
      id == other.id &&
      voice == other.voice &&
      scriptVersion == other.scriptVersion &&
      audioSeconds == other.audioSeconds &&
      listEquals(unitStarts, other.unitStarts) &&
      listEquals(links, other.links);
}

class QueuedNarration {
  const QueuedNarration(this.info, this.receivedAt);

  final NarrationInfo info;
  final DateTime receivedAt;

  /// 稿子說的話已經不對了。
  bool isStale(DateTime now) {
    final freshFor = info.freshFor;
    return freshFor != null && now.difference(receivedAt) >= freshFor;
  }
}

/// 「什麼時候講」的規則（設計文件第 7 節步驟 4）：只看位置、時間與狀態，不碰音訊，方便單元測試。
///
/// - 走到景點附近（[triggerRadiusM]）就講，同時有多段就先講最近的。
/// - 眼前沒有的話，已經過了、但還沒走遠（[staleDistanceM]）的也講：準備一段要一兩分鐘，常常做好時
///   人已經過去了。稿子會說出地名，也不說前後左右，過了再講不會錯。前方還遠的等靠近再講。
/// - 開車（[PlaybackPolicy.driving]）很快就經過：行進方向前方的放寬到 [aheadRadiusM]，而且先講前方的。
/// - 開得快時（[at]）放得更寬；高速公路上少講一點。
/// - 講這一帶的（[NarrationInfo.reachM]）在範圍裡都能講，有地方可講時先講地方。
/// - 還不知道行進方向時分不出過了沒有，只看 [triggerRadiusM]。
/// - 兩段之間至少隔 [minGap]，從上一段播完算起。
/// - 暫停主動介紹、或正在播另一段時，不開始新的。
/// - 音檔還沒抓好的先不排：不讓一段下載很慢的擋住別段。
/// - 稿子過期的（[QueuedNarration.isStale]）丟掉，不補講；沒有過期的，等多久都播。
/// - 走遠了（[isTooFar]）的先收起來，走回附近（[isBack]）再拿出來；要連續幾筆定位都太遠才算，
///   由旅程控制器數。
class PlaybackPolicy {
  const PlaybackPolicy({
    this.minGap = const Duration(seconds: 90),
    this.triggerRadiusM = 150,
    this.staleDistanceM = 500,
    this.returnDistanceM = 350,
  }) : aheadRadiusM = null;

  const PlaybackPolicy.driving({this.minGap = const Duration(seconds: 30)})
    : triggerRadiusM = 300,
      aheadRadiusM = 500,
      staleDistanceM = 1500,
      returnDistanceM = 1200;

  /// 郊區的路與高速公路：500 公尺十幾二十秒就過去了。
  const PlaybackPolicy._fast(this.minGap)
    : triggerRadiusM = 500,
      aheadRadiusM = 1000,
      staleDistanceM = 2500,
      returnDistanceM = 2000;

  // 和主機的 `OPEN_ROAD_KMH`、`HIGHWAY_KMH` 相同
  static const _openRoadKmh = 45;
  static const _highwayKmh = 75;
  static const _highwayGap = Duration(minutes: 2);

  /// 照平均時速 [kmh] 調整；走路的、還不知道多快的不變。
  PlaybackPolicy at(double? kmh) {
    if (aheadRadiusM == null || kmh == null || kmh < _openRoadKmh) return this;
    final quiet = kmh >= _highwayKmh && minGap < _highwayGap;
    return PlaybackPolicy._fast(quiet ? _highwayGap : minGap);
  }

  final Duration minGap;
  final double triggerRadiusM;

  /// 行進方向前方多遠就可以先講；null＝前方的也要走到 [triggerRadiusM] 內。
  final double? aheadRadiusM;
  final double staleDistanceM;

  /// 比 [staleDistanceM] 近一截：在邊界上走動時不會一直收起來又拿出來、重抓音檔。
  final double returnDistanceM;

  bool isTooFar(NarrationInfo info, PositionFix position) =>
      _distance(position, info) > (info.reachM ?? staleDistanceM);

  bool isBack(NarrationInfo info, PositionFix position) {
    final reach = info.reachM;
    return _distance(position, info) <=
        (reach == null ? returnDistanceM : reach * 0.8);
  }

  static double _distance(PositionFix position, NarrationInfo info) =>
      haversineM(position.lat, position.lon, info.lat, info.lon);

  /// 景點是不是在 [heading] 的前方（左右各 90 度以內）；還不知道方向是 null。
  static bool? _isAhead(
    PositionFix position,
    double? heading,
    NarrationInfo info,
  ) {
    if (heading == null) return null;
    final bearing = bearingDeg(position.lat, position.lon, info.lat, info.lon);
    return angleBetweenDeg(bearing, heading) <= 90;
  }

  /// 多優先講（小的先）；null＝現在不講。
  int? _priority(PositionFix position, NarrationInfo info, double distance) {
    final reach = info.reachM;
    if (reach != null) return distance <= reach ? 3 : null;
    final ahead = _isAhead(position, position.heading, info);
    final aheadRadius = aheadRadiusM;
    if (aheadRadius != null && ahead == true && distance <= aheadRadius) {
      return 0;
    }
    if (distance <= triggerRadiusM) return 1;
    // 走了一段的走向也背對它才算過了；已經轉身往回走（現在的方向朝著它）就等靠近
    final passed =
        ahead == false && _isAhead(position, position.course, info) == false;
    return passed && distance <= staleDistanceM ? 2 : null;
  }

  /// 現在該播哪一段；null＝先不播。
  QueuedNarration? decide({
    required DateTime now,
    required PositionFix? position,
    required List<QueuedNarration> queue,
    required DateTime? lastFinishedAt,
    required bool paused,
    required bool busy,
    bool Function(QueuedNarration item)? ready,
  }) {
    if (position == null || paused || busy) return null;

    final gapElapsed =
        lastFinishedAt == null || now.difference(lastFinishedAt) >= minGap;
    if (!gapElapsed) return null;

    QueuedNarration? best;
    var bestPriority = 0;
    var bestDistance = double.infinity;
    for (final item in queue) {
      if (item.isStale(now) || (ready != null && !ready(item))) continue;
      final distance = _distance(position, item.info);
      final priority = _priority(position, item.info, distance);
      if (priority == null) continue;
      if (best == null ||
          priority < bestPriority ||
          (priority == bestPriority && distance < bestDistance)) {
        best = item;
        bestPriority = priority;
        bestDistance = distance;
      }
    }
    return best;
  }
}
