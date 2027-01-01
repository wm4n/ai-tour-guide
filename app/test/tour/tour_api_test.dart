import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:buddy_tour/host/host_settings.dart';
import 'package:buddy_tour/tour/playback_policy.dart';
import 'package:buddy_tour/tour/tour_api.dart';
import 'package:buddy_tour/tour/traveler_state.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

const settings = HostSettings(url: 'http://100.64.0.1:8765', token: 's3cret');
final fix = PositionFix(
  lat: 25.056,
  lon: 121.51,
  heading: 200,
  time: DateTime.parse('2026-10-20T15:04:09+08:00'),
);
const traveler = TravelerState(
  mode: TravelMode.driving,
  companions: Companions.family,
  withChildren: true,
);

HttpTourApi apiWith(Future<http.Response> Function(http.Request) handler) =>
    HttpTourApi(MockClient(handler), offset: const Duration(hours: 8));

void main() {
  test('start posts the position together with the traveler state', () async {
    late http.Request seen;
    final api = apiWith((request) async {
      seen = request;
      return http.Response('{"status":"started"}', 200);
    });

    await api.start(settings, fix, traveler);

    expect(seen.method, 'POST');
    expect(seen.url.toString(), 'http://100.64.0.1:8765/v1/tour/start');
    expect(seen.headers['X-Buddy-Token'], 's3cret');
    expect(jsonDecode(seen.body), {
      'lat': 25.056,
      'lon': 121.51,
      'heading_deg': 200,
      'mode': 'driving',
      'companions': 'family',
      'with_children': true,
      'local_time': '2026-10-20T15:04:09+08:00',
    });
  });

  test('says when nobody is listening', () async {
    final seen = <Object?>[];
    final api = apiWith((request) async {
      seen.add((jsonDecode(request.body) as Map)['listening']);
      return http.Response('{}', 200);
    });

    await api.start(settings, fix, traveler, listening: false);
    await api.reportLocation(settings, fix, traveler, listening: false);
    await api.reportLocation(settings, fix, traveler);

    expect(seen, [false, false, null]); // 沒說就是在聽
  });

  test('heading is left out until it is known', () async {
    late http.Request seen;
    final api = apiWith((request) async {
      seen = request;
      return http.Response('{}', 200);
    });

    await api.reportLocation(
      settings,
      PositionFix(lat: 25.0, lon: 121.5, time: fix.time),
      traveler,
    );

    expect(seen.url.path, '/v1/tour/location');
    expect(jsonDecode(seen.body), isNot(contains('heading_deg')));
  });

  test('the average speed is reported only while driving', () async {
    final seen = <Object?>[];
    final bodies = <String>[];
    final api = apiWith((request) async {
      bodies.add(request.body);
      seen.add((jsonDecode(request.body) as Map)['speed_kmh']);
      return http.Response('{}', 200);
    });
    final fast = PositionFix(
      lat: fix.lat,
      lon: fix.lon,
      heading: fix.heading,
      time: fix.time,
      speedKmh: 71.6,
    );

    await api.reportLocation(settings, fast, traveler);
    await api.reportLocation(
      settings,
      fast,
      traveler.copyWith(mode: TravelMode.walking),
    );
    await api.reportLocation(settings, fix, traveler);

    expect(seen, [72, null, null]);
    final contract = File('../contract/tour-location.json').readAsStringSync();
    expect(jsonDecode(bodies.first), jsonDecode(contract));
  });

  test('end returns the usage summary the host sends back', () async {
    final api = apiWith(
      (request) async => http.Response(
        jsonEncode({
          'status': 'ended',
          'summary': {
            'calls': 4,
            'narrations': 3,
            'duration_seconds': 2400,
            'hit_limit': true,
            'utilization': {
              'five_hour': {'last': 0.38, 'change': 0.12},
              'seven_day': {'last': 0.47, 'change': 0.02},
            },
          },
        }),
        200,
      ),
    );

    final summary = await api.end(settings);

    expect(summary!.calls, 4);
    expect(summary.narrations, 3);
    expect(summary.durationSeconds, 2400);
    expect(summary.hitLimit, isTrue);
    expect(summary.utilization['five_hour']!.last, 0.38);
    expect(summary.utilization['five_hour']!.change, 0.12);
    expect(summary.utilization.keys, ['five_hour', 'seven_day']);
  });

  test('end gives no summary when the host has none to give', () async {
    final noSummary = apiWith(
      (request) async =>
          http.Response('{"status":"ended","summary":null}', 200),
    );
    final oldHost = apiWith(
      (request) async => http.Response('{"status":"ended"}', 200),
    );

    expect(await noSummary.end(settings), isNull);
    expect(await oldHost.end(settings), isNull);
  });

  test('end posts to /v1/tour/end', () async {
    late http.Request seen;
    final api = apiWith((request) async {
      seen = request;
      return http.Response('{}', 200);
    });

    await api.end(settings);

    expect(seen.method, 'POST');
    expect(seen.url.path, '/v1/tour/end');
  });

  test('a refused request carries the status code', () async {
    final api = apiWith((request) async => http.Response('gone', 404));

    await expectLater(
      api.downloadAudio(settings, 'wiki:A'),
      throwsA(
        isA<TourApiException>().having((e) => e.statusCode, 'statusCode', 404),
      ),
    );
  });

  test('a network failure has no status code', () async {
    final api = apiWith((request) async => throw http.ClientException('down'));

    await expectLater(
      api.downloadAudio(settings, 'wiki:A'),
      throwsA(
        isA<TourApiException>().having(
          (e) => e.statusCode,
          'statusCode',
          isNull,
        ),
      ),
    );
  });

  test('markPlayed tells the host which narration was heard', () async {
    late http.Request seen;
    final api = apiWith((request) async {
      seen = request;
      return http.Response('{"status":"ok"}', 200);
    });

    await api.markPlayed(settings, 'wiki:霞海城隍廟');

    expect(seen.method, 'POST');
    expect(seen.url.path, '/v1/tour/played');
    expect(seen.headers['X-Buddy-Token'], 's3cret');
    expect(jsonDecode(seen.body), {'id': 'wiki:霞海城隍廟', 'seconds_ago': 0});
  });

  test('markPlayed says how long ago it was heard (contract)', () async {
    late http.Request seen;
    final api = apiWith((request) async {
      seen = request;
      return http.Response('{"status":"ok"}', 200);
    });

    await api.markPlayed(
      settings,
      'wiki:霞海城隍廟',
      ago: const Duration(minutes: 20),
    );

    final contract = File('../contract/tour-played.json').readAsStringSync();
    expect(jsonDecode(seen.body), jsonDecode(contract));
  });

  test('poll asks for narrations after the cursor and parses them', () async {
    late http.Request seen;
    final api = apiWith((request) async {
      seen = request;
      return http.Response(
        jsonEncode({
          'active': true,
          'preparing': true,
          'stopped_reason': 'quota',
          'narrations': [
            {
              'seq': 3,
              'id': 'wiki:霞海城隍廟',
              'name': '霞海城隍廟',
              'lat': 25.0556,
              'lon': 121.5103,
              'audio_seconds': 34.7,
            },
          ],
        }),
        200,
        headers: {'content-type': 'application/json; charset=utf-8'},
      );
    });

    final poll = await api.poll(settings, after: 2);

    expect(seen.url.queryParameters, {'after': '2'});
    expect(poll.active, isTrue);
    expect(poll.preparing, isTrue);
    expect(poll.stoppedReason, 'quota');
    expect(poll.narrations.single.id, 'wiki:霞海城隍廟');
    expect(poll.narrations.single.audioSeconds, 34.7);
    // 舊主機沒有聲音鍵：不知道是哪個聲音
    expect(poll.voice, isNull);
    expect(poll.narrations.single.voice, isNull);
  });

  test('a story about the area says how far it reaches (contract)', () {
    final body = File(
      '../contract/tour-area-narration.json',
    ).readAsStringSync();

    final info = NarrationInfo.fromJson(
      jsonDecode(body) as Map<String, dynamic>,
    );

    expect((info.name, info.reachM), ('大同區：河邊的茶行', 6000));
  });

  test('the host\'s narrations poll is understood (contract)', () async {
    final body = File('../contract/tour-narrations.json').readAsStringSync();
    final api = apiWith(
      (request) async => http.Response.bytes(utf8.encode(body), 200),
    );

    final poll = await api.poll(settings, after: 0);

    expect(poll.voice, 'F2@1.2');
    expect(poll.narrations.single.voice, 'F2@1.2');
    expect(poll.narrations.single.id, 'wiki:霞海城隍廟');
    expect(poll.narrations.single.freshFor, isNull); // 稿子不會過期
    expect(poll.narrations.single.scriptVersion, 'acaaba4b3c94');
    expect(poll.narrations.single.forCompany, isTrue);
    expect(poll.narrations.single.reachM, isNull);
    expect(poll.narrations.single.links, [
      const NarrationLink(
        after: 'wiki:迪化街',
        version: '0123456789ab',
        audioSeconds: 5.2,
      ),
    ]);
  });

  test('how long a script stays true comes from the host', () {
    NarrationInfo parse(Map<String, Object?> extra) => NarrationInfo.fromJson({
      'seq': 1,
      'id': 'a',
      'name': 'A',
      'lat': 25.0,
      'lon': 121.5,
      'audio_seconds': 34.7,
      ...extra,
    });

    expect(parse({'fresh_seconds': 600}).freshFor, const Duration(minutes: 10));
    expect(parse({'fresh_seconds': null}).freshFor, isNull);
    // 舊主機不知道稿子會不會過期：照原本的 30 分鐘
    expect(parse({}).freshFor, const Duration(minutes: 30));
  });

  test('poll parses the host saying that writing keeps failing', () async {
    // 主機的測試保證 contract/ 和真的輸出一致
    final body = File('../contract/tour-llm-error.json').readAsStringSync();
    final api = apiWith(
      (request) async => http.Response.bytes(utf8.encode(body), 200),
    );

    final poll = await api.poll(settings, after: 0);

    expect(poll.stoppedReason, 'llm_error');
    expect(poll.active, isTrue);
    expect(poll.narrations, isEmpty);
  });

  test(
    'poll parses the start of every sentence, and copes with a host that has none',
    () async {
      Future<NarrationPoll> pollWith(Map<String, Object> extra) => apiWith(
        (request) async => http.Response(
          jsonEncode({
            'active': true,
            'preparing': false,
            'stopped_reason': null,
            'narrations': [
              {
                'seq': 1,
                'id': 'a',
                'name': 'A',
                'lat': 25.0,
                'lon': 121.5,
                'audio_seconds': 34.7,
                ...extra,
              },
            ],
          }),
          200,
        ),
      ).poll(settings, after: 0);

      final withStarts = await pollWith({
        'unit_starts': [0.0, 1.5, 3.5],
      });
      final without = await pollWith({});

      expect(withStarts.narrations.single.unitStarts, [0.0, 1.5, 3.5]);
      expect(without.narrations.single.unitStarts, isEmpty);
    },
  );

  test(
    'download returns the audio bytes, id passed as a query value',
    () async {
      late http.Request seen;
      final api = apiWith((request) async {
        seen = request;
        return http.Response.bytes([1, 2, 3], 200);
      });

      final bytes = await api.downloadAudio(settings, 'wiki:霞海城隍廟');

      expect(bytes, [1, 2, 3]);
      expect(seen.url.path, '/v1/tour/audio');
      expect(seen.url.queryParameters, {'id': 'wiki:霞海城隍廟'});
    },
  );

  test('the audio of a link is asked for by the story before it', () async {
    late http.Request seen;
    final api = apiWith((request) async {
      seen = request;
      return http.Response.bytes([1], 200);
    });

    await api.downloadAudio(settings, 'wiki:B', after: 'wiki:A');

    expect(seen.url.path, '/v1/tour/audio');
    expect(seen.url.queryParameters, {'id': 'wiki:B', 'after': 'wiki:A'});
  });

  test('an older host sends no links', () {
    final parsed = NarrationInfo.fromJson({
      'seq': 1,
      'id': 'a',
      'name': 'A',
      'lat': 25.0,
      'lon': 121.5,
      'audio_seconds': 34.7,
    });

    expect(parsed.links, isEmpty);
    expect(parsed.scriptVersion, isNull);
    expect(parsed.forCompany, isNull);
  });

  test('a non-200 answer is an error', () async {
    final api = apiWith((_) async => http.Response('nope', 409));

    expect(
      api.reportLocation(settings, fix, traveler),
      throwsA(isA<TourApiException>()),
    );
  });

  group('a connection that fails', () {
    test('is tried once more right away when only reading', () async {
      var requests = 0;
      final api = apiWith((_) async {
        if (++requests == 1) throw http.ClientException('reset');
        return http.Response.bytes([1, 2], 200);
      });

      expect(await api.downloadAudio(settings, 'A'), [1, 2]);
      expect(requests, 2);
    });

    test('is tried only once more', () async {
      var requests = 0;
      final api = apiWith((_) async {
        requests++;
        throw http.ClientException('down');
      });

      await expectLater(
        api.downloadAudio(settings, 'A'),
        throwsA(isA<TourApiException>()),
      );
      expect(requests, 2);
    });

    test('is not repeated for a request that changes something', () async {
      var requests = 0;
      final api = apiWith((_) async {
        requests++;
        throw http.ClientException('reset');
      });

      await expectLater(
        api.markPlayed(settings, 'A'),
        throwsA(isA<TourApiException>()),
      );
      expect(requests, 1);
    });

    test('an answer from the host is never asked for again', () async {
      var requests = 0;
      final api = apiWith((_) async {
        requests++;
        return http.Response('', 503);
      });

      await expectLater(
        api.downloadAudio(settings, 'A'),
        throwsA(isA<TourApiException>()),
      );
      expect(requests, 1);
    });

    test('a timeout is not repeated: it already waited long enough', () async {
      var requests = 0;
      final api = HttpTourApi(
        MockClient((_) {
          requests++;
          return Completer<http.Response>().future;
        }),
        timeout: const Duration(milliseconds: 20),
      );

      await expectLater(
        api.poll(settings, after: 0),
        throwsA(isA<TourApiException>()),
      );
      expect(requests, 1);
    });

    test('both attempts together stay within the time limit', () async {
      var requests = 0;
      final api = HttpTourApi(
        MockClient((_) {
          if (++requests == 1) throw http.ClientException('reset');
          return Completer<http.Response>().future;
        }),
        timeout: const Duration(milliseconds: 500),
      );

      await expectLater(
        api.poll(settings, after: 0).timeout(const Duration(seconds: 20)),
        throwsA(isA<TourApiException>()),
      );
      expect(requests, 2);
    });
  });

  group('downloading audio from a real socket', () {
    late ServerSocket server;
    var connections = 0;

    /// 主機先說有 [length] 個位元組，再由 [body] 決定怎麼給。
    Future<HttpTourApi> serve(
      int length,
      Future<void> Function(Socket socket) body, {
      Duration idle = const Duration(milliseconds: 400),
      String status = '200 OK',
      void Function()? onHungUp,
    }) async {
      connections = 0;
      server = await ServerSocket.bind(InternetAddress.loopbackIPv4, 0);
      server.listen((socket) {
        connections++;
        socket.done.ignore();
        socket.listen(
          (_) async {
            socket.write(
              'HTTP/1.1 $status\r\ncontent-type: audio/wav\r\n'
              'content-length: $length\r\n\r\n',
            );
            await body(socket);
          },
          onError: (_) {},
          onDone: onHungUp,
        );
      });
      final client = http.Client();
      addTearDown(() async {
        client.close();
        await server.close();
      });
      return HttpTourApi(
        client,
        timeout: const Duration(milliseconds: 400),
        downloadIdle: idle,
      );
    }

    HostSettings local() =>
        HostSettings(url: 'http://127.0.0.1:${server.port}', token: '');

    test('slow is fine as long as data keeps coming', () async {
      final api = await serve(10, (socket) async {
        for (var i = 0; i < 10; i++) {
          await Future<void>.delayed(const Duration(milliseconds: 100));
          socket.add([i]);
          await socket.flush();
        }
      });

      // 全部要 1 秒，比任何一個逾時都長
      final bytes = await api.downloadAudio(local(), 'A');

      expect(bytes, Uint8List.fromList(List.generate(10, (i) => i)));
      expect(connections, 1);
    });

    test('data that stops coming is given up on', () async {
      final api = await serve(10, (socket) async {
        socket.add([1, 2, 3]);
        await socket.flush(); // 之後就沒有了，也不掛斷
      });

      await expectLater(
        api.downloadAudio(local(), 'A').timeout(const Duration(seconds: 10)),
        throwsA(isA<TourApiException>()),
      );
      expect(connections, 1); // 已經等夠久了，不馬上再來一次
    });

    test('a refused download lets go of the connection', () async {
      final hungUp = Completer<void>();
      final api = await serve(
        1000,
        (socket) async {
          socket.add([1, 2, 3]); // 說明還沒給完
          await socket.flush();
        },
        status: '503 Service Unavailable',
        onHungUp: hungUp.complete,
      );

      await expectLater(
        api.downloadAudio(local(), 'A'),
        throwsA(
          isA<TourApiException>().having((e) => e.statusCode, 'code', 503),
        ),
      );
      await hungUp.future.timeout(const Duration(seconds: 2));
    });

    test('half a file is an error, never half a narration', () async {
      final api = await serve(10, (socket) async {
        socket.add([1, 2, 3]);
        await socket.flush();
        socket.destroy();
      });

      await expectLater(
        api.downloadAudio(local(), 'A'),
        throwsA(isA<TourApiException>()),
      );
    });
  });

  test('audio shorter than the host announced is an error', () async {
    final api = HttpTourApi(
      MockClient.streaming(
        (request, _) async => http.StreamedResponse(
          Stream.value([1, 2, 3]),
          200,
          contentLength: 10,
        ),
      ),
    );

    await expectLater(
      api.downloadAudio(settings, 'A'),
      throwsA(isA<TourApiException>()),
    );
  });

  test('giving up on a download aborts the request', () async {
    Future<void>? aborted;
    final api = HttpTourApi(
      MockClient.streaming((request, _) async {
        aborted = (request as http.Abortable).abortTrigger;
        return http.StreamedResponse(StreamController<List<int>>().stream, 200);
      }),
      downloadIdle: const Duration(milliseconds: 20),
    );

    await expectLater(
      api.downloadAudio(settings, 'A'),
      throwsA(isA<TourApiException>()),
    );
    await aborted!.timeout(const Duration(seconds: 1));
  });

  test('a network failure is an error too', () async {
    final api = apiWith((_) async => throw http.ClientException('down'));

    expect(api.poll(settings, after: 0), throwsA(isA<TourApiException>()));
  });

  test('an unconfigured host is an error', () async {
    final api = apiWith((_) async => http.Response('{}', 200));

    expect(
      api.end(const HostSettings(url: '', token: '')),
      throwsA(isA<TourApiException>()),
    );
  });
}
