import 'dart:async';

import 'package:audio_session/audio_session.dart';
import 'package:buddy_tour/audio/audio_interruptions.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('losing the headphones means only the phone itself is left', () {
    expect(onlyPhoneSpeakers([AVAudioSessionPort.builtInSpeaker]), isTrue);
    expect(onlyPhoneSpeakers([AVAudioSessionPort.builtInReceiver]), isTrue);
    expect(onlyPhoneSpeakers([]), isTrue);
  });

  test('switching the same headphones to another profile is not a loss', () {
    // 按住說話時 AirPods 會從 A2DP 切成通話用的 HFP
    for (final type in [
      AVAudioSessionPort.bluetoothHfp,
      AVAudioSessionPort.bluetoothA2dp,
      AVAudioSessionPort.carAudio,
    ]) {
      expect(onlyPhoneSpeakers([type]), isFalse, reason: type.name);
    }
  });

  test('repeated begin and end are announced once', () {
    final interruptions = AudioInterruptions();
    final changes = <bool>[];
    interruptions.changes.listen(changes.add);
    interruptions
      ..end()
      ..begin()
      ..begin()
      ..end()
      ..end();

    expect(changes, [true, false]);
  });

  group('listening to the system', () {
    late StreamController<AudioInterruptionEvent> system;
    late StreamController<void> noisy;
    late List<bool> phoneOnly; // 每次取樣依序回答；剩最後一個時一直回它
    late int samples;
    late AudioInterruptions interruptions;
    late List<String> events;

    setUp(() {
      system = StreamController(sync: true);
      noisy = StreamController(sync: true);
      phoneOnly = [true];
      samples = 0;
      events = [];
      interruptions = AudioInterruptions(
        phoneSpeakersOnly: () async {
          samples++;
          return phoneOnly.length > 1 ? phoneOnly.removeAt(0) : phoneOnly.first;
        },
        confirmAfter: const Duration(milliseconds: 50),
      )..listenTo(interruptions: system.stream, deviceGone: noisy.stream);
      interruptions.headphonesLost.listen((_) => events.add('lost'));
      interruptions.routeChecks.listen(
        (checking) => events.add(checking ? 'checking' : 'checked'),
      );
    });

    Future<void> confirmed() =>
        Future<void>.delayed(const Duration(milliseconds: 250));

    test('a call begins and ends an interruption, ducking does not', () {
      system.add(AudioInterruptionEvent(true, AudioInterruptionType.duck));
      expect(interruptions.interrupted, isFalse);
      system.add(AudioInterruptionEvent(true, AudioInterruptionType.unknown));
      expect(interruptions.interrupted, isTrue);
      system.add(AudioInterruptionEvent(false, AudioInterruptionType.unknown));
      expect(interruptions.interrupted, isFalse);
    });

    test('headphones that are gone are confirmed before saying so', () async {
      noisy.add(null);
      expect(events, ['checking']); // 馬上先停住，不等確認
      expect(interruptions.checkingRoute, isTrue);
      await confirmed();

      expect(samples, 2);
      expect(events, ['checking', 'lost', 'checked']);
      expect(interruptions.checkingRoute, isFalse);
    });

    test('headphones still in use are no loss', () async {
      phoneOnly = [false];
      noisy.add(null);
      await confirmed();

      expect(events, ['checking', 'checked']);
    });

    test(
      'a moment on the speaker while switching profile is no loss',
      () async {
        phoneOnly = [true, false];
        noisy.add(null);
        await confirmed();

        expect(events, ['checking', 'checked']);
      },
    );

    test('not being able to tell counts as lost', () async {
      final unknown =
          AudioInterruptions(
            phoneSpeakersOnly: () async => throw Exception('no route'),
            confirmAfter: Duration.zero,
          )..listenTo(
            interruptions: const Stream.empty(),
            deviceGone: Stream.value(null),
          );
      var lost = 0;
      unknown.headphonesLost.listen((_) => lost++);
      await confirmed();

      expect(lost, 1);
    });

    test('several events in a row are decided once', () async {
      noisy
        ..add(null)
        ..add(null);
      await confirmed();

      expect(events, ['checking', 'lost', 'checked']);
    });
  });
}
