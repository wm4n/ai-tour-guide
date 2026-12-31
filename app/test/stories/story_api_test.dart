import 'dart:convert';
import 'dart:io';

import 'package:buddy_tour/host/host_http.dart';
import 'package:buddy_tour/host/host_settings.dart';
import 'package:buddy_tour/stories/story_api.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

const settings = HostSettings(url: 'http://h:1', token: 's3cret');

void main() {
  test('reads the list the host is tested to send', () async {
    final body = File('../contract/stories.json').readAsBytesSync();
    late http.Request sent;
    final api = HttpStoryApi(
      MockClient((request) async {
        sent = request;
        return http.Response.bytes(body, 200);
      }),
    );

    final story = (await api.list(settings)).single;

    expect(sent.url.path, '/v1/stories');
    expect(sent.headers['X-Buddy-Token'], 's3cret');
    expect((story.id, story.place), ('0123456789abcdef0123', 'wiki:霞海城隍廟'));
    expect((story.name, story.audioSeconds), ('霞海城隍廟', 34.7));
    expect(story.unitStarts, [0.0, 4.5]);
    expect(story.readyAt.millisecondsSinceEpoch, 1767168000500);
  });

  test('anything else is an error the page can explain', () {
    for (final (body, status) in [
      ('不是 json', 200),
      ('{}', 200),
      ('{"stories": [{"id": 1}]}', 200),
      ('', 404), // 舊主機
    ]) {
      final api = HttpStoryApi(
        MockClient((_) async => http.Response.bytes(utf8.encode(body), status)),
      );
      expect(api.list(settings), throwsA(isA<TourApiException>()));
    }
  });

  test('downloads and skips by id', () async {
    final sent = <(String, String, String)>[];
    final api = HttpStoryApi(
      MockClient((request) async {
        sent.add((request.method, '${request.url}', request.body));
        return http.Response.bytes([1, 2, 3], 200);
      }),
    );

    expect(await api.download(settings, 'abc'), [1, 2, 3]);
    await api.skip(settings, 'abc');

    expect(sent, [
      ('GET', 'http://h:1/v1/stories/audio?id=abc', ''),
      ('POST', 'http://h:1/v1/stories/skip', '{"id":"abc"}'),
    ]);
  });
}
