import 'dart:convert';
import 'dart:io';

import 'package:buddy_tour/host/host_http.dart';
import 'package:buddy_tour/host/host_settings.dart';
import 'package:buddy_tour/usage/claude_api.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

const settings = HostSettings(url: 'http://100.64.0.1:8765', token: 's3cret');

void main() {
  final body = File('../contract/claude.json').readAsStringSync();

  test('the host\'s limits are understood (contract)', () async {
    late http.Request sent;
    final api = HttpClaudeApi(
      MockClient((request) async {
        sent = request;
        return http.Response(body, 200);
      }),
    );

    final limits = await api.read(settings);

    expect((sent.method, sent.url.path), ('GET', '/v1/claude'));
    expect(sent.headers['X-Buddy-Token'], 's3cret');
    expect((limits.perTrip, limits.tripUsed), (40, 12));
    expect((limits.total, limits.totalUsed), (200, 166));
    expect((limits.tripLeft, limits.totalLeft, limits.left), (28, 34, 28));
  });

  test('only what was changed is sent', () async {
    final sent = <Object?>[];
    final api = HttpClaudeApi(
      MockClient((request) async {
        sent.add(jsonDecode(request.body));
        return http.Response(body, 200);
      }),
    );

    await api.change(settings, total: 210);
    await api.change(settings, perTrip: 45);

    expect(sent, [
      {'total': 210},
      {'per_trip': 45},
    ]);
  });

  test('an answer that makes no sense is a failure, not a crash', () async {
    for (final answer in ['<html>', '[]', '{}']) {
      final api = HttpClaudeApi(
        MockClient((_) async => http.Response(answer, 200)),
      );
      await expectLater(
        api.read(settings),
        throwsA(isA<TourApiException>()),
        reason: answer,
      );
    }
  });

  test('more used than allowed leaves nothing, not less than nothing', () {
    const limits = ClaudeLimits(
      perTrip: 5,
      tripUsed: 12,
      total: 100,
      totalUsed: 166,
    );
    expect((limits.tripLeft, limits.totalLeft, limits.left), (0, 0, 0));
  });
}
