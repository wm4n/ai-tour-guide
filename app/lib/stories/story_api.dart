import 'dart:convert';
import 'dart:typed_data';

import 'package:http/http.dart' as http;

import '../host/host_http.dart';
import '../host/host_settings.dart';

/// 路上準備好、還沒聽過的一段介紹。
class Story {
  const Story({
    required this.id,
    required this.place,
    required this.name,
    required this.audioSeconds,
    required this.readyAt,
    this.unitStarts = const [],
  });

  factory Story.fromJson(Map<String, dynamic> json) => Story(
    id: json['id'] as String,
    place: json['place'] as String,
    name: json['name'] as String,
    audioSeconds: (json['audio_seconds'] as num).toDouble(),
    readyAt: DateTime.fromMillisecondsSinceEpoch(
      ((json['ready_at'] as num) * 1000).round(),
    ),
    unitStarts: [
      for (final value in json['unit_starts'] as List)
        (value as num).toDouble(),
    ],
  );

  /// 哪一份錄音；同一個地方重寫過就不同。
  final String id;

  /// 哪個地方：和主動介紹的 id 相同。
  final String place;
  final String name;
  final double audioSeconds;
  final DateTime readyAt;

  /// 各句開始播放的秒數。
  final List<double> unitStarts;
}

abstract class StoryApi {
  /// 新的在前。
  Future<List<Story>> list(HostSettings settings);
  Future<Uint8List> download(HostSettings settings, String id);

  /// 不想聽：只從清單拿掉，主機不算講過。
  Future<void> skip(HostSettings settings, String id);
}

class HttpStoryApi implements StoryApi {
  HttpStoryApi(
    http.Client client, {
    Duration timeout = const Duration(seconds: 10),
    this.downloadIdle = const Duration(seconds: 20),
  }) : _host = HostHttp(client, timeout: timeout);

  final HostHttp _host;
  final Duration downloadIdle;

  @override
  Future<List<Story>> list(HostSettings settings) async {
    final response = await _host.get(settings, '/v1/stories');
    try {
      final json = jsonDecode(utf8.decode(response.bodyBytes)) as Map;
      return [
        for (final item in json['stories'] as List)
          Story.fromJson(item as Map<String, dynamic>),
      ];
    } on FormatException catch (error) {
      throw TourApiException('unexpected stories response: $error');
    } on TypeError catch (error) {
      throw TourApiException('unexpected stories response: $error');
    }
  }

  @override
  Future<Uint8List> download(HostSettings settings, String id) =>
      _host.download(
        settings,
        '/v1/stories/audio',
        query: {'id': id},
        idle: downloadIdle,
      );

  @override
  Future<void> skip(HostSettings settings, String id) =>
      _host.post(settings, '/v1/stories/skip', body: {'id': id});
}
