import 'dart:async';

import 'package:buddy_tour/audio/audio_interruptions.dart';
import 'package:buddy_tour/audio/fixed_phrase.dart';
import 'package:buddy_tour/audio/phrase_player.dart';
import 'package:buddy_tour/audio/remote_controls.dart';
import 'package:buddy_tour/diagnostics/app_log.dart';
import 'package:buddy_tour/host/host_connection.dart';
import 'package:buddy_tour/tour/location_permission.dart';
import 'package:buddy_tour/tour/location_source.dart';
import 'package:buddy_tour/tour/playback_policy.dart';
import 'package:buddy_tour/tour/stop_reminder.dart';
import 'package:buddy_tour/tour/tour_api.dart';
import 'package:buddy_tour/tour/tour_controller.dart';
import 'package:buddy_tour/tour/traveler_state.dart';
import 'package:buddy_tour/tour/trip_store.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

import 'fakes.dart';
import 'package:shared_preferences/shared_preferences.dart';

NarrationInfo info(
  String id, {
  int seq = 1,
  double lat = placeLat,
  Duration? freshFor,
  bool? forCompany,
  double? reachM,
}) => NarrationInfo(
  seq: seq,
  id: id,
  name: '景點$id',
  lat: lat,
  lon: placeLon,
  audioSeconds: 30,
  freshFor: freshFor,
  forCompany: forCompany,
  reachM: reachM,
);

class Harness {
  Harness(this.api);

  final FakeTourApi api;
  final location = FakeLocation();
  final player = FakePlayer();
  final remote = FakeRemote();
  final phrases = FakePhrases();
  final log = FakeAppLog();
  final reminder = FakeReminder();

  /// 目前的聲音是不是只能從手機喇叭出來。
  var onSpeaker = false;
  late final interruptions = AudioInterruptions(
    phoneSpeakersOnly: () async => onSpeaker,
  );
  var now = DateTime(2026, 10, 20, 15, 0);
  late SharedPreferences prefs;
  late ProviderContainer container;

  TourController get tour => container.read(tourProvider.notifier);
  TourState get state => container.read(tourProvider);

  Future<void> settle() => pumpEventQueue();

  Future<void> travelBy(TravelMode mode) => container
      .read(travelerProvider.notifier)
      .save(container.read(travelerProvider).copyWith(mode: mode));

  /// 走到某處並讓控制器處理（定位與輪詢）。
  Future<void> moveTo(RawFix fix) async {
    location.controller.add(fix);
    await settle();
  }

  Future<void> tick({Duration after = Duration.zero}) async {
    now = now.add(after);
    await tour.tick();
    await settle();
  }
}

Future<Harness> makeHarness({
  FakeTourApi? api,
  bool configured = true,
  PlaybackPolicy? policy, // 沒給就照目前走路／開車選
  Duration reportInterval = Duration.zero,
  Map<String, Object> stored = const {},
  Duration? linkWait,
}) async {
  SharedPreferences.setMockInitialValues({
    if (configured) 'host.url': 'http://h:1',
    ...stored,
  });
  final prefs = await SharedPreferences.getInstance();
  final h = Harness(api ?? FakeTourApi())..prefs = prefs;
  h.container = ProviderContainer(
    overrides: [
      sharedPreferencesProvider.overrideWithValue(prefs),
      tourApiProvider.overrideWithValue(h.api),
      locationSourceProvider.overrideWithValue(h.location),
      narrationPlayerProvider.overrideWithValue(h.player),
      remoteControlsProvider.overrideWithValue(h.remote),
      phrasePlayerProvider.overrideWithValue(h.phrases),
      appLogProvider.overrideWithValue(h.log),
      audioInterruptionsProvider.overrideWithValue(h.interruptions),
      stopReminderProvider.overrideWithValue(h.reminder),
      clockProvider.overrideWithValue(() => h.now),
      if (policy != null) playbackPolicyProvider.overrideWithValue(policy),
      tourTickIntervalProvider.overrideWithValue(const Duration(hours: 1)),
      locationReportIntervalProvider.overrideWithValue(reportInterval),
      if (linkWait != null) linkWaitProvider.overrideWithValue(linkWait),
    ],
  );
  addTearDown(h.container.dispose);
  // 讓控制器先建立（它會開始聽耳機指令）
  h.container.read(tourProvider);
  return h;
}

/// App 被系統關掉（沒有任何收尾），過了 [after] 又打開。
Future<Harness> relaunch(
  Harness killed, {
  Duration after = const Duration(minutes: 10),
}) async {
  await killed.settle();
  final prefs = killed.prefs;
  final stored = {for (final key in prefs.getKeys()) key: prefs.get(key)!};
  killed.container.dispose();
  final h = await makeHarness(stored: stored);
  h.now = killed.now.add(after);
  return h;
}

void main() {
  group('losing the headphones', () {
    Future<Harness> playing() async {
      final api = FakeTourApi()..queue([info('A')]);
      final h = await makeHarness(api: api);
      h.location.first = nearFix();
      await h.tour.start();
      await h.tick();
      expect(h.player.played, ['A']);
      return h;
    }

    test('pauses visibly instead of moving to the speaker', () async {
      final h = await playing();
      h.interruptions.loseHeadphones();
      await h.settle();

      expect(h.state.paused, isTrue);
      expect(h.state.headphonesLost, isTrue);
      expect(h.player.events.last, 'pause');
      expect(h.remote.updates.last.paused, isTrue);
    });

    test('continuing picks the narration up again', () async {
      final h = await playing();
      h.interruptions.loseHeadphones();
      h.tour.resume();

      expect(h.state.paused, isFalse);
      expect(h.state.headphonesLost, isFalse);
      expect(h.player.events.last, 'resume');
    });

    test('between narrations nothing new starts until continued', () async {
      final h = await makeHarness();
      h.location.first = nearFix();
      await h.tour.start();
      h.onSpeaker = true;
      h.interruptions.loseHeadphones();
      h.api.queue([info('A')]);
      await h.tick();
      expect(h.player.played, isEmpty);

      h.tour.resume();
      await h.settle();
      expect(h.player.played, ['A']);
    });

    test('is also shown when the user had already paused', () async {
      final h = await playing();
      h.tour.pause();
      h.interruptions.loseHeadphones();

      expect(h.state.headphonesLost, isTrue);
    });

    test('asking something afterwards may use the speaker', () async {
      final h = await playing();
      h.interruptions.loseHeadphones();
      h.tour.beginQuestion(); // 使用者拿著手機自己開口問

      expect(h.state.headphonesLost, isFalse);
      expect(h.state.paused, isTrue); // 主動介紹仍然暫停
    });

    test('means nothing without a tour', () async {
      final h = await makeHarness();
      h.interruptions.loseHeadphones();

      expect(h.state.paused, isFalse);
      expect(h.state.headphonesLost, isFalse);
    });
  });

  group('headphones back again', () {
    Future<Harness> lost({bool startedOnSpeaker = false}) async {
      final h = await makeHarness();
      h.onSpeaker = startedOnSpeaker;
      h.location.first = nearFix();
      await h.tour.start();
      await h.settle();
      h.onSpeaker = true;
      h.interruptions.loseHeadphones();
      await h.settle();
      return h;
    }

    test('goes on by itself with what is ready here', () async {
      final h = await lost();
      h.api.queue([info('A')]);
      await h.tick(after: const Duration(minutes: 1));
      expect(h.player.played, isEmpty);

      h.onSpeaker = false;
      await h.tick(after: const Duration(seconds: 5));
      expect((h.state.paused, h.state.headphonesLost), (false, false));
      expect(h.player.played, ['A']);
      expect(h.remote.updates.last.paused, isFalse);
      expect(h.log.of('headphones_back'), hasLength(1));
    });

    test('goes on with the narration that was cut off', () async {
      final api = FakeTourApi()..queue([info('A')]);
      final h = await makeHarness(api: api);
      h.location.first = nearFix();
      await h.tour.start();
      await h.tick();
      h.onSpeaker = true;
      h.interruptions.loseHeadphones();
      await h.settle();
      h.onSpeaker = false;
      await h.tick();
      expect(h.player.events.last, 'resume');
    });

    test('a pause by the user stays a pause', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.tour.pause();
      h.interruptions.loseHeadphones();
      await h.tick();
      expect(h.state.paused, isTrue);
    });

    test('paused by hand while on the speaker: putting them on changes '
        'nothing', () async {
      final h = await lost();
      h.tour.resume(); // 用喇叭聽
      h.tour.pause();
      h.onSpeaker = false;
      await h.tick();
      expect(h.state.paused, isTrue);
    });

    test('also after asking something meanwhile', () async {
      final h = await lost();
      h.tour.beginQuestion();
      h.tour.endQuestion();
      expect(h.state.paused, isTrue);
      h.onSpeaker = false;
      await h.tick();
      expect(h.state.paused, isFalse);
    });

    test('during a call it waits for the call to end', () async {
      final h = await lost();
      h.interruptions.begin();
      h.api.queue([info('A')]);
      h.onSpeaker = false;
      await h.tick();
      expect(h.state.audioInterrupted, isTrue);
      expect(h.player.played, isEmpty);

      h.interruptions.end();
      await h.settle();
      expect(h.player.played, ['A']);
    });

    test('ended meanwhile: nothing comes back', () async {
      final h = await lost();
      h.onSpeaker = false;
      unawaited(h.tour.tick());
      await h.tour.end();
      await h.settle();
      expect(h.state.active, isFalse);
      expect(h.log.of('headphones_back'), isEmpty);
    });

    test('they count as headphones from now on', () async {
      final h = await lost(startedOnSpeaker: true);
      h.onSpeaker = false;
      await h.tick();
      final again = await relaunch(h);
      again.onSpeaker = true;
      await again.tour.resumeTrip();
      expect(again.state.headphonesLost, isTrue);
    });

    test('started on the speaker, lost them, app closed: waits', () async {
      final again = await relaunch(await lost(startedOnSpeaker: true));
      again.onSpeaker = true;
      await again.tour.resumeTrip();
      expect(again.state.headphonesLost, isTrue);
    });

    test('after the app was closed: goes on if they are back', () async {
      final again = await relaunch(await lost());
      await again.tour.resumeTrip();
      expect(again.state.paused, isFalse);
    });

    test('after the app was closed: still waits if they are not', () async {
      final again = await relaunch(await lost());
      again.onSpeaker = true;
      await again.tour.resumeTrip();
      expect((again.state.paused, again.state.headphonesLost), (true, true));

      again.onSpeaker = false; // 先開 App、後戴耳機
      await again.tick();
      expect(again.state.paused, isFalse);
    });

    test('opened before putting them on: starts once they are on', () async {
      final killed = await makeHarness();
      await killed.tour.start();
      await killed.settle();
      final h = await relaunch(killed);
      h.onSpeaker = true;
      await h.tour.resumeTrip();
      expect(h.state.paused, isTrue);

      h.onSpeaker = false;
      await h.tick();
      expect(h.state.paused, isFalse);
    });

    test('paused by the user before the app was closed: stays so', () async {
      final killed = await makeHarness();
      await killed.tour.start();
      killed.tour.pause();
      final h = await relaunch(killed);
      h.onSpeaker = true;
      await h.tour.resumeTrip();
      h.onSpeaker = false;
      await h.tick();
      expect(h.state.paused, isTrue);
    });
  });

  test('running out of calls in the pocket reminds once each time', () async {
    final h = await makeHarness();
    await h.tour.start();
    await h.settle();

    for (final reason in ['llm_total', 'llm_total', 'llm_budget']) {
      h.api.queue([], stoppedReason: reason);
      await h.tick();
    }
    expect(h.reminder.outOfCallsReminders, 1);
    expect(h.reminder.outOfCallsShown, isTrue);

    h.api.queue([]); // 調高了
    await h.tick();
    expect(h.reminder.outOfCallsShown, isFalse);

    h.api.queue([], stoppedReason: 'llm_budget');
    await h.tick();
    expect(h.reminder.outOfCallsReminders, 2);
  });

  test('a used-up Claude quota is not about the user\'s limits', () async {
    final h = await makeHarness();
    await h.tour.start();
    h.api.queue([], stoppedReason: 'quota');
    await h.tick();

    expect(h.reminder.outOfCallsReminders, 0);
  });

  group('silent for a long time', () {
    const wait = Duration(minutes: 6);

    Future<Harness> paused({Duration interval = Duration.zero}) async {
      final h = await makeHarness(reportInterval: interval);
      h.location.first = farFix(2000);
      await h.tour.start();
      await h.settle();
      h.tour.pause();
      await h.tick();
      return h;
    }

    test('still walking: reminds once', () async {
      final h = await paused();
      await h.moveTo(farFix(1500));
      await h.tick(after: const Duration(minutes: 4));
      expect(h.reminder.pausedReminders, 0); // 剛停下不久

      await h.tick(after: const Duration(minutes: 2));
      expect(h.reminder.pausedReminders, 1);
      await h.moveTo(farFix(900));
      await h.tick(after: wait);
      expect(h.reminder.pausedReminders, 1);
      expect(h.log.of('paused_reminder'), hasLength(1));

      h.tour.resume();
      expect(h.reminder.pausedShown, isFalse);
      h.tour.pause(); // 又停了：重新算
      await h.tick();
      await h.moveTo(farFix(500));
      await h.tick(after: wait);
      expect(h.reminder.pausedReminders, 2);
    });

    test('sitting somewhere: does not remind', () async {
      final h = await paused();
      await h.moveTo(farFix(1900));
      await h.tick(after: const Duration(hours: 1));
      expect(h.reminder.pausedReminders, 0);
    });

    test('a call that never ended counts too', () async {
      final h = await makeHarness();
      h.location.first = farFix(2000);
      await h.tour.start();
      h.interruptions.begin();
      await h.tick();
      await h.moveTo(farFix(1500));
      await h.tick(after: wait);
      expect(h.reminder.pausedReminders, 1);
    });

    test('not paused: walks on without a reminder', () async {
      final h = await makeHarness();
      h.location.first = farFix(2000);
      await h.tour.start();
      await h.tick();
      await h.moveTo(farFix(1000));
      await h.tick(after: wait);
      expect(h.reminder.pausedReminders, 0);
      expect(h.api.listening, everyElement(isTrue));
    });

    test('the host is told, and told again when it goes on', () async {
      final h = await paused(interval: const Duration(hours: 1));
      expect(h.api.listening.last, isTrue);
      await h.tick(after: wait); // 站著不動也要說
      expect(h.api.listening.last, isFalse);
      final told = h.api.listening.length;
      await h.tick(after: wait);
      expect(h.api.listening, hasLength(told));

      h.tour.resume();
      await h.settle();
      expect(h.api.listening.last, isTrue);
    });

    test('a report that got lost is sent again', () async {
      final h = await paused(interval: const Duration(hours: 1));
      await h.tick(after: wait);
      h.api.reportError = TourApiException('down');
      h.tour.resume();
      await h.settle();
      h.api.reportError = null;
      final sent = h.api.listening.length;
      await h.tick();
      expect(h.api.listening.skip(sent), [true]); // 站著不動也要送到
      await h.tick();
      expect(h.api.listening, hasLength(sent + 1));
    });

    test('not knowing whether it arrived: says it again', () async {
      final h = await paused(interval: const Duration(hours: 1));
      h.api.reportError = TourApiException('timeout'); // 主機可能收到了
      await h.tick(after: wait);
      h.api.reportError = null;
      h.tour.resume();
      await h.tick();
      expect(h.api.listening.last, isTrue);
    });

    test('opened again while paused: the host does not prepare yet', () async {
      final killed = await paused();
      final h = await relaunch(killed);
      await h.tour.resumeTrip();
      await h.moveTo(farFix(1500));
      await h.tick();
      expect(h.api.calls, contains('start'));
      expect(h.api.listening, everyElement(isFalse));

      h.tour.resume();
      await h.settle();
      expect(h.api.listening.last, isTrue);
    });

    test('a short pause changes nothing for the host', () async {
      final h = await paused();
      await h.moveTo(farFix(1500));
      h.tour.resume();
      await h.settle();
      expect(h.api.listening, everyElement(isTrue));
    });

    test('a host that restarted meanwhile hears it too', () async {
      final h = await paused();
      await h.tick(after: wait);
      h.api.queueInactive();
      await h.tick();
      expect(h.api.calls.last, 'start');
      expect(h.api.listening.last, isFalse);
    });

    test(
      'ending takes the reminder away and the next tour starts fresh',
      () async {
        final h = await paused();
        await h.moveTo(farFix(1500));
        await h.tick(after: wait);
        expect(h.reminder.pausedShown, isTrue);
        await h.tour.end();
        expect(h.reminder.pausedShown, isFalse);
        await h.tour.start();
        await h.settle();
        expect(h.api.listening.last, isTrue);
      },
    );
  });

  group('interrupted by a call', () {
    test('is visible and starts nothing until it ends', () async {
      final h = await makeHarness();
      h.location.first = nearFix();
      await h.tour.start();
      h.interruptions.begin();
      expect(h.state.audioInterrupted, isTrue);
      expect(h.state.paused, isFalse);
      expect(h.remote.updates.last.paused, isTrue); // 耳機按播放＝繼續
      h.api.queue([info('A')]);
      await h.tick();
      expect(h.player.played, isEmpty);

      h.interruptions.end();
      await h.settle();
      expect(h.state.audioInterrupted, isFalse);
      expect(h.player.played, ['A']);
    });

    test('the user can go on when the end is never announced', () async {
      final h = await makeHarness();
      h.location.first = nearFix();
      await h.tour.start();
      h.interruptions.begin();
      h.api.queue([info('A')]);
      await h.tick();

      h.tour.resume();
      await h.settle();
      expect(h.interruptions.interrupted, isFalse);
      expect(h.state.audioInterrupted, isFalse);
      expect(h.player.played, ['A']);
    });

    test('asking something means the user wants to hear us', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.interruptions.begin();
      h.tour.beginQuestion();

      expect(h.interruptions.interrupted, isFalse);
      expect(h.state.audioInterrupted, isFalse);
    });

    test('a narration already waiting for its audio waits too', () async {
      final api = FakeTourApi()
        ..queue([info('A')])
        ..downloadGate = Completer<void>();
      final h = await makeHarness(api: api);
      h.location.first = nearFix();
      await h.tour.start();
      await h.tick();
      h.interruptions.begin();
      api.downloadGate!.complete();
      await h.settle();
      expect(h.player.played, isEmpty);

      h.interruptions.end();
      await h.settle();
      expect(h.player.played, ['A']);
    });

    test('the unreachable phrase is not said during the call', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.interruptions.begin();
      h.api.pollError = TourApiException('down');
      await h.tick();
      await h.tick(after: const Duration(seconds: 70));

      expect(h.phrases.played, [FixedPhrase.startTour]);
    });
  });

  group('while a phrase is being said', () {
    Future<Harness> saying({Object? error}) async {
      final h = await makeHarness();
      await h.tour.start();
      await h.moveTo(farFix(200)); // 還不到景點
      h.api.queue([info('A')]);
      await h.tick();
      h.api.pollError = TourApiException('down');
      await h.tick(after: const Duration(seconds: 70));
      h.phrases.gate = Completer<void>();
      h.phrases.errorOnce = error;
      await h.tick(after: const Duration(seconds: 70));
      return h;
    }

    test('a fix does not start a narration on top of it', () async {
      final h = await saying();
      expect(h.phrases.played.last, FixedPhrase.hostUnreachable);
      await h.moveTo(nearFix());
      expect(h.player.played, isEmpty);

      h.phrases.gate!.complete();
      await h.settle();
      expect(h.player.played, ['A']);
    });

    test('a phrase that fails does not hold up the tour', () async {
      final h = await saying(error: StateError('no asset'));
      await h.moveTo(nearFix());

      expect(h.player.played, ['A']);
    });

    test('nor does one left over from the previous tour', () async {
      final h = await saying();
      await h.tour.end();
      h.api
        ..pollError = null
        ..queue([info('B')]);
      h.phrases.gate = null;
      h.location.first = nearFix();
      await h.tour.start();
      await h.tick();

      expect(h.player.played, ['B']);
    });
  });

  test('the player is told where the sentences start', () async {
    final api = FakeTourApi()
      ..queue([
        const NarrationInfo(
          seq: 1,
          id: 'A',
          name: '景點A',
          lat: placeLat,
          lon: placeLon,
          audioSeconds: 30,
          unitStarts: [0, 10, 20],
        ),
      ]);
    final h = await makeHarness(api: api);
    h.location.first = nearFix();
    await h.tour.start();
    await h.tick();

    expect(h.player.unitStartsGiven.single, [0, 10, 20]);
  });

  test('a narration the player gave up on makes room for the next', () async {
    final api = FakeTourApi()..queue([info('A'), info('B', seq: 2)]);
    final h = await makeHarness(
      api: api,
      policy: const PlaybackPolicy(minGap: Duration.zero),
    );
    h.location.first = nearFix();
    await h.tour.start();
    await h.tick();
    h.player.abandon();
    await h.settle();
    await h.tick();

    expect(h.player.played, ['A', 'B']);
    expect(api.played, isEmpty); // 沒播完，不算講過
  });

  group('diagnostics log', () {
    test('records every fix with its accuracy', () async {
      final h = await makeHarness();
      await h.tour.start();
      await h.moveTo(const RawFix(placeLat, placeLon, accuracy: 12.5));

      expect(h.log.of('location').last, {
        'lat': placeLat,
        'lon': placeLon,
        'accuracy_m': 12.5,
      });
    });

    test('records polls, downloads and when a narration played', () async {
      final api = FakeTourApi()..queue([info('A')]);
      final h = await makeHarness(api: api);
      h.location.first = nearFix();
      await h.tour.start();
      await h.tick();

      expect(h.log.of('poll').single, containsPair('ok', true));
      expect(h.log.of('poll').single, containsPair('new', 1));
      expect(h.log.of('download').single, containsPair('id', 'A'));
      expect(h.log.of('download').single, containsPair('ok', true));
      expect(h.log.of('play_start').single, containsPair('id', 'A'));
      expect(h.log.of('play_end'), isEmpty);

      h.player.finish();
      await h.settle();
      expect(h.log.of('play_end').single, containsPair('completed', true));
    });

    test(
      'records why the host could not be reached and the recovery',
      () async {
        final api = FakeTourApi()..pollError = TourApiException('no route');
        final h = await makeHarness(api: api);
        await h.tour.start();
        await h.tick();
        api.pollError = null;
        await h.tick(after: const Duration(minutes: 1));

        expect(h.log.of('poll').first, containsPair('ok', false));
        expect(h.log.of('poll').first['error'], contains('no route'));
        expect(h.log.of('host_link').map((e) => e['reachable']), [false, true]);
      },
    );

    test('records a download that failed', () async {
      final api = FakeTourApi()
        ..queue([info('A')])
        ..downloadError = TourApiException('gone', statusCode: 404);
      final h = await makeHarness(api: api);
      await h.tour.start();
      await h.tick();
      await h.tick();

      expect(h.log.of('download').single, containsPair('status', 404));
      expect(h.log.of('narration_dropped').single, {
        'id': 'A',
        'reason': 'gone',
      });
    });

    test('says why a narration was dropped: too far, too old', () async {
      final api = FakeTourApi()..queue([info('far', lat: placeLat + 0.1)]);
      final h = await makeHarness(api: api);
      await h.tour.start();
      await h.tick();
      for (var i = 0; i < 3; i++) {
        await h.moveTo(farFix());
      }
      expect(h.log.of('narration_dropped').single, {
        'id': 'far',
        'reason': 'too_far',
      });

      api.queue([info('old', seq: 2, freshFor: const Duration(minutes: 30))]);
      await h.tick();
      await h.tick(after: const Duration(minutes: 31));
      expect(h.log.of('narration_dropped').last, {
        'id': 'old',
        'reason': 'too_old',
      });
    });

    test('says when a narration was dropped for another voice', () async {
      final api = FakeTourApi()
        ..queue([
          const NarrationInfo(
            seq: 1,
            id: 'A',
            name: '景點A',
            lat: placeLat,
            lon: placeLon,
            audioSeconds: 30,
            voice: 'F2@1.2',
          ),
        ], voice: 'F2@1.2');
      final h = await makeHarness(api: api);
      await h.tour.start();
      await h.tick();
      h.tour.useVoice('M1@1.2');

      expect(h.log.of('narration_dropped').single, {
        'id': 'A',
        'reason': 'voice_changed',
      });
    });

    test('records pausing, resuming and the tour itself', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.tour.pause();
      h.tour.resume();
      await h.tour.end();

      expect(
        h.log.entries
            .map((e) => e.$1)
            .where((e) => e.startsWith('tour_') || e == 'location'),
        ['location', 'tour_start', 'tour_pause', 'tour_resume', 'tour_end'],
      );
    });
  });

  group('location access', () {
    test('the tour remembers how much access it got', () async {
      final h = await makeHarness();
      h.location.access = LocationAccess.whileInUse;

      await h.tour.start();

      expect(h.state.locationAccess, LocationAccess.whileInUse);
    });

    test('coming back to the app picks up a change made in Settings', () async {
      final h = await makeHarness();
      h.location.access = LocationAccess.whileInUse;
      await h.tour.start();
      expect(h.state.locationAccess, LocationAccess.whileInUse);

      h.location.access = LocationAccess.always; // 使用者到「設定」改成永遠
      await h.tour.refreshLocationAccess();

      expect(h.state.locationAccess, LocationAccess.always);
    });

    test('refreshing without a tour changes nothing', () async {
      final h = await makeHarness();

      await h.tour.refreshLocationAccess();

      expect(h.state.active, isFalse);
    });

    test('always is the default and needs no warning', () async {
      final h = await makeHarness();

      await h.tour.start();

      expect(h.state.locationAccess.keepsWorkingWhenLocked, isTrue);
    });
  });

  group('starting', () {
    test(
      'reports the start position and traveler state, then says hello',
      () async {
        final h = await makeHarness();
        await h.container
            .read(travelerProvider.notifier)
            .save(const TravelerState(companions: Companions.family));

        await h.tour.start();

        expect(h.state.active, isTrue);
        expect(h.api.started.single.$1.lat, closeTo(farFix().lat, 1e-9));
        expect(h.api.started.single.$2.companions, Companions.family);
        expect(h.phrases.played, [FixedPhrase.startTour]);
      },
    );

    test('a host that refuses leaves the tour unstarted and quiet', () async {
      final h = await makeHarness();
      h.api.startError = TourApiException('down');

      await h.tour.start();

      expect(h.state.active, isFalse);
      expect(h.state.error, isNotNull);
      expect(h.phrases.played, isEmpty);
    });

    test('refused location permission leaves the tour unstarted', () async {
      final h = await makeHarness();
      h.location.granted = false;

      await h.tour.start();

      expect(h.state.active, isFalse);
      expect(h.api.calls, isEmpty);
    });

    test('an unconfigured host does not start', () async {
      final h = await makeHarness(configured: false);

      await h.tour.start();

      expect(h.state.active, isFalse);
      expect(h.api.calls, isEmpty);
    });
  });

  group('reporting position', () {
    test(
      'every fix is reported with the heading worked out from movement',
      () async {
        final h = await makeHarness();
        await h.tour.start();

        await h.moveTo(farFix(325)); // 只走了 5 公尺：方向還算不出來
        await h.moveTo(farFix(300)); // 離起點 30 公尺，往北

        expect(h.api.reported.first.$1.heading, isNull);
        expect(h.api.reported.last.$1.heading, closeTo(0, 1));
      },
    );

    test('reports are spaced out by the report interval', () async {
      final h = await makeHarness(reportInterval: const Duration(seconds: 10));
      await h.tour.start(); // 出發本身就是第一次回報

      await h.moveTo(farFix(320));
      await h.moveTo(farFix(310)); // 還不到 10 秒：不回報
      expect(h.api.reported, isEmpty);

      h.now = h.now.add(const Duration(seconds: 11));
      await h.moveTo(farFix(300));
      await h.moveTo(farFix(290)); // 剛回報過

      expect(h.api.reported, hasLength(1));
      expect(h.api.reported.single.$1.lat, closeTo(farFix(300).lat, 1e-9));
    });

    test(
      'a traveler change during the tour goes out with the next report',
      () async {
        final h = await makeHarness();
        await h.tour.start();

        await h.container
            .read(travelerProvider.notifier)
            .save(const TravelerState(withChildren: true));
        await h.moveTo(farFix(300));

        expect(h.api.reported.last.$2.withChildren, isTrue);
      },
    );

    test('a failed report does not stop the tour', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.api.reportError = TourApiException('down');

      await h.moveTo(farFix(300));

      expect(h.state.active, isTrue);
    });
  });

  group('playing narrations', () {
    test('plays a narration once the user is near the place', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.api.queue([info('A')]);

      await h.moveTo(nearFix());
      await h.tick();

      expect(h.api.downloads, ['A']);
      expect(h.player.played, ['A']);
      expect(h.state.nowPlaying, '景點A');
    });

    test(
      'knows which side the place is on, and follows as the user moves',
      () async {
        final h = await makeHarness();
        await h.tour.start();
        h.api.queue([info('A')]);
        await h.moveTo(nearFix());
        await h.tick();
        expect(h.state.nowPlaying, '景點A');

        // 往東走過景點南邊：先在左前方，走過頭就在左後方
        await h.moveTo(const RawFix(placeLat - 0.0005, placeLon - 0.0006));
        await h.moveTo(const RawFix(placeLat - 0.0005, placeLon - 0.0004));
        expect(h.state.placeAngle, inInclusiveRange(-60, -30));

        await h.moveTo(const RawFix(placeLat - 0.0005, placeLon + 0.0004));
        expect(h.state.placeAngle, inInclusiveRange(-150, -120));

        h.player.finish();
        await h.settle();
        expect(h.state.placeAngle, isNull);
      },
    );

    test('says no side while the location is rough', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.api.queue([info('A')]);
      await h.moveTo(nearFix());
      await h.tick();
      await h.moveTo(const RawFix(placeLat - 0.0005, placeLon - 0.0006));
      await h.moveTo(const RawFix(placeLat - 0.0005, placeLon - 0.0004));
      expect(h.state.placeAngle, isNotNull);

      for (var i = 0; i < 3; i++) {
        await h.moveTo(const RawFix(placeLat, placeLon, accuracy: 3000));
      }
      expect(h.state.locationPoor, isTrue);
      expect(h.state.nowPlaying, '景點A');
      expect(h.state.placeAngle, isNull); // 人可能已經走過頭了
    });

    test('says no side when a new story starts at a rough location', () async {
      final h = await makeHarness();
      await h.tour.start();
      await h.moveTo(const RawFix(placeLat - 0.0005, placeLon - 0.0006));
      await h.moveTo(const RawFix(placeLat - 0.0005, placeLon - 0.0004));
      for (var i = 0; i < 3; i++) {
        await h.moveTo(const RawFix(placeLat, placeLon, accuracy: 3000));
      }
      expect(h.state.locationPoor, isTrue);

      h.api.queue([info('A')]);
      await h.tick();

      expect(h.state.nowPlaying, '景點A');
      expect(h.state.placeAngle, isNull);
    });

    test('says no side before the heading is known', () async {
      final h = await makeHarness();
      h.location.first = nearFix();
      await h.tour.start();
      h.api.queue([info('A')]);
      await h.tick();

      expect(h.state.nowPlaying, '景點A');
      expect(h.state.placeAngle, isNull);
    });

    test('waits while the place is far, plays when the user arrives', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.api.queue([info('A')]);
      await h.tick();
      expect(h.player.played, isEmpty);

      await h.moveTo(nearFix());
      await h.tick();

      expect(h.player.played, ['A']);
    });

    test('polls with a cursor so a narration is never fetched twice', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.api.queue([info('A', seq: 4)]);

      await h.tick();
      await h.tick();

      expect(h.api.polls, [0, 4]);
    });

    test(
      'the next narration waits for the gap after the last one finished',
      () async {
        final h = await makeHarness();
        await h.tour.start();
        await h.moveTo(nearFix());
        h.api.queue([info('A')]);
        await h.tick();
        h.player.finish();
        await h.settle();
        expect(h.state.nowPlaying, isNull);

        h.api.queue([info('B', seq: 2)]);
        await h.tick(after: const Duration(seconds: 89));
        expect(h.player.played, ['A']);

        await h.tick(after: const Duration(seconds: 1));
        expect(h.player.played, ['A', 'B']);
      },
    );

    test('never starts one narration on top of another', () async {
      final h = await makeHarness(
        policy: const PlaybackPolicy(minGap: Duration.zero),
      );
      await h.tour.start();
      await h.moveTo(nearFix());
      h.api.queue([info('A'), info('B', seq: 2)]);

      await h.tick();
      await h.tick(after: const Duration(minutes: 10));

      expect(h.player.played, ['A']);
    });

    test('a narration is not played twice', () async {
      final h = await makeHarness(
        policy: const PlaybackPolicy(minGap: Duration.zero),
      );
      await h.tour.start();
      await h.moveTo(nearFix());
      h.api.queue([info('A')]);
      await h.tick();
      h.player.finish();
      await h.settle();

      h.api.queue([info('A')]);
      await h.tick(after: const Duration(minutes: 5));

      expect(h.player.played, ['A']);
    });

    test('a narration whose audio cannot be fetched stays quiet', () async {
      final h = await makeHarness(api: FakeTourApiFailingDownload());
      await h.tour.start();
      await h.moveTo(nearFix());
      h.api.queue([info('A')]);

      await h.tick();

      expect(h.player.played, isEmpty);
      expect(h.state.nowPlaying, isNull);
      expect(h.state.active, isTrue);
    });
  });

  group('pausing proactive narration', () {
    test(
      'the headphone pause key pauses the narration that is playing',
      () async {
        final h = await makeHarness();
        await h.tour.start();
        await h.moveTo(nearFix());
        h.api.queue([info('A')]);
        await h.tick();

        h.remote.controller.add(RemoteCommand.pause);
        await h.settle();

        expect(h.state.paused, isTrue);
        expect(h.player.events, contains('pause'));
        expect(h.remote.updates.last.paused, isTrue);
      },
    );

    test(
      'nothing new is played while paused, and it plays after resuming',
      () async {
        final h = await makeHarness();
        await h.tour.start();
        await h.moveTo(nearFix());
        h.remote.controller.add(RemoteCommand.pause);
        await h.settle();
        h.api.queue([info('A')]);

        await h.tick();
        expect(h.player.played, isEmpty);

        h.remote.controller.add(RemoteCommand.play);
        await h.settle();
        await h.tick();
        expect(h.player.played, ['A']);
      },
    );

    test(
      'resuming continues the paused narration instead of restarting it',
      () async {
        final h = await makeHarness();
        await h.tour.start();
        await h.moveTo(nearFix());
        h.api.queue([info('A')]);
        await h.tick();
        h.remote.controller.add(RemoteCommand.pause);
        await h.settle();

        h.remote.controller.add(RemoteCommand.play);
        await h.settle();

        expect(h.player.events, ['play:景點A', 'pause', 'resume']);
        expect(h.player.played, ['A']);
        expect(h.state.paused, isFalse);
      },
    );

    test(
      'the gap is counted from when the narration finished, not from the pause',
      () async {
        final h = await makeHarness();
        await h.tour.start();
        await h.moveTo(nearFix());
        h.api.queue([info('A')]);
        await h.tick();
        h.remote.controller.add(RemoteCommand.pause);
        await h.settle();
        await h.tick(after: const Duration(minutes: 20));
        h.remote.controller.add(RemoteCommand.play);
        await h.settle();
        h.player.finish();
        await h.settle();

        h.api.queue([info('B', seq: 2)]);
        await h.tick(after: const Duration(minutes: 1));

        expect(h.player.played, ['A']);
      },
    );

    test(
      'pausing while the audio is still downloading holds the narration back',
      () async {
        final h = await makeHarness();
        await h.tour.start();
        await h.moveTo(nearFix());
        h.api.downloadGate = Completer<void>();
        h.api.queue([info('A')]);
        await h.tick();

        h.tour.pause();
        h.api.downloadGate!.complete();
        await h.settle();
        expect(h.player.played, isEmpty);
        expect(h.state.nowPlaying, isNull);

        h.tour.resume();
        await h.settle();
        expect(h.player.played, ['A']);
      },
    );

    test('remote keys are ignored when no tour is running', () async {
      final h = await makeHarness();

      h.remote.controller.add(RemoteCommand.pause);
      await h.settle();

      expect(h.state.paused, isFalse);
    });
  });

  group('ending', () {
    test(
      'tells the host, stops the audio and stops listening to the position',
      () async {
        final h = await makeHarness();
        await h.tour.start();
        await h.moveTo(nearFix());
        h.api.queue([info('A')]);
        await h.tick();

        await h.tour.end();
        final reports = h.api.reported.length;
        await h.moveTo(farFix(100));

        expect(h.api.calls.last, 'end');
        expect(h.player.events, contains('stop'));
        expect(h.state.active, isFalse);
        expect(h.state.nowPlaying, isNull);
        expect(h.api.reported, hasLength(reports));
      },
    );

    test(
      'a narration that finishes after the tour ended changes nothing',
      () async {
        final h = await makeHarness();
        await h.tour.start();
        await h.moveTo(nearFix());
        h.api.queue([info('A')]);
        await h.tick();

        await h.tour.end();
        h.player.finish();
        await h.settle();

        expect(h.state.nowPlaying, isNull);
        expect(h.state.active, isFalse);
      },
    );

    test('a new tour starts clean', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.api.queue([info('A', seq: 7)]);
      await h.tick();
      await h.tour.end();

      await h.tour.start();
      await h.tick();

      expect(h.api.polls.last, 0);
    });
  });

  group('telling the host what was heard', () {
    test('a narration that played to the end is reported as told', () async {
      final h = await makeHarness();
      await h.tour.start();
      await h.moveTo(nearFix());
      h.api.queue([info('A')]);
      await h.tick();
      expect(h.api.played, isEmpty); // 還在播，還不算講過

      h.player.finish();
      await h.settle();

      expect(h.api.played, ['A']);
    });

    test(
      'a narration dropped as stale was never heard, so not reported',
      () async {
        final h = await makeHarness();
        await h.tour.start();
        h.api.queue([info('A', freshFor: const Duration(minutes: 30))]);
        await h.tick(); // 人在很遠的地方，不會播

        await h.tick(after: const Duration(hours: 1)); // 放太久被丟掉

        expect(h.api.played, isEmpty);
      },
    );

    test(
      'ending in the middle of a narration does not count it as told',
      () async {
        final h = await makeHarness();
        await h.tour.start();
        await h.moveTo(nearFix());
        h.api.queue([info('A')]);
        await h.tick();

        await h.tour.end();
        await h.settle();

        expect(h.api.played, isEmpty);
      },
    );

    test('reports the host keeps refusing do not pile up forever', () async {
      final h = await makeHarness();
      await h.tour.start();
      await h.moveTo(nearFix());
      h.api.playedError = TourApiException('500');

      for (var i = 0; i < 30; i++) {
        h.api.queue([info('N$i', seq: i + 1)]);
        await h.tick(after: const Duration(minutes: 5));
        h.player.finish();
        await h.settle();
      }
      expect(h.player.played, hasLength(30));

      h.api.playedError = null;
      await h.tick(after: const Duration(minutes: 5));
      await h.settle();

      expect(h.api.played.length, lessThanOrEqualTo(20)); // 只留最近的
      expect(h.api.played.last, 'N29');
    });

    test(
      'a report that could not be sent is sent again once the host is back',
      () async {
        final h = await makeHarness();
        await h.tour.start();
        await h.moveTo(nearFix());
        h.api.queue([info('A')]);
        await h.tick();
        h.api.playedError = TourApiException('down');
        h.player.finish();
        await h.settle();
        expect(h.api.played, isEmpty);

        h.api.playedError = null;
        await h.tick(after: const Duration(minutes: 1));
        await h.settle();

        expect(h.api.played, ['A']);

        await h.tick(after: const Duration(minutes: 1));
        expect(h.api.played, ['A']); // 送過就不再送
      },
    );
  });

  group('usage summary', () {
    const summary = TourSummary(
      calls: 4,
      narrations: 3,
      durationSeconds: 2400,
      hitLimit: false,
      utilization: {'five_hour': WindowUse(last: 0.38, change: 0.12)},
    );

    test('the summary from the host is kept after the tour ends', () async {
      final h = await makeHarness();
      h.api.summary = summary;
      await h.tour.start();

      await h.tour.end();

      expect(h.state.active, isFalse);
      expect(h.state.summary, same(summary));
    });

    test('an unreachable host at the end just means no summary', () async {
      final h = await makeHarness();
      h.api.endError = TourApiException('down');
      await h.tour.start();

      await h.tour.end();

      expect(h.state.active, isFalse);
      expect(h.state.summary, isNull);
    });

    test('a new tour clears the previous summary', () async {
      final h = await makeHarness();
      h.api.summary = summary;
      await h.tour.start();
      await h.tour.end();

      await h.tour.start();

      expect(h.state.summary, isNull);
    });
  });

  group('host state', () {
    test(
      'quota exhaustion is shown to the user and nothing is said aloud',
      () async {
        final h = await makeHarness();
        await h.tour.start();
        h.api.queue([], stoppedReason: 'quota');

        await h.tick();

        expect(h.state.stoppedReason, 'quota');
        expect(h.phrases.played, [FixedPhrase.startTour]);
      },
    );

    test('the quota notice goes away by itself when the host recovers, '
        'and narrations keep playing', () async {
      final h = await makeHarness();
      await h.tour.start();
      await h.moveTo(nearFix());
      h.api.queue([], stoppedReason: 'quota');
      await h.tick();
      expect(h.state.stoppedReason, 'quota');

      h.api.queue([info('A')]);
      await h.tick();

      expect(h.state.stoppedReason, isNull);
      expect(h.player.played, ['A']);
      expect(h.phrases.played, [FixedPhrase.startTour]);
    });

    test(
      'a host that lost the tour (restart) is told to start again',
      () async {
        final h = await makeHarness();
        await h.tour.start();
        h.api.queueInactive();

        await h.tick();

        expect(h.api.calls.where((c) => c == 'start'), hasLength(2));
        expect(h.state.active, isTrue);
      },
    );

    test('a failed poll is survived and the next one works', () async {
      final h = await makeHarness();
      await h.tour.start();
      await h.moveTo(nearFix());
      h.api.pollError = TourApiException('down');
      await h.tick();
      expect(h.state.active, isTrue);

      h.api.pollError = null;
      h.api.queue([info('A')]);
      await h.tick(after: const Duration(minutes: 1));

      expect(h.player.played, ['A']);
    });
  });

  group('fetching the audio ahead of time', () {
    test('a failed download is tried again before getting there', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.api.queue([info('A')]);
      h.api.downloadErrorOnce = TourApiException('stalled');
      await h.tick();
      expect(h.api.downloads, ['A']);

      await h.tick(after: const Duration(seconds: 10)); // 人還在遠處
      expect(h.api.downloads, ['A', 'A']);

      // 走到的時候已經抓好了：訊號再差也講得出來
      h.api
        ..downloadError = TourApiException('no signal')
        ..pollError = TourApiException('no signal');
      await h.moveTo(nearFix());
      expect(h.player.played, ['A']);
    });

    test('keeps failing: tries are spaced out, up to a minute', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.api.queue([info('A')]);
      h.api.downloadError = TourApiException('boom', statusCode: 503);
      final start = h.now;
      final at = <int>[];
      await h.tick();
      at.add(0);
      while (h.now.difference(start) < const Duration(minutes: 5)) {
        final before = h.api.downloads.length;
        await h.tick(after: const Duration(seconds: 5));
        if (h.api.downloads.length > before) {
          at.add(h.now.difference(start).inSeconds);
        }
      }

      expect(at, [0, 10, 30, 70, 130, 190, 250]);
    });

    test('a failed download says nothing about the host', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.api.queue([info('A')]);
      h.api.downloadError = TourApiException('stalled');
      await h.tick();
      final polls = h.api.polls.length;
      await h.tick(after: const Duration(seconds: 5));

      expect(h.api.polls, hasLength(polls + 1)); // 輪詢照常，不退避
      expect(h.log.of('host_link'), isEmpty);
      await h.moveTo(farFix(300));
      expect(h.api.reported, isNotEmpty);
    });

    test('waits out an outage, then tries right away', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.api.queue([info('A')]);
      h.api.downloadError = TourApiException('down');
      await h.tick();
      await h.tick(after: const Duration(seconds: 10));
      await h.tick(after: const Duration(seconds: 20)); // 之後要隔 40 秒
      expect(h.api.downloads, hasLength(3));
      h.api.pollError = TourApiException('down');
      await h.tick(after: const Duration(seconds: 5));
      h.api
        ..pollError = null
        ..downloadError = null;
      await h.tick(after: const Duration(seconds: 10)); // 連上了

      expect(h.api.downloads, hasLength(4));
    });

    test('nothing is fetched while the host is out of reach', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.api.queue([info('A')]);
      h.api.downloadError = TourApiException('down');
      await h.tick();
      h.api.pollError = TourApiException('down');
      await h.tick(after: const Duration(seconds: 5)); // 輪詢退避 10 秒
      await h.tick(after: const Duration(seconds: 6)); // 該重抓了，但主機連不上

      expect(h.api.downloads, ['A']);
    });

    test('a narration still downloading does not hold up another', () async {
      final h = await makeHarness();
      await h.tour.start();
      await h.moveTo(nearFix());
      h.api.downloadGate = Completer<void>();
      h.api.queue([info('A')]);
      await h.tick();
      h.api.downloadGate = null; // A 還卡著，B 很快就好
      h.api.queue([info('B', seq: 2, lat: placeLat + 0.0005)]);
      await h.tick();

      expect(h.player.played, ['B']);
    });

    test('arriving first, it plays as soon as the audio is there', () async {
      final h = await makeHarness();
      await h.tour.start();
      await h.moveTo(nearFix());
      final gate = h.api.downloadGate = Completer<void>();
      h.api.queue([info('A')]);
      await h.tick();
      expect(h.player.played, isEmpty);

      gate.complete();
      await h.settle();
      expect(h.player.played, ['A']);
    });

    test('nor does it keep the unreachable phrase from being said', () async {
      final h = await makeHarness();
      await h.tour.start();
      await h.moveTo(nearFix());
      h.api.downloadGate = Completer<void>();
      h.api.queue([info('A')]);
      await h.tick();
      h.api.pollError = TourApiException('down');
      await h.tick(after: const Duration(seconds: 70));
      await h.tick(after: const Duration(seconds: 70));

      expect(h.phrases.played.last, FixedPhrase.hostUnreachable);
    });

    for (final (metres, told) in [(-330.0, true), (-600.0, false)]) {
      test('walked ${-metres} m past it while it downloads: '
          '${told ? 'still told' : 'not any more'}', () async {
        final h = await makeHarness();
        await h.tour.start();
        await h.moveTo(nearFix());
        final gate = h.api.downloadGate = Completer<void>();
        h.api.queue([info('A')]);
        await h.tick();
        await h.moveTo(farFix(metres));
        gate.complete();
        await h.settle();

        expect(h.player.played, told ? ['A'] : isEmpty);
      });
    }

    test('the log says how long it took and when it tries again', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.api.queue([info('A')]);
      h.api.downloadErrorOnce = TourApiException('stalled');
      await h.tick();
      expect(h.log.of('download').last, containsPair('retry_in_s', 10));
      expect(h.log.of('download').last, contains('ms'));
      await h.tick(after: const Duration(seconds: 10));

      expect(h.log.of('download').last, containsPair('ok', true));
      expect(h.log.of('download').last, contains('ms'));
    });
  });

  group('a position that cannot be trusted', () {
    test('is neither used nor reported, but it is in the log', () async {
      final h = await makeHarness();
      await h.tour.start();
      await h.moveTo(farFix(300));
      final reported = h.api.reported.length;
      final before = h.tour.position;

      await h.moveTo(RawFix(nearFix().lat, placeLon, accuracy: 600));

      expect(h.api.reported, hasLength(reported));
      expect(h.tour.position?.lat, before?.lat);
      expect(h.log.of('location').last, containsPair('rejected', 'inaccurate'));
    });

    test('neither is one that jumped faster than anything moves', () async {
      final h = await makeHarness();
      h.location.first = RawFix(farFix().lat, placeLon, time: h.now);
      await h.tour.start();
      await h.moveTo(
        RawFix(
          farFix(900).lat,
          placeLon,
          time: h.now.add(const Duration(seconds: 5)),
        ),
      );

      expect(h.api.reported, isEmpty);
      expect(h.log.of('location').last, containsPair('rejected', 'jump'));
    });

    test('leaving for good: nothing is said about the old place', () async {
      final h = await makeHarness();
      await h.tour.start();
      await h.moveTo(nearFix());
      h.tour.pause();
      h.api.queue([info('A')]);
      await h.tick();
      // 搭上捷運：只剩很粗的定位，但看得出已經不在原地
      await h.moveTo(RawFix(farFix(2000).lat, placeLon, accuracy: 400));
      h.tour.resume();
      await h.tick();
      expect(h.player.played, isEmpty);

      await h.moveTo(nearFix()); // 又回來了
      expect(h.player.played, ['A']);
    });

    test('keeps being rough: the screen says so until it is better', () async {
      final h = await makeHarness();
      await h.tour.start();
      expect(h.state.locationPoor, isFalse);
      for (var i = 0; i < 3; i++) {
        await h.moveTo(RawFix(farFix().lat, placeLon, accuracy: 3000));
      }
      expect(h.state.locationPoor, isTrue);

      await h.moveTo(farFix(300));
      expect(h.state.locationPoor, isFalse);
    });

    group('at the start', () {
      Future<Harness> startedRough() async {
        final h = await makeHarness();
        h.location.first = RawFix(farFix(1200).lat, placeLon, accuracy: 1400);
        await h.tour.start();
        return h;
      }

      test('sets off, and tells the host once it knows where we are', () async {
        final h = await startedRough();
        expect(h.state.active, isTrue);
        expect(h.state.locationPoor, isTrue);
        expect(h.phrases.played, [FixedPhrase.startTour]);
        await h.tick();
        expect(h.api.calls, isEmpty); // 不拿錯的位置去準備

        await h.moveTo(farFix());
        await h.tick();
        expect(h.api.started.single.$1.lat, closeTo(farFix().lat, 1e-9));
        expect(h.state.locationPoor, isFalse);
      });

      test('does so even when the host still has an old tour open', () async {
        final h = await startedRough();
        await h.moveTo(farFix());
        expect(h.api.reported, isEmpty); // 不回報給上一趟
        h.api.queue([info('old')]); // 主機說還在旅程中：那是上一趟的
        await h.tick();

        expect(h.api.started, hasLength(1));
        expect(h.api.downloads, isEmpty);
        await h.tick();
        expect(h.api.started, hasLength(1));
      });
    });
  });

  group('walking away from a place', () {
    Future<Harness> prepared() async {
      final h = await makeHarness();
      await h.tour.start();
      h.api.queue([info('A')]);
      await h.tick();
      expect(h.api.downloads, ['A']);
      return h;
    }

    test('one or two far fixes do not throw the narration away', () async {
      final h = await prepared();
      await h.moveTo(farFix(900));
      await h.moveTo(farFix(900));
      await h.tick();
      await h.moveTo(farFix(300)); // 原來是漂移
      await h.moveTo(farFix(900));
      await h.moveTo(farFix(900));
      await h.tick();
      await h.moveTo(nearFix());

      expect(h.log.of('narration_dropped'), isEmpty);
      expect(h.api.downloads, ['A']);
      expect(h.player.played, ['A']);
    });

    test('really gone, then back an hour later: it still plays', () async {
      final h = await prepared();
      for (var i = 0; i < 3; i++) {
        await h.moveTo(farFix(900));
      }
      expect(h.log.of('narration_dropped').single, {
        'id': 'A',
        'reason': 'too_far',
      });
      await h.tick(after: const Duration(hours: 1));
      expect(h.api.downloads, ['A']); // 收起來的不占流量

      await h.moveTo(farFix(340)); // 走回來的路上就先抓
      expect(h.log.of('narration_back').single, {'id': 'A'});
      await h.tick();
      expect(h.api.downloads, ['A', 'A']);
      await h.moveTo(nearFix());
      expect(h.player.played, ['A']);
    });

    test(
      'hanging around at the edge does not fetch it over and over',
      () async {
        final h = await prepared();
        for (var i = 0; i < 20; i++) {
          await h.moveTo(farFix(i.isEven ? 510 : 490));
          await h.moveTo(farFix(510));
          await h.moveTo(farFix(510));
          await h.tick();
        }

        expect(h.api.downloads, ['A']);
      },
    );

    test('back, but the host no longer has it: a new one can come', () async {
      final h = await prepared();
      for (var i = 0; i < 3; i++) {
        await h.moveTo(farFix(900));
      }
      h.api.downloadErrorOnce = TourApiException('gone', statusCode: 404);
      await h.moveTo(nearFix());
      await h.tick();
      expect(h.player.played, isEmpty);

      h.api.queue([info('A', seq: 2)]);
      await h.tick();
      expect(h.player.played, ['A']);
    });

    test('a new voice: the redo comes in, the old one stays away', () async {
      const old = NarrationInfo(
        seq: 1,
        id: 'A',
        name: '景點A',
        lat: placeLat,
        lon: placeLon,
        audioSeconds: 30,
        voice: 'F2@1.2',
      );
      const redo = NarrationInfo(
        seq: 2,
        id: 'A',
        name: '景點A（新）',
        lat: placeLat,
        lon: placeLon,
        audioSeconds: 30,
        voice: 'M1@1.2',
      );
      final h = await makeHarness();
      await h.tour.start();
      h.api.queue([old], voice: 'F2@1.2');
      await h.tick();
      for (var i = 0; i < 3; i++) {
        await h.moveTo(farFix(900));
      }
      h.tour.useVoice('M1@1.2');
      await h.moveTo(nearFix());
      await h.tick();
      expect(h.player.played, isEmpty);

      h.api.queue([redo], voice: 'M1@1.2');
      await h.tick();
      expect(h.player.events, ['play:景點A（新）']);
    });

    test('a new tour does not bring back what the last one put away', () async {
      final h = await prepared();
      for (var i = 0; i < 3; i++) {
        await h.moveTo(farFix(900));
      }
      await h.tour.end();
      await h.tour.start();
      await h.moveTo(nearFix());
      await h.tick();

      expect(h.api.downloads, ['A']);
    });
  });

  group('someone joins along the way', () {
    /// 一個人出發，手上有兩段還沒到的：[near] 那段走到就會播。
    Future<Harness> alone() async {
      final h = await makeHarness();
      h.location.first = farFix(1000);
      await h.tour.start();
      h.api.queue([info('A'), info('B', seq: 2)]);
      await h.tick();
      expect(h.log.of('narration_ready'), hasLength(2));
      return h;
    }

    Future<void> goWith(Harness h, Companions companions) => h.container
        .read(travelerProvider.notifier)
        .save(
          h.container.read(travelerProvider).copyWith(companions: companions),
        );

    test('what was written for one is not played; the new ones are', () async {
      final h = await alone();
      final told = h.api.reported.length;
      await goWith(h, Companions.friends);
      await h.settle();

      expect(h.api.reported.length, told + 1); // 馬上告訴主機，不等下一次定位
      expect(h.api.reported.last.$2.companions, Companions.friends);
      expect(
        [for (final e in h.log.of('narration_dropped')) e['reason']],
        ['in_company', 'in_company'],
      );
      await h.moveTo(nearFix());
      await h.tick();
      expect(h.player.played, isEmpty);

      h.api.queue([info('B', seq: 3)]);
      await h.tick();
      expect(h.player.played, ['B']);
    });

    test('what was put away does not come back either', () async {
      final h = await alone();
      for (var i = 0; i < 3; i++) {
        await h.moveTo(farFix(1000));
      }
      expect(h.log.of('narration_dropped'), hasLength(2));
      await goWith(h, Companions.family);

      await h.moveTo(nearFix());
      await h.tick();

      expect(h.log.of('narration_back'), isEmpty);
      expect(h.player.played, isEmpty);
    });

    test(
      'what the host still made for one is not taken; it is told again',
      () async {
        final h = await alone();
        h.api.reportError = TourApiException('down'); // 這次回報沒送到
        await goWith(h, Companions.friends);
        await h.settle();
        h.api.reportError = null;

        h.api.queue([info('C', seq: 3, forCompany: false)]);
        await h.tick(after: const Duration(seconds: 5));
        await h.moveTo(nearFix());
        await h.tick();
        expect(h.player.played, isEmpty);
        expect(h.api.reported.last.$2.companions, Companions.friends);

        h.api.queue([info('C', seq: 4, forCompany: true)]);
        await h.tick();
        expect(h.player.played, ['C']);
      },
    );

    test('standing still, the host is told until it hears it', () async {
      final h = await alone();
      h.api.reportError = TourApiException('down');
      await goWith(h, Companions.friends);
      await h.settle();
      h.api.reportError = null;
      final told = h.api.reported.length;

      await h.tick(after: const Duration(seconds: 10));
      await h.tick(after: const Duration(seconds: 10));
      expect(h.api.reported.length, told + 1); // 送到了就不再送
      expect(h.api.reported.last.$2.companions, Companions.friends);
    });

    test(
      'joining while setting off is told as soon as it has set off',
      () async {
        final h = await makeHarness();
        final gate = h.api.startGate = Completer<void>();
        final starting = h.tour.start();
        await h.settle();
        await goWith(h, Companions.friends);
        gate.complete();
        await starting;
        await h.tick(after: const Duration(seconds: 10));

        expect(h.api.reported.last.$2.companions, Companions.friends);
      },
    );

    test(
      'alone for a moment and back: what was made for company stays',
      () async {
        final h = await makeHarness();
        await goWith(h, Companions.friends);
        h.location.first = farFix(1000);
        await h.tour.start();
        h.api.queue([
          info('A', forCompany: true),
          info('B', seq: 2, lat: placeLat + 0.02, forCompany: true),
        ]);
        await h.tick();
        await goWith(h, Companions.solo); // 主機可能根本沒聽到這一次
        await goWith(h, Companions.friends);
        await h.moveTo(nearFix());
        await h.tick();

        expect(h.player.played, ['A']);
        expect(h.log.of('narration_dropped'), isEmpty);
      },
    );

    test('from company to alone, or to other company, keeps them', () async {
      final h = await makeHarness();
      await goWith(h, Companions.couple);
      h.location.first = farFix(1000);
      await h.tour.start();
      h.api.queue([info('A')]);
      await h.tick();

      await goWith(h, Companions.friends);
      await goWith(h, Companions.solo);
      await h.moveTo(nearFix());
      await h.tick();

      expect(h.player.played, ['A']);
    });
  });

  group('walking or driving, chosen along the way', () {
    /// 往北開向景點、停在 [meters] 公尺前，手上有一段介紹。
    Future<Harness> approaching(double meters) async {
      final h = await makeHarness();
      h.location.first = farFix(meters + 100);
      await h.tour.start();
      await h.moveTo(farFix(meters));
      h.api.queue([info('A')]);
      await h.tick();
      expect(h.api.downloads, ['A']);
      expect(h.player.played, isEmpty);
      return h;
    }

    test('switching to driving plays what is 450 m ahead, '
        'without a new fix', () async {
      final h = await approaching(450);
      await h.travelBy(TravelMode.driving);
      await h.tick();

      expect(h.player.played, ['A']);
    });

    test('switching back to walking waits until 150 m again', () async {
      final h = await approaching(550);
      await h.travelBy(TravelMode.driving);
      await h.travelBy(TravelMode.walking);
      await h.moveTo(farFix(450));
      await h.tick();
      expect(h.player.played, isEmpty);

      await h.moveTo(nearFix());
      expect(h.player.played, ['A']);
    });

    test('driving keeps it at 900 m; walking puts it away', () async {
      final h = await approaching(900);
      await h.travelBy(TravelMode.driving);
      for (var i = 0; i < 3; i++) {
        await h.moveTo(farFix(900));
      }
      expect(h.log.of('narration_dropped'), isEmpty);

      await h.travelBy(TravelMode.walking);
      for (var i = 0; i < 3; i++) {
        await h.moveTo(farFix(900));
      }
      expect(h.log.of('narration_dropped').single['reason'], 'too_far');
    });

    test('switching to driving takes back what walking put away, '
        'without a new fix', () async {
      final h = await approaching(900);
      for (var i = 0; i < 3; i++) {
        await h.moveTo(farFix(900));
      }
      expect(h.log.of('narration_dropped'), hasLength(1));

      await h.travelBy(TravelMode.driving);
      await h.tick();
      expect(h.log.of('narration_back').single, {'id': 'A'});
      expect(h.api.downloads, ['A', 'A']);
    });

    test('the gap follows the mode too', () async {
      final h = await makeHarness();
      h.location.first = nearFix();
      await h.tour.start();
      h.api.queue([info('A'), info('B', seq: 2)]);
      await h.tick();
      h.player.finish();
      await h.settle();
      await h.tick(after: const Duration(minutes: 1));
      expect(h.player.played, ['A']);

      await h.travelBy(TravelMode.driving);
      await h.tick();
      expect(h.player.played, ['A', 'B']);
    });
  });

  group('a place further ahead, while he stands still', () {
    /// 往北走到離 A 還有 300 公尺停下來；A 已經準備好了。
    Future<Harness> waiting() async {
      final h = await makeHarness();
      h.location.first = farFix(600);
      await h.tour.start();
      for (var left = 600.0; left >= 300; left -= 12) {
        await h.moveTo(farFix(left));
      }
      h.api.queue([info('A')]);
      await h.tick();
      expect(h.player.played, isEmpty);
      return h;
    }

    test('a drifting position does not make it one he passed', () async {
      final h = await waiting();
      for (final left in [312.0, 298.0, 313.0, 300.0, 314.0]) {
        await h.moveTo(farFix(left));
        await h.tick();
      }
      expect(h.player.played, isEmpty);
    });

    test('crossing the street does not either', () async {
      final h = await waiting();
      final here = farFix(300);
      await h.moveTo(RawFix(here.lat - 0.00003, here.lon + 0.00018));
      await h.tick();
      expect(h.player.played, isEmpty);
    });

    test('walking away from it does', () async {
      final h = await waiting();
      for (var left = 312.0; left <= 324; left += 12) {
        await h.moveTo(farFix(left));
      }
      await h.tick();
      expect(h.player.played, isEmpty);

      for (var left = 336.0; left <= 372; left += 12) {
        await h.moveTo(farFix(left));
      }
      await h.tick();
      expect(h.player.played, ['A']);
    });
  });

  group('on a fast road', () {
    Future<(Harness, double)> drive(double metresPerSecond) async {
      final h = await makeHarness();
      await h.travelBy(TravelMode.driving);
      var left = 900 + 80 * metresPerSecond;
      h.location.first = farFix(left);
      await h.tour.start();
      for (var s = 0; s <= 80; s += 5) {
        await h.moveTo(farFix(left));
        h.now = h.now.add(const Duration(seconds: 5));
        left -= 5 * metresPerSecond;
      }
      return (h, left);
    }

    test('a place 900 m ahead is told at 70 km/h, not in town', () async {
      for (final (mps, told) in [
        (19.5, ['A']),
        (8.0, <String>[]),
      ]) {
        final (h, _) = await drive(mps);
        h.api.queue([info('A')]);
        await h.tick();

        expect(h.player.played, told, reason: '$mps m/s');
      }
    });

    test('the host is told how fast', () async {
      final (h, _) = await drive(25);

      expect(h.api.reported.last.$1.speedKmh, closeTo(90, 2));
    });

    test('a story about the area points nowhere', () async {
      final (h, _) = await drive(25);
      h.api.queue([info('A', reachM: 6000)]);
      await h.tick();

      expect(h.player.played, ['A']);
      expect(h.state.placeAngle, isNull);
    });
  });

  group('on a bus, with walking chosen', () {
    /// 從 [from] 公尺外開始，以每秒 8 公尺往景點（負的是過了）開 [seconds] 秒。
    Future<double> ride(Harness h, double from, {int seconds = 60}) async {
      for (var s = 5; s <= seconds; s += 5) {
        h.now = h.now.add(const Duration(seconds: 5));
        await h.moveTo(farFix(from - s * 8));
      }
      return from - seconds * 8;
    }

    Future<Harness> onBoard() async {
      final h = await makeHarness();
      h.location.first = farFix(3000);
      await h.tour.start();
      await h.moveTo(farFix(3000));
      return h;
    }

    test('the host hears it, and what he chose stays', () async {
      final h = await onBoard();
      expect(h.api.started.last.$2.mode, TravelMode.walking);
      await ride(h, 3000);

      expect(h.api.reported.last.$2.mode, TravelMode.driving);
      expect(h.container.read(travelerProvider).mode, TravelMode.walking);
      expect(h.log.of('riding'), [
        {'riding': true},
      ]);
    });

    test('it is told from further ahead, as when driving', () async {
      final h = await onBoard();
      final left = await ride(h, 3000, seconds: 310); // 剩 520 公尺
      h.api.queue([info('A')]);
      await h.tick();
      expect(h.player.played, isEmpty);
      await ride(h, left, seconds: 5);

      expect(h.player.played, ['A']);
    });

    test(
      'a while after getting off it is walking again, without moving',
      () async {
        final h = await onBoard();
        await ride(h, 3000);
        await h.tick(after: const Duration(minutes: 3));
        expect(h.log.of('riding').last, {'riding': false});
      },
    );

    test('the next tour starts without it', () async {
      final h = await onBoard();
      await ride(h, 3000);
      await h.tour.end();
      await h.tour.start();
      expect(h.api.started.last.$2.mode, TravelMode.walking);
    });
  });

  group('reopening the app after the system closed it', () {
    test('goes on with the same tour, without a word', () async {
      final killed = await makeHarness();
      await killed.tour.start();
      final h = await relaunch(killed);

      await h.tour.resumeTrip();
      expect(h.state.active, isTrue);
      expect(h.state.resumed, isTrue);
      expect(h.phrases.played, isEmpty);
      expect(h.log.of('trip_resumed').single, containsPair('away_s', 600));

      // 有了位置就向主機出發，主機自己認得是同一趟
      await h.moveTo(farFix(200));
      h.api.queue([info('old')]); // 主機上還開著：關掉之前的不能直接拿來播
      await h.tick();
      expect(h.api.calls, ['start']);
      h.api.queue([info('A')]);
      await h.tick();
      await h.moveTo(nearFix());
      expect(h.player.played, ['A']);
      expect(h.state.resumed, isFalse); // 開始介紹了，不必再提示
    });

    test('works without a signal: the host is told later', () async {
      final killed = await makeHarness();
      await killed.tour.start();
      final h = await relaunch(killed);
      h.api
        ..pollError = TourApiException('down')
        ..startError = TourApiException('down');
      await h.tour.resumeTrip();
      await h.moveTo(farFix());
      await h.tick();
      expect(h.state.active, isTrue);

      h.api
        ..pollError = null
        ..startError = null;
      await h.tick(after: const Duration(minutes: 1));
      expect(h.api.started, hasLength(1));
    });

    test('not after ending the tour', () async {
      final killed = await makeHarness();
      await killed.tour.start();
      await killed.tour.end();
      final h = await relaunch(killed);
      await h.tour.resumeTrip();

      expect(h.state.active, isFalse);
    });

    test('changing the voice outside a tour does not make one', () async {
      final h = await makeHarness();
      h.tour.useVoice('M1@1.2');
      final again = await relaunch(h);
      await again.tour.resumeTrip();

      expect(again.state.active, isFalse);
    });

    test('nor when it never started', () async {
      final h = await makeHarness();
      await h.tour.resumeTrip();
      expect(h.state.active, isFalse);

      h.api.startError = TourApiException('down');
      await h.tour.start();
      await h.tour.resumeTrip();
      expect(h.state.active, isFalse);
    });

    test('up to two hours after it was last alive, not longer', () async {
      Future<bool> resumes(Duration away) async {
        final killed = await makeHarness();
        await killed.tour.start();
        // 走了三小時：從最後活著的時候算，不是從出發算
        for (var i = 0; i < 180; i++) {
          await killed.tick(after: const Duration(minutes: 1));
        }
        final h = await relaunch(killed, after: away);
        await h.tour.resumeTrip();
        expect(h.log.of('trip_expired'), hasLength(h.state.active ? 0 : 1));
        return h.state.active;
      }

      expect(await resumes(const Duration(hours: 1, minutes: 59)), isTrue);
      expect(await resumes(const Duration(hours: 2)), isFalse);
    });

    test('a tour that is still running is left alone', () async {
      final h = await makeHarness();
      await h.tour.start();
      await h.tour.resumeTrip();

      expect(h.api.calls, ['start']);
      expect(h.state.resumed, isFalse);
    });

    test('opening it twice at once resumes once', () async {
      final killed = await makeHarness();
      await killed.tour.start();
      final h = await relaunch(killed);
      await Future.wait([h.tour.resumeTrip(), h.tour.resumeTrip()]);

      expect(h.log.of('trip_resumed'), hasLength(1));
    });

    test('a paused tour stays paused', () async {
      final killed = await makeHarness();
      await killed.tour.start();
      killed.tour.pause();
      var h = await relaunch(killed);
      await h.tour.resumeTrip();
      expect(h.state.paused, isTrue);
      expect(h.remote.updates.last.paused, isTrue);

      h.tour.resume();
      h = await relaunch(h);
      await h.tour.resumeTrip();
      expect(h.state.paused, isFalse);
    });

    test(
      'headphones gone meanwhile: waits instead of using the speaker',
      () async {
        final killed = await makeHarness();
        await killed.tour.start();
        await killed.settle();
        var h = await relaunch(killed);
        h.onSpeaker = true;
        await h.tour.resumeTrip();
        expect(h.state.paused, isTrue);
        expect(h.state.headphonesLost, isTrue);

        // 使用者按了繼續：就是要用喇叭聽，下次不必再問
        h.tour.resume();
        await h.settle();
        h = await relaunch(h);
        h.onSpeaker = true;
        await h.tour.resumeTrip();
        expect(h.state.paused, isFalse);
      },
    );

    test('a tour on the speaker goes on on the speaker', () async {
      final killed = await makeHarness();
      killed.onSpeaker = true;
      await killed.tour.start();
      await killed.settle();
      final h = await relaunch(killed);
      h.onSpeaker = true;
      await h.tour.resumeTrip();

      expect(h.state.paused, isFalse);
    });

    test('headphones put on along the way count as headphones', () async {
      final killed = await makeHarness();
      killed.onSpeaker = true; // 出發時還沒戴
      await killed.tour.start();
      await killed.settle();
      killed.onSpeaker = false; // 途中接上
      await killed.tick(after: const Duration(minutes: 1));
      final h = await relaunch(killed);
      h.onSpeaker = true;
      await h.tour.resumeTrip();

      expect(h.state.headphonesLost, isTrue);
    });

    test('only the user can choose the speaker, not a passing route', () async {
      final killed = await makeHarness();
      await killed.tour.start();
      await killed.settle();
      killed.onSpeaker = true; // 沒有斷線通知，只是這一刻讀到喇叭
      await killed.tick(after: const Duration(minutes: 1));
      final h = await relaunch(killed);
      h.onSpeaker = true;
      await h.tour.resumeTrip();

      expect(h.state.headphonesLost, isTrue);
    });

    group('with a narration heard but not reported', () {
      /// 斷線時播完了 A，App 接著被關掉。
      Future<Harness> heardOffline() async {
        final killed = await makeHarness();
        await killed.tour.start();
        await killed.moveTo(nearFix());
        killed.api.queue([info('A')]);
        await killed.tick();
        killed.api.playedError = TourApiException('down');
        killed.player.finish();
        await killed.settle();
        expect(killed.api.played, isEmpty);
        return relaunch(killed);
      }

      test('tells the host before setting off again', () async {
        final h = await heardOffline();
        await h.tour.resumeTrip();
        // 出發會讓主機忘掉已發布的介紹：要等回報送完
        final gate = h.api.playedGate = Completer<void>();
        await h.moveTo(nearFix());
        final ticked = h.tick();
        await h.settle();
        expect(h.api.calls, ['played']);
        gate.complete();
        await ticked;

        expect(h.api.played, ['A']);
        expect(h.api.calls, ['played', 'start']);
      });

      test('does not play it again whatever the host says', () async {
        final h = await heardOffline();
        await h.tour.resumeTrip();
        await h.moveTo(nearFix());
        await h.tick();
        h.api.queue([info('A', seq: 9)]);
        await h.tick();

        expect(h.player.played, isEmpty);
      });

      test('once reported it is not reported after the next restart', () async {
        var h = await heardOffline();
        await h.tour.resumeTrip();
        await h.moveTo(nearFix());
        await h.tick();
        expect(h.api.played, ['A']);
        h = await relaunch(h);
        await h.tour.resumeTrip();
        await h.moveTo(nearFix());
        await h.tick();

        expect(h.api.played, isEmpty);
      });

      test('ending the tour does not lose it either', () async {
        final h = await heardOffline();
        await h.tour.resumeTrip();
        await h.tour.end();
        await h.tour.start();
        await h.tick();

        expect(h.api.played, ['A']); // 沒送到的話，之後還會列成沒聽過的
      });
    });

    test('never asks for permission; without it, it says why', () async {
      final killed = await makeHarness();
      await killed.tour.start();
      final h = await relaunch(killed);
      h.location.access = LocationAccess.denied;
      await h.tour.resumeTrip();

      expect(h.state.active, isFalse);
      expect(h.state.error, contains('定位權限'));
    });

    test(
      'setting off by hand is quicker than resuming: no second tour',
      () async {
        final killed = await makeHarness();
        await killed.tour.start();
        final h = await relaunch(killed);
        await Future.wait([h.tour.start(), h.tour.resumeTrip()]);
        await h.settle();

        expect(h.state.active, isTrue);
        expect(h.api.calls.where((c) => c == 'start').length, lessThan(2));
      },
    );
  });

  group('the reminder for when the app gets closed', () {
    test('is kept a few minutes ahead while the tour runs', () async {
      final h = await makeHarness();
      await h.tour.start();
      expect(h.reminder.due, h.now.add(const Duration(minutes: 3)));
      for (var i = 0; i < 120; i++) {
        await h.tick(after: const Duration(seconds: 5));
        // 還活著就永遠不會響
        expect(h.reminder.due!.isAfter(h.now), isTrue);
      }
      expect(h.reminder.postponed, inInclusiveRange(10, 12)); // 一分鐘一次
    });

    test('also when the host is out of reach', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.api.pollError = TourApiException('down');
      await h.tick(after: const Duration(minutes: 2));

      expect(h.reminder.due, h.now.add(const Duration(minutes: 3)));
    });

    test('is taken back when the tour ends', () async {
      final h = await makeHarness();
      await h.tour.start();
      await h.tour.end();
      await h.tick(after: const Duration(minutes: 5));

      expect(h.reminder.due, isNull);
    });

    test('one already shown disappears when the tour goes on', () async {
      final killed = await makeHarness();
      await killed.tour.start();
      final h = await relaunch(killed);
      await h.tour.resumeTrip();

      expect(h.reminder.cancels, 1);
      expect(h.reminder.due, h.now.add(const Duration(minutes: 3)));
    });

    test('permission is asked after setting off, not when resuming', () async {
      final killed = await makeHarness();
      killed.location.granted = false;
      await killed.tour.start();
      expect(killed.reminder.asked, 0);
      killed.location.granted = true;
      await killed.tour.start();
      expect(killed.reminder.asked, 1);
      expect(killed.state.active, isTrue);

      final h = await relaunch(killed);
      await h.tour.resumeTrip();
      expect(h.reminder.asked, 0);
    });
  });

  group('an end the host did not get', () {
    /// 沒有訊號時按了結束。
    Future<Harness> endedOffline() async {
      final h = await makeHarness();
      await h.tour.start();
      h.api.endError = TourApiException('down');
      await h.tour.end();
      expect(h.log.of('end_undelivered'), hasLength(1));
      h.api
        ..endError = null
        ..calls.clear();
      return h;
    }

    test('is sent once the host is back', () async {
      final h = await endedOffline();
      h.now = h.now.add(const Duration(minutes: 5));
      await h.tour.sendPendingEnd();
      await h.tour.sendPendingEnd();

      expect(h.api.calls, ['end']);
      expect(h.log.of('end_delivered_late').single, {'late_s': 300});
    });

    test('keeps trying for as long as it fails', () async {
      final h = await endedOffline();
      h.api.endError = TourApiException('still down');
      await h.tour.sendPendingEnd();
      h.api.endError = null;
      await h.tour.sendPendingEnd();

      expect(h.api.calls, ['end', 'end']);
    });

    test('is sent before the next tour starts', () async {
      final h = await endedOffline();
      await h.tour.start();
      await h.tour.sendPendingEnd(); // 已經在新的一趟裡：不可以把它結束掉

      expect(h.api.calls, ['end', 'start']);
    });

    test('also after the app was closed', () async {
      final h = await relaunch(await endedOffline());
      await h.tour.resumeTrip();
      expect(h.state.active, isFalse);
      await h.tour.start();

      expect(h.api.calls, ['end', 'start']);
    });

    test('closed in the middle of sending it counts as not sent', () async {
      final killed = await makeHarness();
      await killed.tour.start();
      killed.api.endGate = Completer<void>();
      unawaited(killed.tour.end());
      await killed.settle();
      final h = await relaunch(killed);
      await h.tour.sendPendingEnd();

      expect(h.api.calls, ['end']);
    });

    test('while it cannot be sent the next tour does not start', () async {
      final h = await endedOffline();
      h.api.endError = TourApiException('down');
      await h.tour.start();

      expect(h.state.active, isFalse);
      expect(h.state.error, contains('連不上主機'));
      expect(h.api.calls, ['end']);
    });

    test('a host that refuses it does not keep us at home', () async {
      final h = await endedOffline();
      h.api.endError = TourApiException('boom', statusCode: 500);
      await h.tour.start();
      expect(h.state.active, isTrue);

      // 已經是新的一趟：之後連上、或重開接續，都不可以把它結束掉
      h.api.endError = null;
      h.api.calls.clear();
      await h.tour.sendPendingEnd();
      final again = await relaunch(h);
      await again.tour.resumeTrip();
      await again.moveTo(farFix());
      await again.tick();
      expect([...h.api.calls, ...again.api.calls], ['start']);
    });

    test('goes out first too when the position comes later', () async {
      final h = await endedOffline();
      h.location.first = RawFix(farFix().lat, placeLon, accuracy: 1400);
      await h.tour.start();
      await h.moveTo(farFix());
      await h.tick();

      expect(h.api.calls, ['end', 'start']);
    });

    test('ending and setting off right away keeps the order', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.api.calls.clear();
      final gate = h.api.endGate = Completer<void>();
      unawaited(h.tour.end());
      await h.settle();
      final started = h.tour.start();
      await h.settle();
      expect(h.api.calls, ['end']);
      gate.complete();
      await started;

      expect(h.api.calls, ['end', 'start']);
      expect(h.state.active, isTrue);
    });

    group('while the host is still being told that we set off', () {
      /// 主機重啟過，正在重新告訴它出發。
      Future<(Harness, Future<void>)> settingOff() async {
        final h = await makeHarness();
        await h.tour.start();
        h.api.queueInactive();
        h.api.startGate = Completer<void>();
        final ticked = h.tour.tick();
        await h.settle();
        h.api.calls.clear();
        return (h, ticked);
      }

      test('goes out after that, never before', () async {
        final (h, ticked) = await settingOff();
        final ended = h.tour.end();
        await h.settle();
        expect(h.api.calls, isEmpty);

        h.api.startGate!.complete();
        await Future.wait([ticked, ended]);
        expect(h.api.calls, ['end']);
      });

      test('the late answer does not make us forget the end', () async {
        final (h, ticked) = await settingOff();
        h.api.endError = TourApiException('down');
        final ended = h.tour.end();
        h.api.startGate!.complete();
        await Future.wait([ticked, ended]);
        h.api
          ..endError = null
          ..calls.clear();
        await h.tour.sendPendingEnd();

        expect(h.api.calls, ['end']);
      });

      test('it is sent even when setting off failed', () async {
        final (h, ticked) = await settingOff();
        final ended = h.tour.end();
        h.api.startGate!.completeError(TourApiException('down'));
        await Future.wait([ticked, ended]);

        expect(h.api.calls, ['end']);
      });
    });

    test('is not sent into the tour that is just setting off', () async {
      final h = await endedOffline();
      h.api.endError = TourApiException('boom', statusCode: 500); // 主機不收
      h.api.startGate = Completer<void>();
      final started = h.tour.start();
      await h.settle();
      h.api.endError = null;
      final late = h.tour.sendPendingEnd(); // 這時剛好連上主機
      await h.settle();
      h.api.startGate!.complete();
      await Future.wait([started, late]);

      expect(h.api.calls, ['end', 'start']);
      expect(h.state.active, isTrue);
    });

    test('a damaged note does not keep us at home', () async {
      final h = await makeHarness(
        stored: {TripStore.endPendingKey: 'not a number'},
      );
      await h.tour.sendPendingEnd();
      await h.tour.start();

      expect(h.state.active, isTrue);
      expect(h.api.calls, ['start']);
    });

    test('ending while it is being sent: the next tour is not begun', () async {
      final h = await endedOffline();
      h.location.first = RawFix(farFix().lat, placeLon, accuracy: 1400);
      await h.tour.start(); // 等有位置才告訴主機
      await h.moveTo(farFix());
      final gate = h.api.endGate = Completer<void>();
      final ticked = h.tour.tick(); // 先補送上一趟的結束
      await h.settle();
      expect(h.api.calls, ['end']);
      final ended = h.tour.end();
      gate.complete();
      await Future.wait([ticked, ended]);

      expect(h.api.calls, isNot(contains('start')));
    });

    test('after two hours the host closes that tour by itself', () async {
      final h = await endedOffline();
      h.now = h.now.add(const Duration(hours: 2));
      await h.tour.sendPendingEnd();
      await h.tour.start();

      expect(h.api.calls, ['start']);
    });
  });

  group('a long stop near a place', () {
    const half = Duration(minutes: 30);

    test('an hour of lunch later it still plays', () async {
      final h = await makeHarness();
      await h.tour.start();
      await h.moveTo(farFix(200));
      h.api.queue([info('A')]);
      await h.tick();
      await h.tick(after: const Duration(hours: 1));
      await h.moveTo(nearFix());

      expect(h.player.played, ['A']);
      expect(h.api.downloads, ['A']);
    });

    test('what would no longer be true is replaced by a new script', () async {
      final h = await makeHarness();
      await h.tour.start();
      await h.moveTo(farFix(200));
      h.api.queue([info('A', freshFor: half)]);
      await h.tick();
      await h.tick(after: half);
      expect(h.log.of('narration_dropped').single, {
        'id': 'A',
        'reason': 'too_old',
      });
      await h.moveTo(nearFix());
      expect(h.player.played, isEmpty); // 寧可安靜也不說錯

      h.api.queue([info('A', seq: 2)]);
      await h.tick();
      expect(h.player.played, ['A']);
    });

    test('also when the new one comes while a question is asked', () async {
      final h = await makeHarness();
      await h.tour.start();
      await h.moveTo(nearFix());
      h.tour.beginQuestion(); // 這段期間不重新評估
      h.api.queue([info('A', freshFor: half)]);
      await h.tick();
      h.api.queue([info('A', seq: 2)]);
      await h.tick(after: half);
      h.tour.endQuestion();
      await h.settle();

      expect(h.player.played, ['A']);
      expect(h.api.downloads, ['A', 'A']);
    });

    test('put away and taken out again, it is as old as it was', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.api.queue([info('A', freshFor: half)]);
      await h.tick();
      for (var i = 0; i < 3; i++) {
        await h.moveTo(farFix(900));
      }
      await h.tick(after: half);
      await h.moveTo(nearFix());
      await h.tick();
      expect(h.player.played, isEmpty);

      h.api.queue([info('A', seq: 2)]);
      await h.tick();
      expect(h.player.played, ['A']);
    });

    test('a new script also replaces one that was put away', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.api.queue([info('A', freshFor: half)]);
      await h.tick();
      for (var i = 0; i < 3; i++) {
        await h.moveTo(farFix(900));
      }
      await h.moveTo(farFix(450)); // 主機已經算附近，手機還沒拿出來
      h.api.queue([info('A', seq: 2)]);
      await h.tick(after: half);
      await h.moveTo(nearFix());
      await h.tick();

      expect(h.player.played, ['A']);
    });

    test('one that is already playing is finished', () async {
      final h = await makeHarness();
      await h.tour.start();
      await h.moveTo(nearFix());
      h.api.queue([info('A', freshFor: half)]);
      await h.tick();
      h.tour.pause();
      h.api.queue([info('A', seq: 2)]); // 主機以為過期、重寫好了
      await h.tick(after: const Duration(hours: 1));
      h.tour.resume();
      h.player.finish();
      await h.settle();
      await h.tick(after: const Duration(minutes: 5));

      expect(h.player.played, ['A']);
      expect(h.api.played, ['A']);
    });
  });

  group('sitting still, the time still moves on', () {
    // 沒有新的定位，主機卻要靠當地時間知道已經傍晚了
    test('what is caught up after an outage says what time it is', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.api.pollError = TourApiException('down');
      await h.tick();
      h.api.pollError = null;
      await h.tick(after: const Duration(hours: 3));

      expect(h.api.reported.last.$1.time, h.now);
    });

    test('so does setting off again on a host that restarted', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.api.queueInactive();
      await h.tick(after: const Duration(hours: 3));

      expect(h.api.started.last.$1.time, h.now);
    });

    test('and a question', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.now = h.now.add(const Duration(hours: 3));

      expect(h.tour.position!.time, h.now);
    });
  });

  group('a new script for a place we already have one for', () {
    NarrationInfo rewritten({double seconds = 40}) => NarrationInfo(
      seq: 2,
      id: 'A',
      name: '景點A',
      lat: placeLat,
      lon: placeLon,
      audioSeconds: seconds,
    );

    Future<Harness> having({Duration? freshFor}) async {
      final h = await makeHarness();
      await h.tour.start();
      h.api.queue([info('A', freshFor: freshFor)]);
      await h.tick();
      expect(h.api.downloads, ['A']);
      return h;
    }

    test('takes its place even if the old one is not stale yet', () async {
      final h = await having(freshFor: const Duration(minutes: 30));
      h.api.queue([rewritten()]);
      await h.tick(after: const Duration(minutes: 29));
      expect(h.api.downloads, ['A', 'A']);
      await h.tick(after: const Duration(minutes: 2)); // 舊的這時才過期
      await h.moveTo(nearFix());

      expect(h.player.played, ['A']);
      expect(h.log.of('play_start').single['audio_seconds'], 40);
      expect(h.log.of('narration_dropped'), isEmpty);
    });

    test('also for one that was put away', () async {
      final h = await having();
      for (var i = 0; i < 3; i++) {
        await h.moveTo(farFix(900));
      }
      h.api.queue([rewritten()]);
      await h.tick();
      expect(h.api.downloads, ['A']); // 還在遠處：不必現在抓
      await h.moveTo(nearFix());
      await h.tick();

      expect(h.log.of('play_start').single['audio_seconds'], 40);
      expect(h.player.played, ['A']);
    });

    test('the same audio is not fetched again', () async {
      final h = await having(freshFor: const Duration(minutes: 30));
      h.api.queue([rewritten(seconds: 30)]); // 主機重啟後重新發布同一份
      await h.tick(after: const Duration(minutes: 29));
      h.api.downloadError = TourApiException('no signal');
      await h.tick(after: const Duration(minutes: 5));
      await h.moveTo(nearFix());

      expect(h.api.downloads, ['A']);
      expect(h.player.played, ['A']);
    });

    test('the one being played is left alone', () async {
      final h = await having();
      await h.moveTo(nearFix());
      expect(h.player.played, ['A']);
      h.api.queue([rewritten()]);
      await h.tick();
      h.player.finish();
      await h.settle();
      await h.tick(after: const Duration(minutes: 10));

      expect(h.player.played, ['A']);
    });
  });

  group('how long ago it was heard', () {
    Future<Harness> heardWithoutHost() async {
      final h = await makeHarness();
      await h.tour.start();
      await h.moveTo(nearFix());
      h.api.queue([info('A')]);
      await h.tick();
      h.api.playedError = TourApiException('down');
      h.player.finish();
      await h.settle();
      return h;
    }

    test('goes with a report that comes late', () async {
      final h = await heardWithoutHost();
      h.api.playedError = null;
      await h.tick(after: const Duration(minutes: 40));

      expect(h.api.playedAgo, [const Duration(minutes: 40)]);
    });

    test('also when the app was closed in between', () async {
      final h = await relaunch(await heardWithoutHost());
      await h.tour.resumeTrip();
      await h.moveTo(nearFix());
      await h.tick();

      expect(h.api.playedAgo, [const Duration(minutes: 10)]);
    });

    test('and when it is told along with a change of voice', () async {
      final h = await heardWithoutHost();
      h.now = h.now.add(const Duration(minutes: 40));

      expect(h.tour.playbackReport.playedIds, ['A']);
      expect(h.tour.playbackReport.playedAgo, {
        'A': const Duration(minutes: 40),
      });
    });

    // 主機不收負的秒數，整列回報會跟著卡住
    test('is never negative when the phone clock was set back', () async {
      final h = await heardWithoutHost();
      h.now = h.now.subtract(const Duration(minutes: 10));
      expect(h.tour.playbackReport.playedAgo, {'A': Duration.zero});

      h.api.playedError = null;
      await h.tick(after: const Duration(minutes: 1));
      expect(h.api.playedAgo, [Duration.zero]);
    });
  });

  group('host unreachable', () {
    const retry = Duration(seconds: 70); // 比退避上限長，保證下一次一定會重試

    test('a flaky signal never announces anything', () async {
      final h = await makeHarness();
      await h.tour.start();
      for (var i = 0; i < 20; i++) {
        h.api.pollError = i.isEven ? TourApiException('down') : null;
        await h.tick(after: const Duration(seconds: 15));
      }

      expect(h.phrases.played, [FixedPhrase.startTour]);
    });

    test('speaks only after about a minute without the host', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.api.pollError = TourApiException('down');
      final start = h.now;
      await h.tick();
      while (!h.phrases.played.contains(FixedPhrase.hostUnreachable)) {
        await h.tick(after: const Duration(seconds: 5));
        if (h.now.difference(start) > const Duration(minutes: 5)) break;
      }

      expect(h.now.difference(start), const Duration(seconds: 70));
    });

    test('says the unreachable phrase once, however long the outage', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.api.pollError = TourApiException('down');

      await h.tick();
      await h.tick(after: retry);
      await h.tick(after: retry);

      expect(h.phrases.played, [
        FixedPhrase.startTour,
        FixedPhrase.hostUnreachable,
      ]);
    });

    test('backs off instead of polling on every tick', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.api.pollError = TourApiException('down');
      await h.tick();
      final pollsAfterFailure = h.api.polls.length;

      await h.tick(after: const Duration(seconds: 5));
      expect(h.api.polls.length, pollsAfterFailure);

      await h.tick(after: const Duration(seconds: 5));
      expect(h.api.polls.length, pollsAfterFailure + 1);
    });

    test('recovering resumes narration quietly and never replays', () async {
      final h = await makeHarness();
      await h.tour.start();
      await h.moveTo(nearFix());
      h.api.queue([info('A', seq: 1)]);
      await h.tick();
      h.player.finish();
      await h.settle();
      h.api.pollError = TourApiException('down');
      await h.tick(after: const Duration(minutes: 5));
      await h.tick(after: retry);
      expect(h.phrases.played, contains(FixedPhrase.hostUnreachable));
      final spoken = h.phrases.played.length;

      h.api.pollError = null;
      h.api.queue([info('B', seq: 2)]);
      await h.tick(after: retry);

      expect(h.api.polls.last, 1); // 還是從上次的進度往後問
      expect(h.player.played, ['A', 'B']);
      expect(h.phrases.played, hasLength(spoken)); // 重新連上不念
    });

    test(
      'a narration the host no longer has is dropped, not retried',
      () async {
        final h = await makeHarness();
        await h.tour.start();
        await h.moveTo(nearFix());
        h.api.downloadError = TourApiException('gone', statusCode: 404);
        h.api.queue([info('A')]);

        await h.tick();
        final downloads = h.api.downloads.length;
        for (var i = 0; i < 5; i++) {
          await h.tick(after: const Duration(seconds: 15));
        }

        expect(h.api.downloads.length, downloads); // 不再重抓
        expect(h.player.played, isEmpty);
        expect(
          h.phrases.played.where((p) => p == FixedPhrase.hostUnreachable),
          isEmpty, // 主機還在，只是這段不在了：不是斷線
        );
      },
    );

    test(
      'a server error on the download is still treated as an outage',
      () async {
        final h = await makeHarness();
        await h.tour.start();
        await h.moveTo(nearFix());
        h.api.downloadError = TourApiException('boom', statusCode: 503);
        h.api.queue([info('A')]);
        await h.tick();
        h.api.downloadError = null;

        await h.tick(after: retry);

        expect(h.player.played, ['A']);
      },
    );

    test('a second outage is announced again, ten minutes later', () async {
      final h = await makeHarness();
      Iterable<FixedPhrase> spoken() =>
          h.phrases.played.where((p) => p == FixedPhrase.hostUnreachable);
      await h.tour.start();
      h.api.pollError = TourApiException('down');
      await h.tick();
      await h.tick(after: retry);
      expect(spoken(), hasLength(1));
      h.api.pollError = null;
      await h.tick(after: retry);
      h.api.pollError = TourApiException('down');
      await h.tick(after: retry);
      await h.tick(after: retry);
      expect(spoken(), hasLength(1)); // 離上次還不到十分鐘

      await h.tick(after: const Duration(minutes: 7));
      expect(spoken(), hasLength(2));
    });

    test('waits for the narration in progress before speaking', () async {
      final h = await makeHarness();
      await h.tour.start();
      await h.moveTo(nearFix());
      h.api.queue([info('A')]);
      await h.tick();
      expect(h.player.events, contains('play:景點A'));

      h.api.pollError = TourApiException('down');
      await h.tick(after: retry);
      await h.tick(after: retry);
      expect(h.phrases.played, [FixedPhrase.startTour]);

      h.player.finish();
      await h.settle();
      await h.tick(after: const Duration(seconds: 5));
      expect(h.phrases.played, [
        FixedPhrase.startTour,
        FixedPhrase.hostUnreachable,
      ]);
    });

    test(
      'a host that comes back before the phrase is due stays quiet',
      () async {
        final h = await makeHarness();
        await h.tour.start();
        await h.moveTo(nearFix());
        h.api.queue([info('A')]);
        await h.tick();
        h.api.pollError = TourApiException('down');
        await h.tick(after: retry);
        await h.tick(after: retry);
        h.api.pollError = null;
        await h.tick(after: retry);

        h.player.finish();
        await h.settle();
        await h.tick(after: retry);

        expect(h.phrases.played, [FixedPhrase.startTour]);
      },
    );

    test('stays silent while paused and speaks once resumed', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.tour.pause();
      h.api.pollError = TourApiException('down');

      await h.tick();
      await h.tick(after: retry);
      expect(h.phrases.played, [FixedPhrase.startTour]);

      h.tour.resume();
      await h.settle();
      expect(h.phrases.played, [
        FixedPhrase.startTour,
        FixedPhrase.hostUnreachable,
      ]);
    });

    test('position reports pause during the outage, then catch up', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.api.pollError = TourApiException('down');
      await h.tick();
      final reported = h.api.reported.length;

      await h.moveTo(farFix(200));
      expect(h.api.reported.length, reported);

      h.api.pollError = null;
      await h.tick(after: retry);

      expect(h.api.reported.length, reported + 1);
      expect(h.api.reported.last.$1.lat, closeTo(farFix(200).lat, 1e-9));
    });

    test('a narration whose download failed is fetched again once the host is '
        'back', () async {
      final h = await makeHarness();
      await h.tour.start();
      await h.moveTo(nearFix());
      h.api.downloadError = TourApiException('dropped');
      h.api.queue([info('A')]);

      await h.tick();
      expect(h.player.played, isEmpty);
      await h.tick(after: const Duration(seconds: 5)); // 退避中，不再下載
      expect(h.api.downloads, ['A']);

      h.api.downloadError = null;
      await h.tick(after: retry);

      expect(h.player.played, ['A']);
    });

    test('overlapping ticks do not poll twice at once', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.api.pollGate = Completer<void>();

      final first = h.tour.tick();
      final second = h.tour.tick();
      h.api.pollGate!.complete();
      await Future.wait([first, second]);

      expect(h.api.polls, hasLength(1));
    });

    test('the phrase is not spoken on top of a narration that starts at the '
        'same moment', () async {
      final h = await makeHarness();
      await h.tour.start();
      await h.moveTo(nearFix());
      h.tour.pause();
      h.api.queue([info('A')]);
      await h.tick();
      h.api.pollError = TourApiException('down');
      await h.tick(after: retry);
      await h.tick(after: retry);

      h.phrases.gate = Completer<void>();
      h.tour.resume();
      await h.settle();
      expect(h.phrases.played, contains(FixedPhrase.hostUnreachable));
      expect(h.player.played, isEmpty);

      h.phrases.gate!.complete();
      await h.settle();
      expect(h.player.played, ['A']);
    });

    test('a new tour starts with a healthy link', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.api.pollError = TourApiException('down');
      await h.tick();
      await h.tour.end();
      h.api.pollError = null;

      await h.tour.start();
      final polls = h.api.polls.length;
      h.api.pollError = TourApiException('down');
      await h.tick(after: retry); // 沒有上一趟留下的退避，立刻輪詢

      expect(h.api.polls, hasLength(polls + 1));
      // 上一趟的斷線不算進這一趟的一分鐘
      expect(h.phrases.played, isNot(contains(FixedPhrase.hostUnreachable)));
    });
  });

  group('while a question is being asked', () {
    test(
      'a narration that is ready waits until the question is over',
      () async {
        final h = await makeHarness();
        await h.tour.start();
        h.api.queue([info('A')]);
        await h.moveTo(nearFix());

        h.tour.beginQuestion();
        await h.tick();
        expect(h.player.played, isEmpty);

        h.tour.endQuestion();
        await h.tick();
        expect(h.player.played, ['A']);
      },
    );

    test(
      'overlapping questions only release the hold when all are done',
      () async {
        final h = await makeHarness();
        await h.tour.start();
        h.api.queue([info('A')]);
        await h.moveTo(nearFix());

        h.tour.beginQuestion();
        h.tour.beginQuestion();
        h.tour.endQuestion();
        await h.tick();
        expect(h.player.played, isEmpty);

        h.tour.endQuestion();
        await h.tick();
        expect(h.player.played, ['A']);
      },
    );

    test('a hold from the last tour does not undo one on this tour', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.tour.beginQuestion();
      await h.tour.end();

      await h.tour.start();
      h.tour.beginQuestion();
      h.tour.endQuestion(); // 上一趟晚到的
      h.api.queue([info('A')]);
      await h.moveTo(nearFix());
      await h.tick();
      expect(h.player.played, isEmpty);

      h.tour.endQuestion();
      await h.settle();
      expect(h.player.played, ['A']);
    });

    test(
      'the unreachable phrase waits too, so it does not talk over an answer',
      () async {
        final h = await makeHarness();
        await h.tour.start();
        h.tour.beginQuestion();
        h.api.pollError = TourApiException('down');

        await h.tick();
        await h.tick(after: const Duration(seconds: 70));
        expect(h.phrases.played, [FixedPhrase.startTour]);

        h.tour.endQuestion();
        await h.tick(after: const Duration(seconds: 70));
        expect(h.phrases.played, contains(FixedPhrase.hostUnreachable));
      },
    );
  });

  group('the host failing during a question', () {
    test('counts as an outage: the unreachable phrase is said once', () async {
      final h = await makeHarness();
      await h.tour.start();

      h.tour.noteHostFailed();
      h.tour.noteHostFailed();
      await h.tick();
      expect(h.phrases.played, [FixedPhrase.startTour]); // 單次失敗不算斷線
      h.tour.noteHostFailed();
      h.api.pollError = TourApiException('down');
      await h.tick(after: const Duration(seconds: 70));
      await h.tick(after: const Duration(seconds: 70));

      expect(
        h.phrases.played.where((p) => p == FixedPhrase.hostUnreachable),
        hasLength(1),
      );
    });

    test('reaching the host again ends the outage quietly', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.tour.noteHostFailed();
      h.tour.noteHostReached();
      h.now = h.now.add(const Duration(seconds: 70));
      h.tour.noteHostFailed(); // 重新起算
      await h.tick();

      expect(h.phrases.played, [FixedPhrase.startTour]);
    });

    test('exposes the latest position for questions', () async {
      final h = await makeHarness();
      expect(h.tour.position, isNull);
      await h.tour.start();
      await h.moveTo(nearFix());

      expect(h.tour.position!.lat, closeTo(nearFix().lat, 1e-9));
    });
  });

  group('a question interrupting a narration', () {
    NarrationInfo withStarts(String id) => NarrationInfo(
      seq: 1,
      id: id,
      name: '景點$id',
      lat: placeLat,
      lon: placeLon,
      audioSeconds: 30,
      unitStarts: const [0.0, 1.5, 3.5],
    );

    Future<Harness> playing() async {
      final h = await makeHarness();
      await h.tour.start();
      h.api.queue([withStarts('A')]);
      await h.moveTo(nearFix());
      await h.tick();
      expect(h.player.played, ['A']);
      return h;
    }

    Duration at(double seconds) =>
        Duration(microseconds: (seconds * 1000000).round());

    test(
      'stops the narration and, after the answer, resumes from the start of the interrupted sentence',
      () async {
        final h = await playing();
        h.player.positionNow = at(2.0); // 第二句講到一半

        h.tour.beginQuestion();
        await h.settle();
        // 不釋放 audio focus：緊接著要念短句、播答案，其他 App 的音量不要在中間跳回來
        expect(h.player.events, contains('stop(keep focus)'));

        h.tour.endQuestion();
        await h.settle();

        expect(h.player.played, ['A', 'A']);
        expect(h.player.starts, [Duration.zero, at(1.5)]);
      },
    );

    test(
      'interrupted exactly at a sentence boundary resumes at that boundary',
      () async {
        final h = await playing();
        h.player.positionNow = at(3.5);

        h.tour.beginQuestion();
        await h.settle();
        h.tour.endQuestion();
        await h.settle();

        expect(h.player.starts.last, at(3.5));
      },
    );

    test(
      'is not counted as told until the resumed playback reaches the end',
      () async {
        final h = await playing();
        h.player.positionNow = at(2.0);
        h.tour.beginQuestion();
        await h.settle();
        expect(h.api.played, isEmpty); // 被打斷不算講過

        h.tour.endQuestion();
        await h.settle();
        expect(h.api.played, isEmpty); // 接著播的時候也還沒播完

        h.player.finish();
        await h.settle();
        expect(h.api.played, ['A']);
      },
    );

    test(
      'nothing else starts while it waits for the answer, and the status still shows it',
      () async {
        final h = await playing();
        h.api.queue([
          NarrationInfo(
            seq: 2,
            id: 'B',
            name: '景點B',
            lat: placeLat,
            lon: placeLon,
            audioSeconds: 30,
          ),
        ]);
        h.player.positionNow = at(2.0);

        h.tour.beginQuestion();
        await h.tick();

        expect(h.player.played, ['A']);
        expect(h.state.nowPlaying, '景點A');
      },
    );

    test(
      'a second question while resumed interrupts again from the new position',
      () async {
        final h = await playing();
        h.player.positionNow = at(2.0);
        h.tour.beginQuestion();
        await h.settle();
        h.tour.endQuestion();
        await h.settle();

        h.player.positionNow = at(4.0); // 接著播之後又被打斷
        h.tour.beginQuestion();
        await h.settle();
        h.tour.endQuestion();
        await h.settle();

        expect(h.player.starts, [Duration.zero, at(1.5), at(3.5)]);
        expect(h.api.played, isEmpty);
      },
    );

    test('with no narration playing a question changes nothing', () async {
      final h = await makeHarness();
      await h.tour.start();

      h.tour.beginQuestion();
      await h.settle();
      h.tour.endQuestion();
      await h.settle();

      expect(h.player.events, isEmpty);
      expect(h.player.played, isEmpty);
    });

    test(
      'when the tour is paused it stays paused until the user resumes',
      () async {
        final h = await playing();
        h.tour.pause();
        h.player.positionNow = at(2.0);

        h.tour.beginQuestion();
        await h.settle();
        h.tour.endQuestion();
        await h.settle();
        expect(h.player.played, ['A']); // 使用者要安靜：答完也不自己接著講

        h.tour.resume();
        await h.settle();
        expect(h.player.played, ['A', 'A']);
        expect(h.player.starts.last, at(1.5));
      },
    );

    test(
      'ending the tour while waiting for the answer drops the interrupted narration',
      () async {
        final h = await playing();
        h.player.positionNow = at(2.0);
        h.tour.beginQuestion();
        await h.settle();

        await h.tour.end();
        h.tour.endQuestion();
        await h.settle();

        expect(h.player.played, ['A']);
        expect(h.api.played, isEmpty);
      },
    );

    test(
      'a narration that is still being fetched waits for the answer instead of talking over it',
      () async {
        final h = await makeHarness();
        await h.tour.start();
        h.api.downloadGate = Completer<void>();
        h.api.queue([withStarts('A')]);
        await h.moveTo(nearFix());
        await h.tick();

        h.tour.beginQuestion();
        h.api.downloadGate!.complete();
        await h.settle();
        expect(h.player.played, isEmpty);

        h.tour.endQuestion();
        await h.tick();
        expect(h.player.played, ['A']);
        expect(h.player.starts, [Duration.zero]);
      },
    );

    test('without sentence starts it resumes where it was cut off', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.api.queue([info('A')]); // 舊主機：沒有各句起點
      await h.moveTo(nearFix());
      await h.tick();
      h.player.positionNow = at(7.25);

      h.tour.beginQuestion();
      await h.settle();
      h.tour.endQuestion();
      await h.settle();

      expect(h.player.starts.last, at(7.25));
    });

    test(
      'an answer that is over almost at once still resumes exactly once and keeps others waiting',
      () async {
        final h = await playing();
        h.api.queue([
          NarrationInfo(
            seq: 2,
            id: 'B',
            name: '景點B',
            lat: placeLat,
            lon: placeLon,
            audioSeconds: 30,
          ),
        ]);
        h.player.positionNow = at(2.0);

        h.tour.beginQuestion();
        h.tour.endQuestion(); // 問題極短或辨識為空：幾乎馬上就答完了
        await h.settle();
        await h.tick();

        expect(h.player.played, ['A', 'A']);
        expect(h.player.starts.last, at(1.5));
        expect(h.state.nowPlaying, '景點A'); // 還在講 A，B 不能疊上來

        h.player.finish();
        await h.settle();
        expect(h.api.played, ['A']);
      },
    );

    test(
      'a narration that finishes at the very moment a question starts is not played again',
      () async {
        final h = await playing();

        h.player.finish();
        h.tour.beginQuestion(); // 同一刻
        await h.settle();
        h.tour.endQuestion();
        await h.settle();

        expect(h.player.played, ['A']);
        expect(h.api.played, ['A']);
        expect(h.state.nowPlaying, isNull);
      },
    );

    test(
      'a second question while already waiting does not move the resume point',
      () async {
        final h = await playing();
        h.tour.pause();
        h.player.positionNow = at(2.0);
        h.tour.beginQuestion();
        await h.settle();
        h.tour.endQuestion(); // 暫停中：不自己接著講，接續點留著
        await h.settle();

        h.player.positionNow = Duration.zero; // 播放器已經停了，位置不可靠
        h.tour.beginQuestion();
        await h.settle();
        h.tour.endQuestion();
        await h.settle();
        h.tour.resume();
        await h.settle();

        expect(h.player.starts.last, at(1.5));
      },
    );

    test(
      'a finished narration is reported once and the gap rule starts from then',
      () async {
        final h = await playing();
        h.player.positionNow = at(2.0);
        h.tour.beginQuestion();
        await h.settle();
        h.tour.endQuestion();
        await h.settle();

        h.player.finish();
        await h.settle();

        expect(h.api.played, ['A']);
        expect(h.state.nowPlaying, isNull);
      },
    );
  });
}
