import 'dart:async';
import 'dart:io';
import 'dart:typed_data';

import 'package:buddy_tour/audio/audio_interruptions.dart';
import 'package:buddy_tour/audio/just_audio_narration_player.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:just_audio_platform_interface/just_audio_platform_interface.dart';

import '../support/fake_just_audio.dart';

const _soon = Duration(seconds: 3); // 沒有在這之內完成就是卡住了
const _short = Duration(milliseconds: 30);

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late FakeJustAudio platform;
  late AudioInterruptions interruptions;
  late int releases;
  late Future<bool> Function() activate;
  final wav = Uint8List.fromList([1, 2, 3]);

  setUp(() {
    platform = FakeJustAudio()..duration = const Duration(seconds: 30);
    JustAudioPlatform.instance = platform;
    interruptions = AudioInterruptions();
    releases = 0;
    activate = () async => true;
  });

  JustAudioNarrationPlayer makePlayer({
    Duration grace = const Duration(seconds: 5),
    Duration retryEvery = const Duration(minutes: 1),
    Duration loadTimeout = const Duration(seconds: 10),
  }) {
    final player = JustAudioNarrationPlayer(
      fileName: 'narration-player-test-$pid.wav',
      interruptions: interruptions,
      activateFocus: () => activate(),
      releaseFocus: () async => releases++,
      grace: grace,
      retryEvery: retryEvery,
      loadTimeout: loadTimeout,
    );
    addTearDown(player.dispose);
    return player;
  }

  /// 寫暫存檔是真的 I/O：等到原生端開始播。
  Future<void> untilPlaying() async {
    for (var i = 0; i < 200; i++) {
      if (platform.current?.playing ?? false) return;
      await Future<void>.delayed(const Duration(milliseconds: 5));
    }
    fail('沒有開始播');
  }

  test('completes when the audio has been heard to the end', () async {
    final player = makePlayer();
    final done = player.play(wav, title: 'A');
    await untilPlaying();
    platform.current!.finish();

    expect(await done.timeout(_soon), isTrue);
    expect(releases, 1);
  });

  group('interrupted by the system (a call, Siri)', () {
    test('goes on from the start of the sentence once it ends', () async {
      final player = makePlayer();
      final done = player.play(
        wav,
        title: 'A',
        start: const Duration(seconds: 12),
        unitStarts: [0, 10, 20],
      );
      await untilPlaying();
      interruptions.begin();
      await settleAudio();
      expect(platform.current!.playing, isFalse);

      interruptions.end();
      await untilPlaying();
      expect(platform.seeks.last, const Duration(seconds: 10));

      platform.current!.finish();
      expect(await done.timeout(_soon), isTrue);
    });

    test('a long call does not count as being stuck', () async {
      platform.duration = _short;
      final player = makePlayer(grace: _short * 10);
      var finished = false;
      final done = player.play(wav, title: 'A').whenComplete(() {
        finished = true;
      });
      await untilPlaying();
      interruptions.begin();
      await Future<void>.delayed(_short * 20);
      expect(finished, isFalse);

      interruptions.end();
      await untilPlaying();
      platform.current!.finish();
      expect(await done.timeout(_soon), isTrue);
    });

    test('tries again by itself when the end is never announced', () async {
      final player = makePlayer(retryEvery: _short * 10);
      final done = player.play(wav, title: 'A');
      await untilPlaying();
      interruptions.begin();
      await settleAudio();
      expect(platform.current!.playing, isFalse);

      await untilPlaying();
      expect(interruptions.interrupted, isFalse);
      platform.current!.finish();
      expect(await done.timeout(_soon), isTrue);
    });

    test('a call that outlasts the retries still ends in playing', () async {
      final player = makePlayer(retryEvery: _short);
      final done = player.play(wav, title: 'A');
      await untilPlaying();
      activate = () async => false; // 通話中啟用不了
      interruptions.begin();
      await Future<void>.delayed(_short * 8);

      activate = () async => true;
      interruptions.end();
      await untilPlaying();
      platform.current!.finish();
      expect(await done.timeout(_soon), isTrue);
    });

    test('waits when asked to play during the interruption', () async {
      final player = makePlayer();
      interruptions.begin();
      final done = player.play(wav, title: 'A');
      await Future<void>.delayed(const Duration(milliseconds: 100));
      expect(platform.plays, 0);

      interruptions.end();
      await untilPlaying();
      platform.current!.finish();
      expect(await done.timeout(_soon), isTrue);
    });

    test('stays paused afterwards when the user has paused', () async {
      final player = makePlayer();
      final done = player.play(wav, title: 'A');
      await untilPlaying();
      interruptions.begin();
      await player.pause();
      interruptions.end();
      await settleAudio();
      expect(platform.current!.playing, isFalse);

      await player.resume();
      await untilPlaying();
      platform.current!.finish();
      expect(await done.timeout(_soon), isTrue);
    });

    test('can be stopped while waiting', () async {
      final player = makePlayer();
      final done = player.play(wav, title: 'A');
      await untilPlaying();
      interruptions.begin();
      await player.stop();
      expect(await done.timeout(_soon), isFalse);

      final before = platform.plays;
      interruptions.end();
      await settleAudio();
      expect(platform.plays, before);
    });
  });

  group('never gets stuck', () {
    test('gives up on audio that does not end in time', () async {
      platform.duration = _short;
      final player = makePlayer(grace: _short);
      // 系統停掉了聲音、但沒有任何通知：永遠等不到播完
      expect(await player.play(wav, title: 'A').timeout(_soon), isFalse);

      final next = player.play(wav, title: 'B');
      await untilPlaying();
      platform.current!.finish();
      expect(await next.timeout(_soon), isTrue);
    });

    test('a pause by the user may last as long as it likes', () async {
      platform.duration = _short;
      final player = makePlayer(grace: _short * 10);
      var finished = false;
      final done = player.play(wav, title: 'A').whenComplete(() {
        finished = true;
      });
      await untilPlaying();
      await player.pause();
      await Future<void>.delayed(_short * 20);
      expect(finished, isFalse);

      await player.resume();
      await untilPlaying();
      platform.current!.finish();
      expect(await done.timeout(_soon), isTrue);
    });

    for (final (name, failure) in <(String, Future<bool> Function())>[
      ('is refused', () async => false),
      ('throws', () async => throw Exception('insufficient priority')),
    ]) {
      test('gives up when activating the audio session $name', () async {
        activate = failure;
        final player = makePlayer(retryEvery: _short);
        expect(await player.play(wav, title: 'A').timeout(_soon), isFalse);
        expect(platform.plays, 0);

        activate = () async => true;
        final next = player.play(wav, title: 'B');
        await untilPlaying();
        platform.current!.finish();
        expect(await next.timeout(_soon), isTrue);
      });
    }

    test('plays once the audio session can be activated again', () async {
      var attempts = 0;
      activate = () async => ++attempts > 1;
      final player = makePlayer(retryEvery: _short);
      final done = player.play(wav, title: 'A');
      await untilPlaying();
      platform.current!.finish();
      expect(await done.timeout(_soon), isTrue);
    });

    test('gives up on audio that never loads', () async {
      platform.loadGate = Completer<void>();
      final player = makePlayer(loadTimeout: _short);
      await expectLater(
        player.play(wav, title: 'A').timeout(_soon),
        throwsA(
          isA<TimeoutException>().having((e) => e.duration, 'limit', _short),
        ),
      );
    });
  });

  test('pausing with nothing playing leaves the audio focus alone', () async {
    // 可能正在錄音或播答案：不能把共用的 audio session 關掉
    await makePlayer().pause();

    expect(releases, 0);
  });
}
