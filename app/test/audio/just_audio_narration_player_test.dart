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
  Completer<void>? releaseGate; // 讓測試卡住釋放 audio focus
  late Future<bool> Function() activate;
  final wav = Uint8List.fromList([1, 2, 3]);

  setUp(() {
    platform = FakeJustAudio()..duration = const Duration(seconds: 30);
    JustAudioPlatform.instance = platform;
    interruptions = AudioInterruptions();
    releases = 0;
    releaseGate = null;
    activate = () async => true;
  });

  JustAudioNarrationPlayer makePlayer({
    Duration grace = const Duration(seconds: 5),
    Duration retryEvery = const Duration(minutes: 1),
    Duration stepTimeout = const Duration(seconds: 10),
  }) {
    final player = JustAudioNarrationPlayer(
      fileName: 'narration-player-test-$pid.wav',
      interruptions: interruptions,
      activateFocus: () => activate(),
      releaseFocus: () async {
        releases++;
        await releaseGate?.future;
      },
      grace: grace,
      retryEvery: retryEvery,
      stepTimeout: stepTimeout,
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

    test('never speaks up by itself before the end is announced', () async {
      // 我們的 session 可以混音，通話中也可能啟用得了：啟用成功不代表通話結束
      final player = makePlayer(retryEvery: _short);
      final done = player.play(wav, title: 'A');
      await untilPlaying();
      final before = platform.plays;
      interruptions.begin();
      await Future<void>.delayed(_short * 10);
      expect(platform.plays, before);
      expect(platform.current!.playing, isFalse);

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

    test('the user continuing as it ends goes back only once', () async {
      final player = makePlayer();
      final done = player.play(wav, title: 'A', unitStarts: [0]);
      await untilPlaying();
      interruptions.begin();
      platform.seeks.clear();
      interruptions.end();
      await player.resume();
      await untilPlaying();
      await settleAudio();
      expect(platform.seeks, [Duration.zero]);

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

  group('while it is unclear whether the headphones are gone', () {
    late StreamController<void> deviceGone;
    late Completer<bool> phoneOnly;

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
    });

    test('holds its breath, then goes on when they are not', () async {
      final player = makePlayer();
      final done = player.play(wav, title: 'A');
      await untilPlaying();
      deviceGone.add(null);
      await settleAudio();
      expect(platform.current!.playing, isFalse);

      phoneOnly.complete(false);
      await untilPlaying();
      platform.current!.finish();
      expect(await done.timeout(_soon), isTrue);
    });

    test('nothing starts in the meantime', () async {
      final player = makePlayer();
      deviceGone.add(null);
      final done = player.play(wav, title: 'A');
      await Future<void>.delayed(const Duration(milliseconds: 100));
      expect(platform.plays, 0);

      phoneOnly.complete(false);
      await untilPlaying();
      platform.current!.finish();
      expect(await done.timeout(_soon), isTrue);
    });

    test('stays quiet when they are: whoever listens has paused it', () async {
      final player = makePlayer();
      interruptions.headphonesLost.listen((_) => player.pause());
      final done = player.play(wav, title: 'A');
      await untilPlaying();
      final before = platform.plays;
      deviceGone.add(null);
      phoneOnly.complete(true);
      await Future<void>.delayed(const Duration(milliseconds: 100));
      expect(platform.plays, before);

      await player.resume();
      await untilPlaying();
      platform.current!.finish();
      expect(await done.timeout(_soon), isTrue);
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
      ('never answers', () => Completer<bool>().future),
    ]) {
      test('gives up when activating the audio session $name', () async {
        activate = failure;
        final player = makePlayer(retryEvery: _short, stepTimeout: _short * 10);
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

    test('tries again when finding the sentence never finishes', () async {
      final player = makePlayer(retryEvery: _short, stepTimeout: _short * 10);
      final done = player.play(wav, title: 'A', unitStarts: [0]);
      await untilPlaying();
      interruptions.begin();
      platform.seekGate = Completer<void>();
      interruptions.end();
      await settleAudio();
      expect(platform.current!.playing, isFalse);

      platform.seekGate = null;
      await untilPlaying();
      platform.current!.finish();
      expect(await done.timeout(_soon), isTrue);
    });

    test('gives up when the starting point is never reached', () async {
      platform.seekGate = Completer<void>();
      final player = makePlayer(stepTimeout: _short * 10);
      await expectLater(
        player
            .play(wav, title: 'A', start: const Duration(seconds: 1))
            .timeout(_soon),
        throwsA(
          isA<TimeoutException>().having(
            (e) => e.duration,
            'limit',
            _short * 10,
          ),
        ),
      );
    });

    test('gives up on audio that never loads', () async {
      platform.loadGate = Completer<void>();
      final player = makePlayer(stepTimeout: _short * 10);
      await expectLater(
        player.play(wav, title: 'A').timeout(_soon),
        throwsA(
          isA<TimeoutException>().having(
            (e) => e.duration,
            'limit',
            _short * 10,
          ),
        ),
      );

      platform.loadGate = null;
      final next = player.play(wav, title: 'B');
      await untilPlaying();
      platform.current!.finish();
      expect(await next.timeout(_soon), isTrue);
    });
  });

  test('continuing right after pausing keeps the audio focus', () async {
    final player = makePlayer();
    final done = player.play(wav, title: 'A');
    await untilPlaying();
    final pausing = player.pause();
    await player.resume();
    await pausing;
    await untilPlaying();
    expect(releases, 0);

    platform.current!.finish();
    expect(await done.timeout(_soon), isTrue);
  });

  test('continuing waits until the audio focus has been released', () async {
    var activations = 0;
    activate = () async {
      activations++;
      return true;
    };
    final player = makePlayer();
    final done = player.play(wav, title: 'A');
    await untilPlaying();
    releaseGate = Completer<void>();
    final pausing = player.pause();
    await settleAudio();
    await player.resume();
    await settleAudio();
    // 還在釋放就啟用的話，釋放晚一步完成會把接下來的聲音掐掉
    expect(activations, 1);

    releaseGate!.complete();
    await pausing;
    await untilPlaying();
    expect(activations, 2);
    platform.current!.finish();
    expect(await done.timeout(_soon), isTrue);
  });

  test('pausing with nothing playing leaves the audio focus alone', () async {
    // 可能正在錄音或播答案：不能把共用的 audio session 關掉
    await makePlayer().pause();

    expect(releases, 0);
  });

  test(
    'before the file is loaded, the position is where it will start',
    () async {
      final player = makePlayer();
      final first = player.play(
        wav,
        title: 'A',
        start: const Duration(seconds: 9),
      );
      await untilPlaying();
      await player.stop();
      await first;

      final second = player.play(wav, title: 'B'); // 還在寫檔、載入
      expect(player.position, Duration.zero); // 不是 A 停下來的地方
      await player.stop();
      await second;
    },
  );
}
