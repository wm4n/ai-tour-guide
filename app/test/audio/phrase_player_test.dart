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
