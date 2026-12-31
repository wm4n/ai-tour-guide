import 'dart:async';

import 'package:buddy_tour/audio/audio_interruptions.dart';
import 'package:buddy_tour/audio/fixed_phrase.dart';
import 'package:buddy_tour/audio/phrase_player.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:just_audio_platform_interface/just_audio_platform_interface.dart';

import '../support/fake_just_audio.dart';
import '../tour/fakes.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const audioSession = MethodChannel('com.ryanheise.audio_session');
  late FakeJustAudio platform;

  setUp(() {
    platform = FakeJustAudio();
    JustAudioPlatform.instance = platform;
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(audioSession, (_) async => null);
  });

  tearDown(() {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(audioSession, null);
  });

  test('a phrase that never loads does not block the ones after it', () async {
    platform.loadGate = Completer<void>();
    final player = JustAudioPhrasePlayer(
      localFile: (phrase) => '/phrases/${phrase.number}.wav',
      releaseFocus: () async {},
      loadTimeout: const Duration(milliseconds: 500),
    );
    await player
        .play(FixedPhrase.startTour)
        .timeout(const Duration(seconds: 3));

    platform.loadGate = null;
    final next = player.play(FixedPhrase.hostUnreachable);
    await settleAudio();
    platform.current!.finish();
    await next.timeout(const Duration(seconds: 3));
    expect(platform.plays, 1);
  });

  group('with the headphones or the audio taken away', () {
    late StreamController<void> deviceGone;
    late Completer<bool> phoneOnly;
    late AudioInterruptions interruptions;
    late JustAudioPhrasePlayer player;

    setUp(() {
      deviceGone = StreamController<void>(sync: true);
      phoneOnly = Completer<bool>();
      interruptions =
          AudioInterruptions(
            phoneSpeakersOnly: () => phoneOnly.future,
            confirmAfter: Duration.zero,
          )..listenTo(
            interruptions: const Stream.empty(),
            deviceGone: deviceGone.stream,
          );
      player = JustAudioPhrasePlayer(
        localFile: (phrase) => '/phrases/${phrase.number}.wav',
        releaseFocus: () async {},
        interruptions: interruptions,
      );
    });

    test('a phrase goes on when the headphones are still there', () async {
      final done = player.play(FixedPhrase.thinkingLookup);
      await settleAudio();
      deviceGone.add(null);
      await settleAudio();
      expect(platform.current!.playing, isFalse);

      phoneOnly.complete(false);
      await settleAudio();
      expect(platform.current!.playing, isTrue);
      platform.current!.finish();
      await done.timeout(const Duration(seconds: 3));
    });

    test('a phrase ends when they are gone, even while loading', () async {
      platform.loadGate = Completer<void>();
      final done = player.play(FixedPhrase.thinkingLookup);
      await settleAudio();
      deviceGone.add(null);
      platform.loadGate!.complete();
      await settleAudio();
      phoneOnly.complete(true);
      await done.timeout(const Duration(seconds: 3));

      expect(platform.plays, 0);
    });

    test('a call ends the phrase and no other one starts', () async {
      final done = player.play(FixedPhrase.thinkingLookup);
      await settleAudio();
      final before = platform.plays;
      interruptions.begin();
      await done.timeout(const Duration(seconds: 3));
      await player
          .play(FixedPhrase.thinkingWeb)
          .timeout(const Duration(seconds: 3));

      expect(platform.plays, before);
    });
  });

  group('the audio session', () {
    test(
      'is activated the same way as for narrations before each phrase',
      () async {
        final events = <String>[];
        final player = JustAudioPhrasePlayer(
          localFile: (phrase) => '/phrases/${phrase.number}.wav',
          activateFocus: () async {
            events.add('activated, ${platform.plays} played');
            return true;
          },
          releaseFocus: () async {},
        );
        for (final phrase in [FixedPhrase.startTour, FixedPhrase.thinkingWeb]) {
          final done = player.play(phrase);
          await settleAudio();
          platform.current!.finish();
          await done;
        }
        expect(events, ['activated, 0 played', 'activated, 1 played']);
      },
    );

    test(
      'refused: the phrase is skipped and the next one still plays',
      () async {
        var allowed = false;
        final log = FakeAppLog();
        final player = JustAudioPhrasePlayer(
          localFile: (phrase) => '/phrases/${phrase.number}.wav',
          activateFocus: () async => allowed,
          log: log,
          releaseFocus: () async {},
        );
        await player
            .play(FixedPhrase.startTour)
            .timeout(const Duration(seconds: 1));
        expect(platform.plays, 0);
        expect(log.of('phrase_start'), isEmpty); // 沒念就不記成念過

        allowed = true;
        final next = player.play(FixedPhrase.hostUnreachable);
        await settleAudio();
        expect(platform.plays, 1);
        platform.current!.finish();
        await next.timeout(const Duration(seconds: 1));
      },
    );

    test(
      'granted after the phrase was cancelled: silent, and released',
      () async {
        final activation = Completer<bool>();
        var released = 0;
        final player = JustAudioPhrasePlayer(
          localFile: (phrase) => '/phrases/${phrase.number}.wav',
          activateFocus: () => activation.future,
          releaseFocus: () async => released++,
        );
        final done = player.play(FixedPhrase.startTour);
        await settleAudio();
        final stopped = player.stop();
        activation.complete(true);
        await stopped;
        await done.timeout(const Duration(seconds: 1));
        expect(platform.plays, 0);
        expect(released, 1);
      },
    );

    test('is released when the headphones go away halfway', () async {
      final deviceGone = StreamController<void>(sync: true);
      var released = 0;
      final player = JustAudioPhrasePlayer(
        localFile: (phrase) => '/phrases/${phrase.number}.wav',
        activateFocus: () async => true,
        releaseFocus: () async => released++,
        interruptions:
            AudioInterruptions(
              phoneSpeakersOnly: () async => true,
              confirmAfter: Duration.zero,
            )..listenTo(
              interruptions: const Stream.empty(),
              deviceGone: deviceGone.stream,
            ),
      );
      final done = player.play(FixedPhrase.startTour);
      await settleAudio();
      deviceGone.add(null);
      await done.timeout(const Duration(seconds: 1));
      expect(released, 1);
    });

    test('has been released by the time stop() returns', () async {
      var released = false;
      final player = JustAudioPhrasePlayer(
        localFile: (phrase) => '/phrases/${phrase.number}.wav',
        activateFocus: () async => true,
        releaseFocus: () async {
          await Future<void>.delayed(const Duration(milliseconds: 20));
          released = true;
        },
      );
      unawaited(player.play(FixedPhrase.startTour));
      await settleAudio();
      await player.stop();
      expect(released, isTrue);
    });

    test('stop() does not wait for a phrase asked for after it', () async {
      final player = JustAudioPhrasePlayer(
        localFile: (phrase) => '/phrases/${phrase.number}.wav',
        activateFocus: () async => true,
        releaseFocus: () async {},
      );
      unawaited(player.play(FixedPhrase.startTour));
      await settleAudio();
      final stopped = player.stop();
      final next = player.play(FixedPhrase.hostUnreachable);
      await stopped.timeout(const Duration(seconds: 1));
      await settleAudio();
      platform.current!.finish();
      await next.timeout(const Duration(seconds: 1));
    });

    test('is kept when an answer follows the phrase', () async {
      var released = 0;
      final player = JustAudioPhrasePlayer(
        localFile: (phrase) => '/phrases/${phrase.number}.wav',
        activateFocus: () async => true,
        releaseFocus: () async => released++,
      );
      final done = player.play(FixedPhrase.thinkingWeb, releaseFocus: false);
      await settleAudio();
      platform.current!.finish();
      await done;
      expect(released, 0);
    });

    test('granted while the headphones are in doubt: waits for them', () async {
      final activation = Completer<bool>();
      final deviceGone = StreamController<void>(sync: true);
      final phoneOnly = Completer<bool>();
      final player = JustAudioPhrasePlayer(
        localFile: (phrase) => '/phrases/${phrase.number}.wav',
        activateFocus: () => activation.future,
        releaseFocus: () async {},
        interruptions:
            AudioInterruptions(
              phoneSpeakersOnly: () => phoneOnly.future,
              confirmAfter: Duration.zero,
            )..listenTo(
              interruptions: const Stream.empty(),
              deviceGone: deviceGone.stream,
            ),
      );
      final done = player.play(FixedPhrase.startTour);
      await settleAudio();
      deviceGone.add(null);
      activation.complete(true);
      await settleAudio();
      expect(platform.plays, 0);

      phoneOnly.complete(false);
      await settleAudio();
      expect(platform.plays, 1);
      platform.current!.finish();
      await done.timeout(const Duration(seconds: 1));
    });
  });

  test('records when a phrase starts and ends', () async {
    final log = FakeAppLog();
    final player = JustAudioPhrasePlayer(
      localFile: (phrase) => '/phrases/${phrase.number}.wav',
      releaseFocus: () async {},
      log: log,
    );
    final done = player.play(FixedPhrase.startTour);
    await settleAudio();
    expect(log.of('phrase_start').single, {
      'number': FixedPhrase.startTour.number,
    });
    expect(log.of('phrase_end'), isEmpty);
    platform.current!.finish();
    await done;
    expect(log.of('phrase_end'), hasLength(1));
  });

  test('every phrase keeps the audio focus until it has been heard', () async {
    final events = <String>[];
    final player = JustAudioPhrasePlayer(
      localFile: (phrase) => '/phrases/${phrase.number}.wav',
      releaseFocus: () async => events.add('released'),
    );

    for (final phrase in [FixedPhrase.startTour, FixedPhrase.hostUnreachable]) {
      final done = player.play(phrase);
      await settleAudio();
      events.add('heard ${phrase.number}');
      platform.current!.finish();
      await done;
    }
    // 第二句以後也一樣：還在念就放掉 focus 的話，iOS 會把它掐斷
    expect(events, [
      'heard ${FixedPhrase.startTour.number}',
      'released',
      'heard ${FixedPhrase.hostUnreachable.number}',
      'released',
    ]);
  });

  test(
    'a phrase the system cuts off does not block the ones after it',
    () async {
      platform.duration = const Duration(milliseconds: 20);
      final player = JustAudioPhrasePlayer(
        localFile: (phrase) => '/phrases/${phrase.number}.wav',
        releaseFocus: () async {},
        grace: const Duration(milliseconds: 20),
      );
      final first = player.play(FixedPhrase.startTour);
      await settleAudio();
      platform.current!.finish();
      await first;

      // audio session 被別人停用時，原生端不會回報念完：這句永遠等不到 finish()
      await player
          .play(FixedPhrase.hostUnreachable)
          .timeout(const Duration(seconds: 3));

      final before = platform.plays;
      final next = player.play(FixedPhrase.startTour);
      await settleAudio();
      expect(platform.plays, before + 1);
      platform.current!.finish();
      await next.timeout(const Duration(seconds: 3));
    },
  );
}
