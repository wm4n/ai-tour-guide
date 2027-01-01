import 'dart:async';

import 'package:buddy_tour/host/host_connection.dart';
import 'package:buddy_tour/host/host_http.dart';
import 'package:buddy_tour/host/host_settings.dart';
import 'package:buddy_tour/tour/tour_controller.dart';
import 'package:buddy_tour/usage/claude_api.dart';
import 'package:buddy_tour/usage/claude_controller.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'fakes.dart';

class _Tour extends TourController {
  _Tour(this.initial);
  final TourState initial;
  @override
  TourState build() => initial;
}

Future<(ProviderContainer, FakeClaudeApi)> make({String? stopped}) async {
  SharedPreferences.setMockInitialValues({'host.url': 'http://h:1'});
  final prefs = await SharedPreferences.getInstance();
  final api = FakeClaudeApi();
  final container = ProviderContainer(
    overrides: [
      sharedPreferencesProvider.overrideWithValue(prefs),
      claudeApiProvider.overrideWithValue(api),
      tourProvider.overrideWith(
        () => _Tour(TourState(active: stopped != null, stoppedReason: stopped)),
      ),
    ],
  );
  addTearDown(container.dispose);
  await container.read(claudeProvider.notifier).refresh();
  return (container, api);
}

void main() {
  test('numbers stop at round steps and at the ends', () {
    int? trip(int now, bool up) => ClaudeController.nextPerTrip(now, up: up);
    int? total(int now, bool up) => ClaudeController.nextTotal(now, up: up);

    expect((trip(40, true), trip(40, false)), (45, 35));
    expect((trip(42, true), trip(42, false)), (45, 40));
    expect((trip(5, false), trip(200, true)), (null, null));
    expect((trip(3, false), trip(3, true)), (null, 5)); // config.toml 寫得更低
    expect((total(200, true), total(200, false)), (210, 190));
    expect((total(5, false), total(0, false)), (0, null));
    expect((total(9995, true), total(10000, true)), (10000, null));
  });

  test('several taps show at once and are sent once', () async {
    final (container, api) = await make();
    final claude = container.read(claudeProvider.notifier);

    claude
      ..raiseTotal()
      ..raiseTotal()
      ..lowerPerTrip();

    expect(container.read(claudeProvider).limits!.total, 220);
    expect(container.read(claudeProvider).limits!.perTrip, 35);
    expect(api.changes, isEmpty);

    await claude.flush();
    expect(api.changes, [(35, 220)]);
    await claude.flush(); // 沒有新的就不再送
    expect(api.changes, hasLength(1));
  });

  test('taps while sending are sent afterwards and not overwritten', () async {
    final (container, api) = await make();
    final claude = container.read(claudeProvider.notifier);
    api.changeGate = Completer();
    claude.raiseTotal();
    final sending = claude.flush();
    await pumpEventQueue();

    claude.raiseTotal();
    unawaited(claude.refresh()); // 這時讀到的是舊的
    await pumpEventQueue();
    expect(container.read(claudeProvider).limits!.total, 220);

    api.changeGate!.complete();
    await sending;

    expect(api.changes, [(null, 210), (null, 220)]);
    expect(container.read(claudeProvider).limits!.total, 220);
  });

  test('a slow read from before a change does not undo it on screen', () async {
    final (container, api) = await make();
    final claude = container.read(claudeProvider.notifier);
    final gate = api.readGate = Completer<void>();
    final reading = claude.refresh();
    claude.raiseTotal();
    await claude.flush();

    gate.complete();
    await reading;

    expect(container.read(claudeProvider).limits!.total, 210);
  });

  test('a refused change goes back to the host\'s numbers', () async {
    final (container, api) = await make();
    final claude = container.read(claudeProvider.notifier);
    api.changeError = TourApiException('no', statusCode: 500);

    claude.raiseTotal();
    await claude.flush();

    final state = container.read(claudeProvider);
    expect(state.limits!.total, 200);
    expect(state.failure, contains('沒有改成'));
    await claude.refresh(); // 背景重讀不把說明洗掉
    expect(container.read(claudeProvider).failure, isNotNull);
    claude.opened();
    expect(container.read(claudeProvider).failure, isNull);
  });

  test('a change that arrived although the answer was lost is fine', () async {
    final (container, api) = await make();
    final claude = container.read(claudeProvider.notifier);
    api.changeError = TourApiException('timed out');
    api.limits = api.limits.copyWith(total: 210);

    claude.raiseTotal();
    await claude.flush();

    final state = container.read(claudeProvider);
    expect((state.limits!.total, state.failure), (210, null));
  });

  test('offline it says it is unsure and finds out later', () async {
    final (container, api) = await make();
    final claude = container.read(claudeProvider.notifier);
    api.changeError = api.readError = TourApiException('unreachable');

    claude.raiseTotal();
    await claude.flush();
    var state = container.read(claudeProvider);
    expect(state.limits, isNull);
    expect(state.failure, contains('不確定'));

    api.readError = null;
    claude.opened();
    await pumpEventQueue();
    state = container.read(claudeProvider);
    expect(state.limits!.total, 200);
    expect(state.failure, contains('沒有改成'));
  });

  test('says why the numbers cannot be read', () async {
    final (container, api) = await make();
    for (final (code, text) in [
      (404, '版本比較舊'),
      (401, 'Token'),
      (null, '連不上主機'),
    ]) {
      api.readError = TourApiException('x', statusCode: code);
      await container.read(claudeProvider.notifier).refresh();
      final state = container.read(claudeProvider);
      expect(state.limits, isNull);
      expect(state.unavailable, contains(text));
    }
  });

  test('raising a used-up limit says the stories go on', () async {
    final (container, api) = await make(stopped: 'llm_total');
    api.limits = const ClaudeLimits(perTrip: 40, total: 100, totalUsed: 105);
    final claude = container.read(claudeProvider.notifier);
    await claude.refresh();

    claude.raiseTotal(); // 110：剩 5 次
    await claude.flush();
    expect(container.read(claudeProvider).goingOn, isTrue);

    claude.lowerTotal(); // 又不夠了
    await claude.flush();
    expect(container.read(claudeProvider).goingOn, isFalse);

    claude.raiseTotal();
    await claude.flush();
    expect(container.read(claudeProvider).goingOn, isTrue);
    api.limits = const ClaudeLimits(perTrip: 40, total: 110, totalUsed: 110);
    await claude.refresh();
    expect(container.read(claudeProvider).goingOn, isFalse);
  });

  test('changing the host while sending shows the new one at once', () async {
    final (container, api) = await make();
    final claude = container.read(claudeProvider.notifier);
    api.changeGate = Completer();
    claude.raiseTotal();
    final sending = claude.flush();
    await pumpEventQueue();

    await container
        .read(settingsProvider.notifier)
        .save(const HostSettings(url: 'http://other:1', token: ''));
    await pumpEventQueue();
    expect(container.read(claudeProvider).limits!.total, 200);

    claude.lowerTotal(); // 舊的還沒回來，新的照樣能調
    final later = claude.flush();
    api.changeGate!.complete();
    await Future.wait([sending, later]);
    expect(container.read(claudeProvider).limits!.total, 190);
  });

  test('saving the same address reads the numbers again', () async {
    final (container, api) = await make();
    final claude = container.read(claudeProvider.notifier);
    api.readError = TourApiException('unreachable');
    await claude.refresh();
    expect(container.read(claudeProvider).unavailable, isNotNull);

    api.readError = null;
    await container
        .read(settingsProvider.notifier)
        .save(const HostSettings(url: 'http://h:1', token: ''));
    await pumpEventQueue();

    expect(container.read(claudeProvider).limits!.total, 200);
  });

  test('saving the same address keeps what was just pressed', () async {
    final (container, api) = await make();
    final claude = container.read(claudeProvider.notifier)..raiseTotal();

    await container
        .read(settingsProvider.notifier)
        .save(const HostSettings(url: 'http://h:1', token: ''));
    await claude.flush();

    expect(api.changes, [(null, 210)]);
    expect(container.read(claudeProvider).limits!.total, 210);
  });

  test('another host does not get changes meant for the first', () async {
    final (container, api) = await make();
    final claude = container.read(claudeProvider.notifier)..raiseTotal();

    await container
        .read(settingsProvider.notifier)
        .save(const HostSettings(url: 'http://other:1', token: ''));
    await claude.flush();
    await pumpEventQueue();

    expect(api.changes, isEmpty);
    expect(container.read(claudeProvider).limits!.total, 200);
  });
}
