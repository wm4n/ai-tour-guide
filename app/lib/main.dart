import 'dart:io';

import 'package:audio_service/audio_service.dart';
import 'package:audio_session/audio_session.dart';
// ignore: deprecated_member_use, 之後改用 material_ui（#72）
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:path_provider/path_provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'audio/audio_focus.dart';
import 'audio/audio_interruptions.dart';
import 'audio/audio_service_remote_controls.dart';
import 'audio/just_audio_narration_player.dart';
import 'audio/phrase_player.dart';
import 'diagnostics/app_log.dart';
import 'host/host_connection.dart';
import 'qa/compass_source.dart';
import 'qa/fixed_question_recognizer.dart';
import 'qa/photo_source.dart';
import 'qa/qa_controller.dart';
import 'stories/stories_controller.dart';
import 'tour/geolocator_location_source.dart';
import 'tour/stop_reminder.dart';
import 'tour/tour_controller.dart';
import 'ui/home_screen.dart';
import 'ui/panel_colors.dart';
import 'voice/phrase_store.dart';
import 'voice/voice_controller.dart';

/// 模擬器沒有麥克風：`--dart-define=FAKE_QUESTION=…` 讓按住說話固定「聽到」這句話。
const _fakeQuestion = String.fromEnvironment('FAKE_QUESTION');

/// 模擬器沒有相機與指南針：`--dart-define=FAKE_PHOTO=true` 讓拍照提問固定「拍到」一張小圖、朝向西方。
const _fakePhoto = bool.fromEnvironment('FAKE_PHOTO');

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  final prefs = await SharedPreferences.getInstance();
  final log = await _openLog(prefs);
  captureErrors(log);
  log.add('app_start');
  // 從主機下載的各聲音固定短句；放在文件目錄，連不上主機時也念得出來
  final documents = await getApplicationDocumentsDirectory();
  final phraseStore = FilePhraseStore(Directory('${documents.path}/phrases'));
  await configureAudioSession();
  if (Platform.isIOS) {
    watchAudioServices(AVAudioSession().mediaServicesWereResetStream, log);
  }
  final session = await AudioSession.instance;
  final interruptions = AudioInterruptions(log: log)
    ..listenTo(
      interruptions: session.interruptionEventStream,
      deviceGone: session.becomingNoisyEventStream,
    );
  final remote = await AudioService.init(
    builder: TourAudioHandler.new,
    config: const AudioServiceConfig(
      androidNotificationChannelId: 'buddy_tour.playback',
      androidNotificationChannelName: 'Buddy Tour',
    ),
  );
  runApp(
    ProviderScope(
      overrides: [
        sharedPreferencesProvider.overrideWithValue(prefs),
        appLogProvider.overrideWithValue(log),
        phraseStoreProvider.overrideWithValue(phraseStore),
        // 念的當下才查目前聲音（不 watch：試聽、切換時重建播放器會把正在念的短句切掉）
        phrasePlayerProvider.overrideWith((ref) {
          final player = JustAudioPhrasePlayer(
            localFile: (phrase) => phraseStore.pathFor(
              ref.read(voiceProvider).current?.key,
              phrase,
            ),
            log: log,
            interruptions: interruptions,
          );
          ref.onDispose(player.dispose);
          return player;
        }),
        audioInterruptionsProvider.overrideWithValue(interruptions),
        remoteControlsProvider.overrideWithValue(remote),
        stopReminderProvider.overrideWithValue(LocalNotificationReminder()),
        locationSourceProvider.overrideWithValue(GeolocatorLocationSource()),
        narrationPlayerProvider.overrideWith((ref) {
          final player = JustAudioNarrationPlayer(interruptions: interruptions);
          ref.onDispose(player.dispose);
          return player;
        }),
        // 答案各段另用一個播放器與暫存檔，不和主動介紹互相覆蓋
        answerPlayerProvider.overrideWith((ref) {
          final player = JustAudioNarrationPlayer(
            fileName: 'buddy_answer.wav',
            interruptions: interruptions,
          );
          ref.onDispose(player.dispose);
          return player;
        }),
        // 試聽另用一個播放器與暫存檔：被打斷的介紹才接得回去
        previewPlayerProvider.overrideWith((ref) {
          final player = JustAudioNarrationPlayer(
            fileName: 'buddy_preview.wav',
            interruptions: interruptions,
          );
          ref.onDispose(player.dispose);
          return player;
        }),
        storyPlayerProvider.overrideWith((ref) {
          final player = JustAudioNarrationPlayer(
            fileName: 'buddy_story.wav',
            interruptions: interruptions,
          );
          ref.onDispose(player.dispose);
          return player;
        }),
        if (_fakePhoto) ...[
          photoSourceProvider.overrideWithValue(FixedPhotoSource()),
          compassSourceProvider.overrideWithValue(FixedCompassSource(270)),
        ],
        if (_fakeQuestion.isNotEmpty)
          speechRecognizerProvider.overrideWithValue(
            FixedQuestionRecognizer(_fakeQuestion),
          ),
      ],
      child: const BuddyTourApp(),
    ),
  );
}

/// 診斷紀錄放在快取目錄：不會跟著 iCloud 或電腦備份離開手機。開不了就不記，App 照常啟動。
Future<AppLog> _openLog(SharedPreferences prefs) async {
  try {
    final caches = await getApplicationCacheDirectory();
    final store = createSettingsStore(prefs);
    return FileAppLog(
      Directory('${caches.path}/log'),
      secrets: () {
        final settings = store.load();
        return hostSecrets(url: settings.url, token: settings.token);
      },
    );
  } catch (error) {
    debugPrint('開不了診斷紀錄：$error');
    return const NoAppLog();
  }
}

class BuddyTourApp extends StatelessWidget {
  const BuddyTourApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'AI Buddy Tour',
      theme: ThemeData(colorSchemeSeed: PanelColors.accent, useMaterial3: true),
      home: const HomeScreen(),
    );
  }
}
