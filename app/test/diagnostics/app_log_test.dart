import 'dart:convert';
import 'dart:io';

import 'package:buddy_tour/diagnostics/app_log.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  late Directory root;
  final now = DateTime.utc(2026, 12, 25, 7, 30);

  setUp(() => root = Directory.systemTemp.createTempSync('app-log'));
  tearDown(() => root.deleteSync(recursive: true));

  FileAppLog makeLog({
    int maxBytes = 1000000,
    List<String> secrets = const [],
    Directory? directory,
  }) => FileAppLog(
    directory ?? root,
    maxBytes: maxBytes,
    secrets: () => secrets,
    clock: () => now,
  );

  Future<List<Map<String, dynamic>>> read(FileAppLog log) async => [
    for (final file in await log.files())
      for (final line in await file.readAsLines())
        jsonDecode(line) as Map<String, dynamic>,
  ];

  test('writes one JSON object per line, in order, with the time', () async {
    final log = makeLog();
    log.add('location', {'lat': 25.056, 'accuracy_m': 8.5});
    log.add('poll', {'ok': true});

    expect(await read(log), [
      {
        'time': '2026-12-25T07:30:00+00:00',
        'event': 'location',
        'lat': 25.056,
        'accuracy_m': 8.5,
      },
      {'time': '2026-12-25T07:30:00+00:00', 'event': 'poll', 'ok': true},
    ]);
  });

  test('keeps what an earlier run of the app wrote', () async {
    final before = makeLog()..add('before');
    await before.files();
    final after = makeLog()..add('after');

    expect((await read(after)).map((e) => e['event']), ['before', 'after']);
  });

  test('rotates at the size limit and keeps only the latest part', () async {
    final log = makeLog(maxBytes: 1000);
    for (var i = 0; i < 100; i++) {
      log.add('entry', {'i': i});
    }

    final entries = await read(log);
    final total = [
      for (final file in await log.files()) file.lengthSync(),
    ].fold(0, (a, b) => a + b);
    expect(total, lessThanOrEqualTo(2000));
    // 最舊的丟掉、最新的都在，中間沒有缺
    expect(entries.last['i'], 99);
    expect(entries.first['i'], greaterThan(0));
    expect(entries.length, 100 - (entries.first['i'] as int));
  });

  test('clearing removes everything, later entries are still kept', () async {
    final log = makeLog(maxBytes: 200);
    for (var i = 0; i < 20; i++) {
      log.add('entry', {'i': i});
    }
    await log.clear();
    expect(await log.files(), isEmpty);

    log.add('after');
    expect((await read(log)).map((e) => e['event']), ['after']);
  });

  test('a log that cannot be written never throws', () async {
    final notADirectory = File('${root.path}/file')..writeAsStringSync('x');
    final log = makeLog(directory: Directory('${notADirectory.path}/log'));

    log.add('entry');
    log.add('unencodable', {'value': Object()});

    expect(await log.files(), isEmpty);
    await log.clear();
  });

  group('never contains the token or the host address', () {
    Future<String> logged(
      String text, {
      List<String> secrets = const [],
    }) async {
      final log = makeLog(secrets: secrets)
        ..add('error', {
          'message': text,
          'nested': {
            'list': [text],
          },
        });
      return (await (await log.files()).single.readAsString());
    }

    test('in the message of a failed connection', () async {
      final text = await logged(
        'TourApiException: /v1/tour/narrations failed: ClientException with '
        'SocketException: Connection refused (OS Error: Connection refused, '
        'errno = 61), address = 100.64.0.1, port = 51234, '
        'uri=http://100.64.0.1:8765/v1/tour/narrations?after=0',
      );

      expect(text, isNot(contains('100.64.0.1')));
      expect(text, isNot(contains('8765')));
      expect(text, contains('Connection refused')); // 原因要留著
      expect(text, contains('/v1/tour/narrations'));
    });

    test('when the host has a name', () async {
      final text = await logged(
        "Failed host lookup: 'my-mac.tail1234.ts.net' "
        'uri=http://my-mac.tail1234.ts.net:8765/v1/status, '
        "Failed host lookup: 'my-mac', retry.http://my-mac:8765/v1/status",
      );

      expect(text, isNot(contains('my-mac')));
      expect(text, isNot(contains('tail1234')));
    });

    test('when the address is IPv6', () async {
      final text = await logged(
        'address = fd7a:115c:a1e0::1, port = 1, '
        'uri=http://[fd7a:115c:a1e0::1]:8765/v1/status, '
        'connection timed out, host: fd7a:115c:a1e0::1, port: 8765',
      );

      expect(text, isNot(contains('fd7a')));
      expect(text, isNot(contains('a1e0')));
    });

    test('without holding up the app on long text', () {
      for (final text in ['a.' * 8000, 'a-' * 8000, 'a' * 16000]) {
        final elapsed = Stopwatch()..start();
        redact(text, const []);
        expect(elapsed.elapsedMilliseconds, lessThan(300));
      }
    });

    test('whatever the configured values look like', () async {
      final text = await logged(
        'header X-Buddy-Token: s3"cret for homemac',
        secrets: ['s3"cret', 'homemac', ''],
      );

      expect(text, isNot(contains('cret')));
      expect(text, isNot(contains('homemac')));
      expect(text, contains('header'));
    });
  });

  test('hostSecrets covers the token, the address and the bare host', () {
    expect(
      hostSecrets(url: 'http://homemac:8765/', token: 'tok'),
      containsAll(['tok', 'http://homemac:8765/', 'homemac']),
    );
    expect(hostSecrets(url: 'homemac:8765', token: ''), contains('homemac'));
  });

  group('capturing what nobody caught', () {
    test('Flutter errors, uncaught async errors and debug prints', () async {
      final log = makeLog();
      final flutterErrors = FlutterError.onError;
      final uncaught = PlatformDispatcher.instance.onError;
      final print = debugPrint;
      final presented = <Object>[];
      final printed = <String?>[];
      FlutterError.onError = (details) => presented.add(details.exception);
      debugPrint = (message, {wrapWidth}) => printed.add(message);
      final bool handled;
      try {
        captureErrors(log);
        FlutterError.onError!(
          FlutterErrorDetails(exception: StateError('widget')),
        );
        handled = PlatformDispatcher.instance.onError!(
          StateError('async'),
          StackTrace.fromString('#0 somewhere'),
        );
        debugPrint('下載 A 失敗');
      } finally {
        FlutterError.onError = flutterErrors;
        PlatformDispatcher.instance.onError = uncaught;
        debugPrint = print;
      }

      final entries = await read(log);
      expect(entries.map((e) => e['event']), [
        'flutter_error',
        'uncaught_error',
        'debug',
      ]);
      expect(entries[0]['error'], contains('widget'));
      expect(entries[1]['error'], contains('async'));
      expect(entries[1]['stack'], contains('somewhere'));
      expect(entries[2]['message'], '下載 A 失敗');
      // 原本的行為照舊：主控台仍看得到
      expect(presented, hasLength(1));
      expect(printed, ['下載 A 失敗']);
      expect(handled, isFalse);
    });
  });
}
