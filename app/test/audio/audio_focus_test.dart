import 'dart:async';

import 'package:audio_session/audio_session.dart';
import 'package:buddy_tour/audio/audio_focus.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import '../support/fake_just_audio.dart';
import '../tour/fakes.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const channel = MethodChannel('com.ryanheise.audio_session');
  final messenger =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  late List<AudioSessionConfiguration> configured;

  setUp(() {
    configured = [];
    messenger.setMockMethodCallHandler(channel, (call) async {
      if (call.method == 'setConfiguration') {
        final data = (call.arguments as List).single as Map;
        configured.add(
          AudioSessionConfiguration.fromJson(data.cast<String, dynamic>()),
        );
      }
      return null;
    });
  });

  tearDown(() => messenger.setMockMethodCallHandler(channel, null));

  // iOS 的聲音服務重啟後，類別會掉回「鎖螢幕就靜音」的預設值（#116）
  test('every activation asks again to keep playing when locked', () async {
    await configureAudioSession();
    configured.clear();

    expect(await activateAudioFocus(), isTrue);
    expect(await activateAudioFocus(), isTrue);

    expect(configured, hasLength(2));
    for (final configuration in configured) {
      expect(
        configuration.avAudioSessionCategory,
        AVAudioSessionCategory.playback,
      );
      expect(
        configuration.avAudioSessionCategoryOptions,
        AVAudioSessionCategoryOptions.duckOthers,
      );
      expect(configuration.avAudioSessionMode, AVAudioSessionMode.spokenAudio);
    }
  });

  test('gives up when the system never answers', () async {
    await configureAudioSession();
    messenger.setMockMethodCallHandler(
      channel,
      (_) => Completer<Object?>().future,
    );
    final active = await activateAudioFocus(
      timeout: const Duration(milliseconds: 20),
    ).timeout(const Duration(seconds: 1), onTimeout: () => true);
    expect(active, isFalse);
  });

  test('sets the session up again after the audio services restart', () async {
    final resets = StreamController<void>();
    final log = FakeAppLog();
    final watching = watchAudioServices(resets.stream, log);
    addTearDown(watching.cancel);
    await settleAudio();
    expect(configured, isEmpty);

    resets.add(null);
    await settleAudio();

    expect(
      configured.single.avAudioSessionCategory,
      AVAudioSessionCategory.playback,
    );
    expect(log.of('audio_services_reset'), hasLength(1));
  });
}
