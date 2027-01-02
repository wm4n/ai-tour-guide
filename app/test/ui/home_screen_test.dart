import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:buddy_tour/audio/audio_interruptions.dart';
import 'package:buddy_tour/audio/fixed_phrase.dart';
import 'package:buddy_tour/audio/phrase_player.dart';
import 'package:buddy_tour/qa/photo_source.dart';
import 'package:buddy_tour/qa/qa_api.dart';
import 'package:buddy_tour/qa/qa_controller.dart';
import 'package:buddy_tour/qa/recommended_places.dart';
import 'package:buddy_tour/tour/location_permission.dart';
import 'package:buddy_tour/tour/location_source.dart';
import 'package:buddy_tour/tour/playback_policy.dart';
import 'package:buddy_tour/tour/tour_controller.dart';
import 'package:buddy_tour/tour/trip_store.dart';
import 'package:buddy_tour/tour/tour_api.dart';
import 'package:buddy_tour/tour/traveler_state.dart';
import 'package:buddy_tour/diagnostics/app_log.dart';
import 'package:buddy_tour/diagnostics/log_section.dart';
import 'package:buddy_tour/host/host_client.dart';
import 'package:buddy_tour/host/host_connection.dart';
import 'package:buddy_tour/host/host_settings.dart';
import 'package:buddy_tour/ui/companion/character.dart';
import 'package:buddy_tour/ui/companion/companion_mood.dart';
import 'package:buddy_tour/ui/companion/companion_portrait.dart';
import 'package:buddy_tour/ui/companion/companion_view.dart';
import 'package:buddy_tour/ui/home_screen.dart';
import 'package:buddy_tour/ui/places_card.dart';
import 'package:buddy_tour/ui/theme.dart';
import 'package:buddy_tour/usage/claude_api.dart';
import 'package:buddy_tour/usage/claude_controller.dart';
import 'package:buddy_tour/stories/stories_controller.dart';
import 'package:buddy_tour/stories/story_api.dart';
import 'package:buddy_tour/ui/stories_screen.dart';
import 'package:buddy_tour/voice/phrase_store.dart';
import 'package:buddy_tour/voice/voice_api.dart';
import 'package:buddy_tour/voice/voice_controller.dart';
// ignore: deprecated_member_use, 之後改用 material_ui（#72）
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../qa/fakes.dart';
import '../stories/fakes.dart';
import '../tour/fakes.dart';
import '../usage/fakes.dart';
import '../voice/fakes.dart';

class _FixedClient implements HostClient {
  _FixedClient(this.status);
  final ConnectionStatus status;
  @override
  Future<ConnectionStatus> check(HostSettings settings) async => status;
}

late FakePhrases phrases;
late FakeTourApi api;
late FakeRemote remote;
late FakeQaApi qaApi;
late FakeRecognizer recognizer;
late FakePlayer answerPlayer;
late FakePhotoSource photoSource;
late FakeCompass compass;
late FakeLocation location;
late FakeVoiceApi voiceApi;
late FakePlayer previewPlayer;
late FakePlayer storyPlayer;
late FakeStoryApi storyApi;
late FakePhraseStore phraseStore;
late FakeClaudeApi claudeApi;
late FakeAppLog log;
late AudioInterruptions interruptions;
late List<List<File>> shared;
Object? shareError;
late List<Uri> opened;
Object? openError;

Future<void> pumpHome(
  WidgetTester tester,
  ConnectionStatus status, {
  bool configured = true,
  Map<String, Object> stored = const {},
  List<Story> stories = const [],
  ClaudeLimits claude = const ClaudeLimits(
    perTrip: 40,
    total: 200,
    totalUsed: 100,
  ),
}) async {
  SharedPreferences.setMockInitialValues({
    if (configured) 'host.url': 'http://h:1',
    ...stored,
  });
  final prefs = await SharedPreferences.getInstance();
  phrases = FakePhrases();
  api = FakeTourApi();
  remote = FakeRemote();
  qaApi = FakeQaApi();
  recognizer = FakeRecognizer();
  answerPlayer = FakePlayer();
  photoSource = FakePhotoSource();
  compass = FakeCompass();
  location = FakeLocation();
  voiceApi = FakeVoiceApi();
  previewPlayer = FakePlayer();
  storyPlayer = FakePlayer();
  storyApi = FakeStoryApi()..stories = stories;
  phraseStore = FakePhraseStore();
  claudeApi = FakeClaudeApi()..limits = claude;
  log = FakeAppLog();
  interruptions = AudioInterruptions();
  shared = [];
  shareError = null;
  opened = [];
  openError = null;
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        sharedPreferencesProvider.overrideWithValue(prefs),
        phrasePlayerProvider.overrideWithValue(phrases),
        tourApiProvider.overrideWithValue(api),
        locationSourceProvider.overrideWithValue(location),
        narrationPlayerProvider.overrideWithValue(FakePlayer()),
        remoteControlsProvider.overrideWithValue(remote),
        tourTickIntervalProvider.overrideWithValue(const Duration(hours: 1)),
        hostClientProvider.overrideWithValue(_FixedClient(status)),
        pollIntervalProvider.overrideWithValue(const Duration(hours: 1)),
        qaApiProvider.overrideWithValue(qaApi),
        photoSourceProvider.overrideWithValue(photoSource),
        compassSourceProvider.overrideWithValue(compass),
        speechRecognizerProvider.overrideWithValue(recognizer),
        answerPlayerProvider.overrideWithValue(answerPlayer),
        qaPollIntervalProvider.overrideWithValue(const Duration(seconds: 1)),
        voiceApiProvider.overrideWithValue(voiceApi),
        previewPlayerProvider.overrideWithValue(previewPlayer),
        storyApiProvider.overrideWithValue(storyApi),
        storyPlayerProvider.overrideWithValue(storyPlayer),
        phraseStoreProvider.overrideWithValue(phraseStore),
        claudeApiProvider.overrideWithValue(claudeApi),
        appLogProvider.overrideWithValue(log),
        audioInterruptionsProvider.overrideWithValue(interruptions),
        openLinkProvider.overrideWithValue((link) async {
          if (openError != null) throw openError!;
          opened.add(link);
          return true;
        }),
        shareFilesProvider.overrideWithValue((files, {origin}) async {
          if (shareError != null) throw shareError!;
          shared.add(files);
        }),
      ],
      child: MaterialApp(
        // 張望與說話的動畫不會停，pumpAndSettle 會等不完
        builder: (context, child) => MediaQuery(
          data: MediaQuery.of(context).copyWith(disableAnimations: true),
          child: child!,
        ),
        theme: buddyTheme,
        home: const HomeScreen(),
      ),
    ),
  );
  await tester.pump();
  await tester.pump();
}

void main() {
  group('a tour that was still open when the app was closed', () {
    void lifecycle(WidgetTester tester, List<AppLifecycleState> states) {
      for (final state in states) {
        tester.binding.handleAppLifecycleStateChanged(state);
      }
    }

    Map<String, Object> openTrip() => {
      TripStore.aliveAtKey: DateTime.now()
          .subtract(const Duration(minutes: 10))
          .millisecondsSinceEpoch,
      TripStore.speakerKey: true,
    };

    testWidgets('goes on when the user opens the app', (tester) async {
      lifecycle(tester, [AppLifecycleState.resumed]);
      await pumpHome(tester, ConnectionStatus.unreachable, stored: openTrip());
      await tester.pumpAndSettle();

      expect(find.byKey(const Key('tour-resumed')), findsOneWidget);
      expect(find.text('結束'), findsOneWidget);
      expect(phrases.played, isEmpty);
    });

    testWidgets('waits until the app really is in front', (tester) async {
      lifecycle(tester, [AppLifecycleState.inactive]);
      await pumpHome(tester, ConnectionStatus.connected, stored: openTrip());
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('tour-resumed')), findsNothing);

      lifecycle(tester, [AppLifecycleState.resumed]);
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('tour-resumed')), findsOneWidget);
    });

    testWidgets('an end that never arrived is sent once connected', (
      tester,
    ) async {
      await pumpHome(
        tester,
        ConnectionStatus.connected,
        stored: {
          TripStore.endPendingKey: DateTime.now().millisecondsSinceEpoch,
        },
      );
      await tester.pumpAndSettle();

      expect(api.calls, ['end']);
    });
  });

  group('the places just recommended', () {
    String saved({String? url}) => jsonEncode(
      RecommendedPlaces(
        texts: ['先去巷口麵店吃乾麵。' * 12],
        places: [
          AnswerPlace(name: '巷口麵店', url: url ?? 'https://x/1', minutes: 5),
          const AnswerPlace(name: '河邊咖啡', url: 'https://x/2', told: false),
        ],
      ).toJson(),
    );

    for (final active in [true, false]) {
      testWidgets('are listed with their source (touring: $active)', (
        tester,
      ) async {
        tester.view.physicalSize = const Size(375, 667);
        tester.view.devicePixelRatio = 1;
        addTearDown(tester.view.reset);
        await pumpHome(
          tester,
          ConnectionStatus.connected,
          stored: {RecommendedPlacesController.key: saved()},
        );
        if (active) {
          await tester.tap(find.byKey(const Key('tour-toggle')));
          await tester.pumpAndSettle();
          // 不擋住按住說話
          expect(find.text('按住說話').hitTestable(), findsOneWidget);
        }

        expect(find.text('走路約 5 分鐘'), findsOneWidget);
        expect(find.text('也查到'), findsOneWidget);
        expect(find.textContaining('先去巷口麵店吃乾麵。'), findsOneWidget);
        expect(find.text('Google Maps'), findsOneWidget);

        await tester.tap(find.text('巷口麵店'));
        await tester.pumpAndSettle();
        expect(opened, [Uri.parse('https://x/1')]);

        await tester.tap(find.byKey(const Key('places-dismiss')));
        await tester.pumpAndSettle();
        expect(find.byKey(const Key('places-card')), findsNothing);
        expect(tester.takeException(), isNull);
      });
    }

    testWidgets('stay put when a reminder comes and goes', (tester) async {
      await pumpHome(
        tester,
        ConnectionStatus.connected,
        stored: {RecommendedPlacesController.key: saved()},
      );
      location.first = RawFix(placeLat, placeLon, accuracy: 3000);
      await tester.tap(find.byKey(const Key('tour-toggle')));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('location-poor')), findsOneWidget);
      final before = tester.getCenter(find.text('巷口麵店'));

      location.controller.add(farFix());
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('location-poor')), findsNothing);
      expect(tester.getCenter(find.text('巷口麵店')), before);
    });

    testWidgets('always show their source, at the size Google allows', (
      tester,
    ) async {
      tester.view.physicalSize = const Size(320, 568);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      tester.platformDispatcher.textScaleFactorTestValue = 2;
      addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
      await pumpHome(
        tester,
        ConnectionStatus.connected,
        stored: {RecommendedPlacesController.key: saved()},
      );
      await tester.tap(find.byKey(const Key('tour-toggle')));
      await tester.pumpAndSettle();

      final source = find.byKey(const Key('google-maps'));
      expect(source.hitTestable(), findsOneWidget); // 不必捲動
      final text = tester.widget<Text>(source);
      expect(text.textScaler!.scale(text.style!.fontSize!), closeTo(16, 0.01));
    });

    testWidgets('fit with the largest text and a reminder', (tester) async {
      tester.view.physicalSize = const Size(320, 568);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      tester.platformDispatcher.textScaleFactorTestValue = 3.1;
      addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
      await pumpHome(
        tester,
        ConnectionStatus.connected,
        stored: {RecommendedPlacesController.key: saved()},
      );
      location.first = RawFix(placeLat, placeLon, accuracy: 3000);
      await tester.tap(find.byKey(const Key('tour-toggle')));
      await tester.pumpAndSettle();

      expect(find.byKey(const Key('location-poor')), findsOneWidget);
      expect(tester.takeException(), isNull);
    });

    testWidgets('say so when Google Maps does not open', (tester) async {
      await pumpHome(
        tester,
        ConnectionStatus.connected,
        stored: {RecommendedPlacesController.key: saved()},
      );
      openError = Exception('no');
      await tester.tap(find.text('巷口麵店'));
      await tester.pumpAndSettle();

      expect(find.textContaining('打不開 Google 地圖'), findsOneWidget);
    });
  });

  testWidgets('the settings say where the places come from', (tester) async {
    await pumpHome(tester, ConnectionStatus.connected);
    await tester.tap(find.byKey(const Key('open-settings')));
    await tester.pumpAndSettle();

    expect(find.textContaining('Google Maps'), findsOneWidget);
    expect(find.textContaining('OpenStreetMap'), findsOneWidget);
  });

  testWidgets('says when the position is too rough to use', (tester) async {
    await pumpHome(tester, ConnectionStatus.connected);
    location.first = RawFix(placeLat, placeLon, accuracy: 3000);
    await tester.tap(find.byKey(const Key('tour-toggle')));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('location-poor')), findsOneWidget);

    location.controller.add(farFix());
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('location-poor')), findsNothing);
  });

  testWidgets('shows 主機已連線 and enables 出發 when connected', (tester) async {
    await pumpHome(tester, ConnectionStatus.connected);

    expect(find.text('主機已連線'), findsOneWidget);
    final button = tester.widget<TextButton>(
      find.byKey(const Key('tour-toggle')),
    );
    expect(button.onPressed, isNotNull);
  });

  testWidgets('shows 主機未連線 and disables 出發 when unreachable', (tester) async {
    await pumpHome(tester, ConnectionStatus.unreachable);

    expect(find.text('主機未連線'), findsOneWidget);
    final button = tester.widget<TextButton>(
      find.byKey(const Key('tour-toggle')),
    );
    expect(button.onPressed, isNull);
  });

  testWidgets('unauthorized has its own wording', (tester) async {
    await pumpHome(tester, ConnectionStatus.unauthorized);

    expect(find.text('主機未連線：token 不正確'), findsOneWidget);
  });

  testWidgets('not configured asks for a host address', (tester) async {
    await pumpHome(tester, ConnectionStatus.connected, configured: false);

    expect(find.text('尚未設定主機位址'), findsOneWidget);
  });

  testWidgets('records the connection and going to the background', (
    tester,
  ) async {
    await pumpHome(tester, ConnectionStatus.connected);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);

    expect(log.of('connection').last, {'status': 'connected'});
    expect(log.of('lifecycle').map((e) => e['state']), ['inactive', 'resumed']);
  });

  testWidgets('出發 toggles to 結束 and back', (tester) async {
    await pumpHome(tester, ConnectionStatus.connected);

    expect(find.text('出發'), findsOneWidget);
    await tester.tap(find.byKey(const Key('tour-toggle')));
    await tester.pumpAndSettle();
    expect(find.text('結束'), findsOneWidget);

    await tester.tap(find.byKey(const Key('tour-toggle')));
    await tester.pumpAndSettle();
    expect(find.text('出發'), findsOneWidget);
  });

  testWidgets('connecting to the host follows its current voice', (
    tester,
  ) async {
    await pumpHome(tester, ConnectionStatus.connected);

    expect(voiceApi.lists, 1);
    expect(await phraseStore.has('F2@1.2'), isTrue);
  });

  testWidgets('not reaching the host does not ask for its voices', (
    tester,
  ) async {
    await pumpHome(tester, ConnectionStatus.unreachable);

    expect(voiceApi.lists, 0);
  });

  group('settings page', () {
    Future<void> openSettings(WidgetTester tester) async {
      await tester.tap(find.byKey(const Key('open-settings')));
      await tester.pumpAndSettle();
    }

    Finder tile(String name) => find.byKey(Key('voice-$name'));

    Finder inTile(String name, Finder finder) =>
        find.descendant(of: tile(name), matching: finder);

    /// 打勾與轉圈疊在卡片上面。
    Finder onCard(String name, Finder finder) => find.descendant(
      of: find.ancestor(of: tile(name), matching: find.byType(Stack)).first,
      matching: finder,
    );

    bool ticked(String name) =>
        onCard(name, find.byIcon(Icons.check_circle)).evaluate().isNotEmpty;

    testWidgets('saves url and token', (tester) async {
      await pumpHome(tester, ConnectionStatus.connected, configured: false);
      await openSettings(tester);

      await tester.enterText(
        find.byKey(const Key('setting-url')),
        'http://100.64.0.1:8765',
      );
      await tester.enterText(find.byKey(const Key('setting-token')), 'tok');
      await tester.ensureVisible(find.byKey(const Key('setting-save')));
      await tester.tap(find.byKey(const Key('setting-save')));
      await tester.pumpAndSettle();

      final prefs = await SharedPreferences.getInstance();
      expect(prefs.getString('host.url'), 'http://100.64.0.1:8765');
      expect(prefs.getString('host.token'), 'tok');
      // 開頁讀一次；換了主機再讀一次；連上新主機時又跟上一次主機的目前聲音
      expect(voiceApi.lists, 3);

      await tester.pageBack();
      await tester.pumpAndSettle();
      expect(find.text('主機已連線'), findsOneWidget);
    });

    testWidgets('is a full page with a voice and a host section', (
      tester,
    ) async {
      await pumpHome(tester, ConnectionStatus.connected);
      await openSettings(tester);

      expect(find.byType(AlertDialog), findsNothing);
      expect(find.text('誰陪你走'), findsOneWidget);
      expect(find.text('Claude 次數'), findsOneWidget);
      expect(find.text('家裡的主機'), findsOneWidget);
      expect(
        tester
            .widget<TextField>(find.byKey(const Key('setting-url')))
            .controller!
            .text,
        'http://h:1',
      );
    });

    testWidgets('lists the host\'s voices with the current one ticked', (
      tester,
    ) async {
      await pumpHome(tester, ConnectionStatus.connected);
      await openSettings(tester);

      expect(inTile('F2', find.text('示範女聲')), findsOneWidget);
      expect(inTile('F2', find.text('女聲・溫暖')), findsOneWidget);
      expect(
        tester
            .widget<CompanionPortrait>(
              inTile('F2', find.byType(CompanionPortrait)),
            )
            .character,
        CompanionCharacter.curls,
      );
      expect(ticked('F2'), isTrue);
      expect(inTile('M1', find.text('示範男聲')), findsOneWidget);
      expect(ticked('M1'), isFalse);
      expect(find.byKey(const Key('voice-current-not-ready')), findsNothing);
    });

    testWidgets(
      'a voice without phrases is greyed out and cannot be previewed',
      (tester) async {
        await pumpHome(tester, ConnectionStatus.connected);
        voiceApi.catalog = VoiceCatalog(
          current: 'F2',
          voices: [voice('F2'), voice('M1', phrasesReady: false)],
        );
        await openSettings(tester);

        expect(tester.widget<InkWell>(tile('M1')).onTap, isNull);
        expect(inTile('M1', find.text('短句尚未準備')), findsOneWidget);
        expect(
          tester
              .widget<IconButton>(find.byKey(const Key('voice-preview-M1')))
              .onPressed,
          isNull,
        );
      },
    );

    testWidgets('warns when the current voice has no phrases yet', (
      tester,
    ) async {
      await pumpHome(tester, ConnectionStatus.connected);
      voiceApi.catalog = VoiceCatalog(
        current: 'M1',
        voices: [voice('F2'), voice('M1', phrasesReady: false)],
      );
      await openSettings(tester);

      expect(find.byKey(const Key('voice-current-not-ready')), findsOneWidget);
    });

    testWidgets('warns when the current voice is missing from the list', (
      tester,
    ) async {
      await pumpHome(tester, ConnectionStatus.connected);
      voiceApi.catalog = VoiceCatalog(current: 'X9', voices: [voice('M1')]);
      await openSettings(tester);

      expect(find.byKey(const Key('voice-current-missing')), findsOneWidget);
      expect(find.byIcon(Icons.check_circle), findsNothing);
    });

    testWidgets('offline it shows only the current voice', (tester) async {
      await pumpHome(tester, ConnectionStatus.connected);
      await openSettings(tester); // 先連上一次，記住目前的聲音
      await tester.pageBack();
      await tester.pumpAndSettle();
      voiceApi.listError = TourApiException('unreachable');

      await openSettings(tester);

      expect(find.byKey(const Key('voices-offline')), findsOneWidget);
      expect(inTile('F2', find.text('示範女聲')), findsOneWidget);
      expect(tile('M1'), findsNothing);
      expect(find.byKey(const Key('voice-preview-F2')), findsNothing);
    });

    testWidgets('offline without ever reaching the host says so', (
      tester,
    ) async {
      await pumpHome(tester, ConnectionStatus.unreachable);
      voiceApi.listError = TourApiException('unreachable');
      await openSettings(tester);

      expect(find.byKey(const Key('voices-offline')), findsOneWidget);
      expect(find.text('連不上主機，還不知道現在是誰陪你走'), findsOneWidget);
    });

    group('Claude limits', () {
      const key = Key.new;
      Text text(WidgetTester tester, String id) =>
          tester.widget<Text>(find.byKey(key(id)));

      Future<void> tap(WidgetTester tester, String id) async {
        await tester.ensureVisible(find.byKey(key(id)));
        await tester.tap(find.byKey(key(id)));
        await tester.pump();
      }

      testWidgets('shows what is left and sends the last number', (
        tester,
      ) async {
        await pumpHome(tester, ConnectionStatus.connected);
        await openSettings(tester);
        expect(text(tester, 'claude-left').data, '總共還可以用 100 次');
        expect(text(tester, 'claude-total').data, '200');

        await tap(tester, 'claude-total-up');
        await tap(tester, 'claude-total-up');
        await tap(tester, 'claude-trip-down');

        expect(text(tester, 'claude-left').data, '總共還可以用 120 次');
        expect(claudeApi.changes, isEmpty);
        await tester.pump(ClaudeController.sendAfter);
        await tester.pumpAndSettle();
        expect(claudeApi.changes, [(35, 220)]);
      });

      testWidgets('the buttons stay put whatever there is to say', (
        tester,
      ) async {
        await pumpHome(
          tester,
          ConnectionStatus.connected,
          claude: const ClaudeLimits(perTrip: 40, total: 160, totalUsed: 166),
        );
        await openSettings(tester);
        await tester.ensureVisible(find.byKey(key('claude-total-up')));
        await tester.pumpAndSettle();
        final up = find.byKey(key('claude-total-up'));
        final place = tester.getCenter(up);

        for (var i = 0; i < 6; i++) {
          await tester.tapAt(place); // 用完了 → 不夠 → 夠
          await tester.pump();
          expect(tester.getCenter(up), place);
        }
        claudeApi.changeError = TourApiException('no', statusCode: 500);
        await tester.pump(ClaudeController.sendAfter);
        await tester.pumpAndSettle();

        expect(find.byKey(key('claude-failure')), findsOneWidget);
        expect(tester.getCenter(up), place);
      });

      testWidgets('leaving the app right after a tap still sends it', (
        tester,
      ) async {
        await pumpHome(tester, ConnectionStatus.connected);
        await openSettings(tester);
        await tap(tester, 'claude-total-up');

        tester.binding.handleAppLifecycleStateChanged(
          AppLifecycleState.inactive,
        );
        await tester.pump();

        expect(claudeApi.changes, [(null, 210)]);
        tester.binding.handleAppLifecycleStateChanged(
          AppLifecycleState.resumed,
        );
        await tester.pumpAndSettle();
      });

      testWidgets('explains when it is used up or may not be enough', (
        tester,
      ) async {
        for (final (limits, left, hint) in [
          (
            const ClaudeLimits(perTrip: 40, total: 200, totalUsed: 170),
            '總共還可以用 30 次',
            '一趟最多 40 次，可能不夠走完。',
          ),
          (
            const ClaudeLimits(perTrip: 40, total: 160, totalUsed: 166),
            '用完了',
            '已經準備好的會播完，之後不再準備，也不能問。調高就可以繼續。',
          ),
          (
            const ClaudeLimits(
              perTrip: 40,
              tripUsed: 38,
              total: 300,
              totalUsed: 166,
            ),
            '這一趟還可以用 2 次',
            null,
          ),
          (
            const ClaudeLimits(
              perTrip: 40,
              tripUsed: 10,
              total: 180,
              totalUsed: 166,
            ),
            '總共還可以用 14 次',
            '總共剩下的比這一趟的少，可能不夠走完。',
          ),
        ]) {
          await tester.pumpWidget(const SizedBox());
          await pumpHome(tester, ConnectionStatus.connected, claude: limits);
          await openSettings(tester);

          expect(text(tester, 'claude-left').data, left);
          expect(
            find.byKey(key('claude-hint')),
            hint == null ? findsNothing : findsOneWidget,
          );
          if (hint != null) expect(find.text(hint), findsOneWidget);
        }
      });

      testWidgets('without the host there is nothing to press', (tester) async {
        await pumpHome(tester, ConnectionStatus.unreachable);
        claudeApi.readError = TourApiException('unreachable');
        await openSettings(tester);

        expect(find.byKey(key('claude-unavailable')), findsOneWidget);
        expect(find.byKey(key('claude-total-up')), findsNothing);
      });

      testWidgets('without an address it does not wait forever', (
        tester,
      ) async {
        await pumpHome(
          tester,
          ConnectionStatus.notConfigured,
          configured: false,
        );
        await openSettings(tester);

        expect(
          find.descendant(
            of: find.byKey(key('claude-unavailable')),
            matching: find.text('尚未設定主機位址'),
          ),
          findsOneWidget,
        );
      });

      testWidgets('the home screen warns before leaving', (tester) async {
        for (final (used, note) in [
          (160, findsNothing), // 剛好夠一趟
          (161, findsOneWidget),
          (200, findsOneWidget),
        ]) {
          await tester.pumpWidget(const SizedBox());
          await pumpHome(
            tester,
            ConnectionStatus.connected,
            claude: ClaudeLimits(perTrip: 40, total: 200, totalUsed: used),
          );
          expect(find.byKey(key('claude-calls-note')), note, reason: '$used');
        }
      });

      testWidgets('a failed change is also told on the home screen', (
        tester,
      ) async {
        await pumpHome(tester, ConnectionStatus.connected);
        await openSettings(tester);
        claudeApi.changeError = TourApiException('no', statusCode: 500);
        await tap(tester, 'claude-total-up');
        await tester.pageBack();
        await tester.pump(ClaudeController.sendAfter);
        await tester.pumpAndSettle();

        expect(find.byKey(key('claude-failure-note')), findsOneWidget);
      });

      testWidgets('VoiceOver hears which limit becomes what', (tester) async {
        final semantics = tester.ensureSemantics();
        await pumpHome(tester, ConnectionStatus.connected);
        await openSettings(tester);

        expect(find.byTooltip('總共最多，改成 210 次'), findsOneWidget);
        expect(find.byTooltip('每一趟最多，改成 35 次'), findsOneWidget);
        expect(find.byTooltip('試聽示範男聲'), findsOneWidget);
        final card = tester.getSemantics(tile('F2'));
        expect(card.label, contains('示範女聲'));
        expect(card.flagsCollection.isSelected.toBoolOrNull(), isTrue);
        semantics.dispose();
      });
    });

    testWidgets('fits small phones and large text', (tester) async {
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
      for (final (size, scale, columns) in [
        (const Size(375, 667), 1.0, 2),
        (const Size(375, 667), 2.0, 1),
        (const Size(320, 568), 3.0, 1),
      ]) {
        tester.view.physicalSize = size;
        tester.platformDispatcher.textScaleFactorTestValue = scale;
        await tester.pumpWidget(const SizedBox());
        await pumpHome(tester, ConnectionStatus.connected);
        await openSettings(tester);

        expect(tester.takeException(), isNull);
        final sameRow =
            tester.getTopLeft(tile('F2')).dy ==
            tester.getTopLeft(tile('M1')).dy;
        expect(sameRow, columns == 2, reason: '$size $scale');
        // 試聽的按鈕不蓋到名字
        final play = tester.getRect(find.byKey(const Key('voice-preview-F2')));
        final name = tester.getRect(inTile('F2', find.text('示範女聲')));
        expect(play.overlaps(name), isFalse, reason: '$size $scale');
      }
    });

    group('diagnostics log', () {
      Future<void> open(WidgetTester tester) async {
        await pumpHome(tester, ConnectionStatus.connected);
        await tester.tap(find.byKey(const Key('open-settings')));
        await tester.pumpAndSettle();
        await tester.scrollUntilVisible(
          find.byKey(const Key('log-clear')),
          200,
          scrollable: find.byType(Scrollable).first,
        );
      }

      testWidgets('can be shared', (tester) async {
        await open(tester);
        log.kept = [File('/log/a.jsonl'), File('/log/b.jsonl')];
        await tester.tap(find.byKey(const Key('log-share')));
        await tester.pumpAndSettle();

        expect(shared.single.map((f) => f.path), [
          '/log/a.jsonl',
          '/log/b.jsonl',
        ]);
      });

      testWidgets('sharing without any entries says so', (tester) async {
        await open(tester);
        await tester.tap(find.byKey(const Key('log-share')));
        await tester.pumpAndSettle();

        expect(shared, isEmpty);
        expect(find.text('還沒有任何紀錄'), findsOneWidget);
      });

      testWidgets('a share that fails says so', (tester) async {
        await open(tester);
        log.kept = [File('/log/a.jsonl')];
        shareError = Exception('no share sheet');
        await tester.tap(find.byKey(const Key('log-share')));
        await tester.pumpAndSettle();

        expect(find.text('分享失敗，再試一次'), findsOneWidget);
      });

      testWidgets('clearing asks first', (tester) async {
        await open(tester);
        await tester.tap(find.byKey(const Key('log-clear')));
        await tester.pumpAndSettle();
        await tester.tap(find.text('取消'));
        await tester.pumpAndSettle();
        expect(log.clears, 0);

        await tester.tap(find.byKey(const Key('log-clear')));
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(const Key('log-clear-confirm')));
        await tester.pumpAndSettle();
        expect(log.clears, 1);
        expect(find.text('已清除'), findsOneWidget);
      });
    });

    testWidgets('the play button previews phrase 7 of that voice', (
      tester,
    ) async {
      await pumpHome(tester, ConnectionStatus.connected);
      await openSettings(tester);
      voiceApi.phrases.clear(); // 連上主機時補下載的目前聲音短句

      await tester.tap(find.byKey(const Key('voice-preview-M1')));
      await tester.pump();
      await tester.pump();

      expect(voiceApi.phrases, [('M1', 7)]);
      expect(previewPlayer.played, ['M1#7']);
      previewPlayer.finish();
      await tester.pumpAndSettle();
    });

    testWidgets('a failed preview says so', (tester) async {
      await pumpHome(tester, ConnectionStatus.connected);
      voiceApi.phraseError = TourApiException('answered 404');
      await openSettings(tester);

      await tester.tap(find.byKey(const Key('voice-preview-M1')));
      await tester.pumpAndSettle();

      expect(find.byKey(const Key('voice-error')), findsOneWidget);
    });

    testWidgets('tapping a voice switches to it', (tester) async {
      await pumpHome(tester, ConnectionStatus.connected);
      await openSettings(tester);

      await tester.tap(tile('M1'));
      await tester.pumpAndSettle();

      expect(voiceApi.chosen, ['M1']);
      expect(ticked('M1'), isTrue);
      expect(ticked('F2'), isFalse);
    });

    testWidgets('shows progress on the voice being switched to', (
      tester,
    ) async {
      await pumpHome(tester, ConnectionStatus.connected);
      await openSettings(tester);
      voiceApi.chooseGate = Completer<void>();

      await tester.tap(tile('M1'));
      await tester.pump();
      await tester.pump();

      expect(
        onCard('M1', find.byType(CircularProgressIndicator)),
        findsOneWidget,
      );
      voiceApi.chooseGate!.complete();
      await tester.pumpAndSettle();
      expect(find.byType(CircularProgressIndicator), findsNothing);
    });

    testWidgets('while switching the old voice can be tapped to go back', (
      tester,
    ) async {
      await pumpHome(tester, ConnectionStatus.connected);
      await openSettings(tester);
      voiceApi.chooseGate = Completer<void>();
      await tester.tap(tile('M1'));
      await tester.pump();
      await tester.pump();

      await tester.tap(tile('F2'));
      voiceApi.chooseGate!.complete();
      await tester.pumpAndSettle();

      expect(voiceApi.chosen, ['M1', 'F2']);
      expect(ticked('F2'), isTrue);
    });

    testWidgets('a failed switch says why and keeps the old voice', (
      tester,
    ) async {
      await pumpHome(tester, ConnectionStatus.connected);
      await openSettings(tester);
      voiceApi.chooseError = TourApiException('timed out');

      await tester.tap(tile('M1'));
      await tester.pumpAndSettle();

      expect(find.byKey(const Key('voice-error')), findsOneWidget);
      expect(ticked('F2'), isTrue);
    });

    testWidgets(
      'the current voice, a voice without phrases and the play button do not switch',
      (tester) async {
        await pumpHome(tester, ConnectionStatus.connected);
        voiceApi.catalog = VoiceCatalog(
          current: 'F2',
          voices: [voice('F2'), voice('M1'), voice('M2', phrasesReady: false)],
        );
        await openSettings(tester);

        await tester.tap(tile('F2'));
        await tester.tap(tile('M2'));
        await tester.tap(find.byKey(const Key('voice-preview-M1')));
        await tester.pump();
        await tester.pump();
        previewPlayer.finish();
        await tester.pumpAndSettle();

        expect(voiceApi.chosen, isEmpty);
      },
    );

    testWidgets('previews are disabled while a question is in progress', (
      tester,
    ) async {
      await pumpHome(tester, ConnectionStatus.connected);
      await tester.tap(find.byKey(const Key('tour-toggle')));
      await tester.pumpAndSettle();
      await openSettings(tester);
      final container = ProviderScope.containerOf(
        tester.element(find.byType(Scaffold).last),
      );

      unawaited(container.read(qaProvider.notifier).press());
      await tester.pump();
      await tester.pump();

      expect(
        tester
            .widget<IconButton>(find.byKey(const Key('voice-preview-M1')))
            .onPressed,
        isNull,
      );
      await container.read(qaProvider.notifier).cancel();
      await tester.pumpAndSettle();
    });
  });

  testWidgets('按「出發」播放短句 7，按「結束」不播', (tester) async {
    await pumpHome(tester, ConnectionStatus.connected);

    await tester.tap(find.byKey(const Key('tour-toggle')));
    await tester.pumpAndSettle();
    expect(phrases.played, [FixedPhrase.startTour]);

    await tester.tap(find.byKey(const Key('tour-toggle')));
    await tester.pumpAndSettle();
    expect(phrases.played, [FixedPhrase.startTour]);
  });

  testWidgets('during a tour the pause button pauses and resumes narration', (
    tester,
  ) async {
    await pumpHome(tester, ConnectionStatus.connected);
    await tester.tap(find.byKey(const Key('tour-toggle')));
    await tester.pumpAndSettle();
    expect(find.text('陪你走'), findsOneWidget);

    await tester.tap(find.byKey(const Key('tour-pause')));
    await tester.pumpAndSettle();
    expect(find.text('主動介紹已暫停'), findsOneWidget);
    expect(find.text('繼續介紹'), findsOneWidget);
    expect(remote.updates.last.paused, isTrue);

    await tester.tap(find.byKey(const Key('tour-pause')));
    await tester.pumpAndSettle();
    expect(find.text('暫停介紹'), findsOneWidget);
  });

  testWidgets('losing the headphones says why it went quiet', (tester) async {
    await pumpHome(tester, ConnectionStatus.connected);
    await tester.tap(find.byKey(const Key('tour-toggle')));
    await tester.pumpAndSettle();
    interruptions.loseHeadphones();
    await tester.pump();
    expect(find.text('耳機斷線，已暫停'), findsOneWidget);

    await tester.tap(find.text('繼續介紹'));
    await tester.pump();
    expect(find.text('陪你走'), findsOneWidget);
  });

  testWidgets('a call shows that it is waiting and how to go on', (
    tester,
  ) async {
    await pumpHome(tester, ConnectionStatus.connected);
    await tester.tap(find.byKey(const Key('tour-toggle')));
    await tester.pumpAndSettle();
    interruptions.begin();
    await tester.pump();
    expect(find.text('聲音被來電或其他 App 打斷，等結束後接著講'), findsOneWidget);

    await tester.tap(find.text('繼續介紹'));
    await tester.pump();
    expect(interruptions.interrupted, isFalse);
    expect(find.text('陪你走'), findsOneWidget);
  });

  testWidgets('says which side the place it is talking about is on', (
    tester,
  ) async {
    await pumpHome(tester, ConnectionStatus.connected);
    await tester.tap(find.byKey(const Key('tour-toggle')));
    await tester.pumpAndSettle();
    api.queue([
      const NarrationInfo(
        seq: 1,
        id: 'A',
        name: '龍山寺',
        lat: placeLat,
        lon: placeLon,
        audioSeconds: 30,
      ),
    ]);
    location.controller.add(nearFix()); // 一路往北走，景點在正前方
    await tester.pump();
    final container = ProviderScope.containerOf(
      tester.element(find.byType(HomeScreen)),
    );
    await container.read(tourProvider.notifier).tick();
    await tester.pumpAndSettle();
    expect(find.text('龍山寺'), findsOneWidget);
    expect(find.text('在你前面'), findsOneWidget);
    expect(tester.getSemantics(find.text('龍山寺')).label, '龍山寺\n在你前面');

    location.controller.add(const RawFix(placeLat, placeLon - 0.0008));
    await tester.pump();
    location.controller.add(const RawFix(placeLat + 0.0008, placeLon - 0.0008));
    await tester.pumpAndSettle();
    expect(find.text('在你右邊'), findsOneWidget);
    final view = tester.widget<CompanionView>(find.byType(CompanionView));
    expect(view.mood, CompanionMood.telling);
    expect(view.place, '龍山寺');
    expect(view.angle, inInclusiveRange(31, 149));
  });

  testWidgets('the person on the screen follows the voice', (tester) async {
    CompanionCharacter shown() =>
        tester.widget<CompanionView>(find.byType(CompanionView)).character;

    await pumpHome(tester, ConnectionStatus.connected);
    await tester.pumpAndSettle();
    expect(shown(), CompanionCharacter.curls); // 主機說目前是 F2

    final voices = ProviderScope.containerOf(
      tester.element(find.byType(HomeScreen)),
    ).read(voiceProvider.notifier);
    await voices.select(voiceApi.catalog.voices.last);
    await tester.pumpAndSettle();
    expect(shown(), CompanionCharacter.shades);

    await tester.pumpWidget(const SizedBox());
    await pumpHome(
      tester,
      ConnectionStatus.unreachable, // 連不上主機：用手機記住的
      stored: {'voice.current.name': 'F2', 'voice.current.character': 'curls'},
    );
    expect(shown(), CompanionCharacter.curls);
  });

  testWidgets('a question that failed is told before the standing reminders', (
    tester,
  ) async {
    addTearDown(tester.view.reset);
    addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
    tester.view.devicePixelRatio = 1;
    for (final (size, scale) in const [
      (Size(375, 667), 1.0),
      (Size(375, 667), 2.0),
      (Size(320, 568), 1.0),
      (Size(393, 852), 2.0),
    ]) {
      tester.view.padding = const FakeViewPadding(top: 20);
      tester.view.physicalSize = size;
      tester.platformDispatcher.textScaleFactorTestValue = scale;
      await tester.pumpWidget(const SizedBox());
      await pumpHome(tester, ConnectionStatus.connected);
      location.access = LocationAccess.whileInUse;
      recognizer.heard = ''; // 沒聽到話
      await tester.tap(find.byKey(const Key('tour-toggle')));
      await tester.pumpAndSettle();
      final finger = await tester.startGesture(
        tester.getCenter(find.byKey(const Key('ask-button'))),
      );
      await tester.pumpAndSettle();
      await finger.up();
      await tester.pumpAndSettle();

      expect(find.byKey(const Key('location-hint')), findsOneWidget);
      final error = tester.getRect(find.byKey(const Key('qa-error')));
      final button = tester.getRect(find.byKey(const Key('ask-button')));
      expect(error.bottom, lessThan(button.top), reason: '$size $scale');
      // 提醒再多也不蓋到臉
      final view = tester.getSize(find.byType(CompanionView));
      final face = CompanionLayout.fit(
        view,
        clearTop: tester
            .widget<CompanionView>(find.byType(CompanionView))
            .clearTop,
        onLeft: false,
      ).head;
      expect(error.top, greaterThan(face.bottom), reason: '$size $scale');
    }
  });

  testWidgets('does not say to connect while it is still checking', (
    tester,
  ) async {
    await pumpHome(tester, ConnectionStatus.checking);
    expect(find.text('檢查主機中…'), findsOneWidget);
    expect(find.text('先連上主機'), findsNothing);
  });

  testWidgets('the person does not jump when a note appears', (tester) async {
    await pumpHome(tester, ConnectionStatus.connected);
    await tester.tap(find.byKey(const Key('tour-toggle')));
    await tester.pumpAndSettle();
    final before = tester.getRect(find.byType(CompanionView));

    final finger = await tester.startGesture(
      tester.getCenter(find.byKey(const Key('ask-button'))),
    );
    await tester.pumpAndSettle();
    expect(find.text('本機辨識'), findsOneWidget);
    expect(tester.getRect(find.byType(CompanionView)), before);
    await finger.cancel();
    await tester.pumpAndSettle();
  });

  testWidgets('the headline does not shrink when the text size is raised', (
    tester,
  ) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(375, 667);
    addTearDown(tester.view.reset);
    addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
    final heights = <double>[];
    for (final scale in [1.0, 2.0]) {
      tester.platformDispatcher.textScaleFactorTestValue = scale;
      await tester.pumpWidget(const SizedBox());
      await pumpHome(tester, ConnectionStatus.connected);
      heights.add(tester.getRect(find.text('今天去哪走走？')).height);
    }
    expect(heights.last, greaterThanOrEqualTo(heights.first));
    expect(heights.last, lessThan(heights.first * 1.5)); // 還是一行
  });

  testWidgets('fits every phone, also with large text', (tester) async {
    addTearDown(tester.view.reset);
    tester.view.devicePixelRatio = 1;
    for (final (size, top, bottom) in const [
      (Size(375, 667), 20.0, 0.0), // iPhone SE
      (Size(393, 852), 59.0, 34.0),
      (Size(440, 956), 62.0, 34.0), // Pro Max
    ]) {
      for (final scale in [1.0, 2.0]) {
        tester.view.physicalSize = size;
        tester.view.padding = FakeViewPadding(top: top, bottom: bottom);
        tester.platformDispatcher.textScaleFactorTestValue = scale;
        addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
        await tester.pumpWidget(const SizedBox());
        await pumpHome(tester, ConnectionStatus.connected);
        final screen = Offset.zero & size;
        Rect at(String key) => tester.getRect(find.byKey(Key(key)));

        expect(at('open-settings').top, greaterThanOrEqualTo(top));
        expect(screen.contains(at('tour-toggle').center), isTrue);
        location.access = LocationAccess.whileInUse; // 旅程中再加一段長提示
        await tester.tap(find.byKey(const Key('tour-toggle')));
        await tester.pumpAndSettle();
        expect(at('ask-button').width, greaterThan(size.width * 0.85));
        expect(at('ask-button').height, greaterThanOrEqualTo(84));
        expect(at('ask-button').bottom, lessThan(size.height - bottom));
        expect(at('ask-button').overlaps(at('tour-status')), isFalse);
        // 人物從文字下面開始
        expect(
          tester.widget<CompanionView>(find.byType(CompanionView)).clearTop,
          greaterThanOrEqualTo(at('tour-status').bottom),
        );
        // 結束不必先捲動就按得到
        expect(
          at('tour-toggle').bottom,
          lessThanOrEqualTo(size.height - bottom),
        );
        expect(tester.takeException(), isNull);
      }
    }
  });

  testWidgets('the traveler choices are remembered and sent on departure', (
    tester,
  ) async {
    await pumpHome(tester, ConnectionStatus.connected);

    await tester.tap(find.text('家人'));
    await tester.tap(find.text('開車'));
    await tester.tap(find.byKey(const Key('traveler-children')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('tour-toggle')));
    await tester.pumpAndSettle();

    final sent = api.started.single.$2;
    expect(sent.companions, Companions.family);
    expect(sent.mode, TravelMode.driving);
    expect(sent.withChildren, isTrue);
    final prefs = await SharedPreferences.getInstance();
    expect(prefs.getString('traveler.companions'), 'family');
  });

  testWidgets('a screen reader hears which traveler option is chosen', (
    tester,
  ) async {
    final handle = tester.ensureSemantics();
    await pumpHome(tester, ConnectionStatus.connected);

    expect(
      tester.getSemantics(find.text('走路')),
      isSemantics(label: '走路', isButton: true, isSelected: true),
    );
    expect(
      tester.getSemantics(find.text('開車')),
      isSemantics(label: '開車', isButton: true, isSelected: false),
    );
    handle.dispose();
  });

  testWidgets('the traveler picker is hidden once the tour has started', (
    tester,
  ) async {
    await pumpHome(tester, ConnectionStatus.connected);
    expect(find.byKey(const Key('traveler-mode')), findsOneWidget);

    await tester.tap(find.byKey(const Key('tour-toggle')));
    await tester.pumpAndSettle();

    expect(find.byKey(const Key('traveler-mode')), findsNothing);
  });

  testWidgets('a refused departure shows why', (tester) async {
    await pumpHome(tester, ConnectionStatus.connected);
    api.startError = TourApiException('down');

    await tester.tap(find.byKey(const Key('tour-toggle')));
    await tester.pumpAndSettle();

    expect(find.byKey(const Key('tour-error')), findsOneWidget);
    expect(find.text('出發'), findsOneWidget);
  });

  testWidgets('a voice switched during a tour says the next one is coming', (
    tester,
  ) async {
    await pumpHome(tester, ConnectionStatus.connected);
    await tester.tap(find.byKey(const Key('tour-toggle')));
    await tester.pumpAndSettle();
    final container = ProviderScope.containerOf(
      tester.element(find.byType(HomeScreen)),
    );
    final tour = container.read(tourProvider.notifier);
    api.queue([], voice: 'F2@1.2'); // 主機目前的聲音
    await tour.tick();
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('voice-changing')), findsNothing);

    tour.useVoice('M1@1.2');
    await tester.pumpAndSettle();

    expect(find.text('這段播完就換，下一段準備中…'), findsOneWidget);
  });

  testWidgets('quota exhaustion is shown on screen', (tester) async {
    await pumpHome(tester, ConnectionStatus.connected);
    await tester.tap(find.byKey(const Key('tour-toggle')));
    await tester.pumpAndSettle();
    api.queue([], stoppedReason: 'quota');

    final container = ProviderScope.containerOf(
      tester.element(find.byType(HomeScreen)),
    );
    await container.read(tourProvider.notifier).tick();
    await tester.pumpAndSettle();

    expect(find.byKey(const Key('stopped-reason')), findsOneWidget);
    expect(find.textContaining('額度用完'), findsOneWidget);
  });

  testWidgets('says what to expect when the host stops preparing', (
    tester,
  ) async {
    await pumpHome(tester, ConnectionStatus.connected);
    await tester.tap(find.byKey(const Key('tour-toggle')));
    await tester.pumpAndSettle();
    final container = ProviderScope.containerOf(
      tester.element(find.byType(HomeScreen)),
    );
    for (final (reason, text) in [
      ('llm_error', '準備介紹一直失敗，主機會自己再試'),
      ('llm_budget', '這一趟的 Claude 次數用完了，先安靜陪你走。到設定調高就接著講'),
      ('llm_total', 'Claude 的總次數用完了，先安靜陪你走。到設定調高就接著講'),
    ]) {
      api.queue([], stoppedReason: reason);
      await container.read(tourProvider.notifier).tick();
      await tester.pumpAndSettle();
      expect(find.text(text), findsOneWidget, reason: reason);
    }

    api.queue([]); // 主機恢復了：提示自動消失
    await container.read(tourProvider.notifier).tick();
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('stopped-reason')), findsNothing);
  });

  testWidgets('the end of a tour shows the usage summary', (tester) async {
    await pumpHome(tester, ConnectionStatus.connected);
    api.summary = const TourSummary(
      calls: 4,
      narrations: 3,
      durationSeconds: 2400,
      hitLimit: true,
      utilization: {
        'five_hour': WindowUse(last: 0.38, change: 0.12),
        'seven_day': WindowUse(last: 0.47, change: 0.02),
      },
    );
    await tester.tap(find.byKey(const Key('tour-toggle')));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('tour-summary')), findsNothing);

    await tester.tap(find.byKey(const Key('tour-toggle')));
    await tester.pumpAndSettle();

    expect(find.byKey(const Key('tour-summary')), findsOneWidget);
    expect(find.textContaining('3 段介紹'), findsOneWidget);
    expect(find.textContaining('40 分鐘'), findsOneWidget);
    expect(find.textContaining('呼叫 Claude 4 次'), findsOneWidget);
    expect(find.textContaining('5 小時額度 38%（本趟 +12%）'), findsOneWidget);
    expect(find.textContaining('7 天額度 47%（本趟 +2%）'), findsOneWidget);
    expect(find.textContaining('撞到額度上限'), findsOneWidget);
  });

  testWidgets('without a summary the end of a tour shows nothing extra', (
    tester,
  ) async {
    await pumpHome(tester, ConnectionStatus.connected);
    await tester.tap(find.byKey(const Key('tour-toggle')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('tour-toggle')));
    await tester.pumpAndSettle();

    expect(find.byKey(const Key('tour-summary')), findsNothing);
  });

  group('asking a question', () {
    Future<void> startTour(WidgetTester tester) async {
      await tester.tap(find.byKey(const Key('tour-toggle')));
      await tester.pumpAndSettle();
    }

    /// 結束測試前讓背景的輪詢收尾（待處理的計時器會讓測試失敗）。
    Future<void> wrapUp(WidgetTester tester) async {
      final container = ProviderScope.containerOf(
        tester.element(find.byType(HomeScreen)),
      );
      await container.read(qaProvider.notifier).cancel();
      await tester.pump(const Duration(seconds: 5));
    }

    testWidgets('there is no ask button before the tour starts', (
      tester,
    ) async {
      await pumpHome(tester, ConnectionStatus.connected);

      expect(find.byKey(const Key('ask-button')), findsNothing);
    });

    testWidgets('during a tour there is a hold-to-talk button', (tester) async {
      await pumpHome(tester, ConnectionStatus.connected);
      await startTour(tester);

      expect(find.byKey(const Key('ask-button')), findsOneWidget);
      expect(find.text('按住說話'), findsOneWidget);
    });

    testWidgets('holding listens, releasing sends the question', (
      tester,
    ) async {
      await pumpHome(tester, ConnectionStatus.connected);
      await startTour(tester);
      qaApi.answers = [poll(status: AnswerStatus.done)];

      final gesture = await tester.startGesture(
        tester.getCenter(find.byKey(const Key('ask-button'))),
      );
      await tester.pump();
      expect(find.text('聽你說…'), findsOneWidget);
      expect(recognizer.attempts, [true]);

      await gesture.up();
      await tester.pump();
      await tester.pump();

      expect(qaApi.asked.single.question, '那間廟拜的是誰');
      await wrapUp(tester);
    });

    testWidgets(
      'a cancelled touch while the answer is playing does not stop it',
      (tester) async {
        await pumpHome(tester, ConnectionStatus.connected);
        await startTour(tester);
        qaApi.answers = [poll(segments: 1)]; // 答案的第一段在播

        final first = await tester.startGesture(
          tester.getCenter(find.byKey(const Key('ask-button'))),
        );
        await tester.pump();
        await first.up();
        for (var i = 0; i < 5; i++) {
          await tester.pump();
        }
        expect(answerPlayer.played, isNotEmpty);

        // 答案播放中又碰了一下按鈕（按下會被忽略），然後被系統取消
        final second = await tester.startGesture(
          tester.getCenter(find.byKey(const Key('ask-button'))),
        );
        await tester.pump();
        await second.cancel();
        await tester.pump();

        expect(answerPlayer.events, isNot(contains('stop')));
        await wrapUp(tester);
      },
    );

    testWidgets('shows the question it heard until the answer is over', (
      tester,
    ) async {
      await pumpHome(tester, ConnectionStatus.connected);
      await startTour(tester);
      qaApi.answers = [poll(searching: true)];

      final gesture = await tester.startGesture(
        tester.getCenter(find.byKey(const Key('ask-button'))),
      );
      await tester.pump();
      expect(find.text('那間廟拜的是誰'), findsNothing);
      await gesture.up();
      for (var i = 0; i < 3; i++) {
        await tester.pump();
      }

      expect(find.text('那間廟拜的是誰'), findsOneWidget);
      await wrapUp(tester);
      await tester.pump();
      expect(find.text('那間廟拜的是誰'), findsNothing);
    });

    testWidgets('a cancelled touch throws the recording away', (tester) async {
      await pumpHome(tester, ConnectionStatus.connected);
      await startTour(tester);

      final gesture = await tester.startGesture(
        tester.getCenter(find.byKey(const Key('ask-button'))),
      );
      await tester.pump();
      await gesture.cancel();
      await tester.pump();
      await tester.pump();

      expect(qaApi.asked, isEmpty);
      expect(find.text('按住說話'), findsOneWidget);
    });

    testWidgets('shows when Claude is searching the web', (tester) async {
      await pumpHome(tester, ConnectionStatus.connected);
      await startTour(tester);
      qaApi.answers = [poll(searching: true)];

      final gesture = await tester.startGesture(
        tester.getCenter(find.byKey(const Key('ask-button'))),
      );
      await tester.pump();
      await gesture.up();
      await tester.pump();
      await tester.pump();
      await tester.pump();

      expect(find.byKey(const Key('qa-searching')), findsOneWidget);
      await wrapUp(tester);
    });

    testWidgets('quota exhausted is shown on screen', (tester) async {
      await pumpHome(tester, ConnectionStatus.connected);
      await startTour(tester);
      qaApi.answers = [poll(status: AnswerStatus.failed, reason: 'quota')];

      final gesture = await tester.startGesture(
        tester.getCenter(find.byKey(const Key('ask-button'))),
      );
      await tester.pump();
      await gesture.up();
      for (var i = 0; i < 5; i++) {
        await tester.pump();
      }

      expect(find.byKey(const Key('qa-quota')), findsOneWidget);
      expect(find.textContaining('額度'), findsWidgets);
      await wrapUp(tester);
    });

    testWidgets('an error is shown and the button works again', (tester) async {
      await pumpHome(tester, ConnectionStatus.connected);
      await startTour(tester);
      recognizer.heard = '';

      final gesture = await tester.startGesture(
        tester.getCenter(find.byKey(const Key('ask-button'))),
      );
      await tester.pump();
      await gesture.up();
      for (var i = 0; i < 5; i++) {
        await tester.pump();
      }

      expect(find.byKey(const Key('qa-error')), findsOneWidget);
      expect(find.text('按住說話'), findsOneWidget);
      await wrapUp(tester);
    });

    testWidgets('while answering it still says why it went quiet', (
      tester,
    ) async {
      await pumpHome(tester, ConnectionStatus.connected);
      await startTour(tester);
      final gesture = await tester.startGesture(
        tester.getCenter(find.byKey(const Key('ask-button'))),
      );
      await tester.pump();
      await gesture.up();
      await tester.pump();
      await tester.pump();
      expect(find.text('那間廟拜的是誰'), findsOneWidget);

      interruptions.begin();
      await tester.pump();
      expect(find.text('聲音被來電或其他 App 打斷，等結束後接著講'), findsOneWidget);

      interruptions.loseHeadphones();
      await tester.pump();
      expect(find.text('耳機斷線，已暫停'), findsOneWidget);
      await wrapUp(tester);
    });

    testWidgets('a touch cancelled after the tour ended does no harm', (
      tester,
    ) async {
      await pumpHome(tester, ConnectionStatus.connected);
      await startTour(tester);
      final gesture = await tester.startGesture(
        tester.getCenter(find.byKey(const Key('ask-button'))),
      );
      await tester.pump();
      final container = ProviderScope.containerOf(
        tester.element(find.byType(HomeScreen)),
      );
      await container.read(tourProvider.notifier).end();
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('ask-button')), findsNothing);

      await gesture.cancel();
      expect(tester.takeException(), isNull);
    });

    testWidgets('says which recognition method is in use', (tester) async {
      await pumpHome(tester, ConnectionStatus.connected);
      await startTour(tester);
      qaApi.answers = [poll(status: AnswerStatus.done)];

      final gesture = await tester.startGesture(
        tester.getCenter(find.byKey(const Key('ask-button'))),
      );
      await tester.pump();
      await tester.pump();

      expect(find.textContaining('本機辨識'), findsOneWidget);
      await gesture.up();
      await wrapUp(tester);
    });
  });

  group('asking with a photo', () {
    Future<void> startTour(WidgetTester tester) async {
      await tester.tap(find.byKey(const Key('tour-toggle')));
      await tester.pumpAndSettle();
    }

    Future<void> wrapUp(WidgetTester tester) async {
      final container = ProviderScope.containerOf(
        tester.element(find.byType(HomeScreen)),
      );
      await container.read(qaProvider.notifier).cancel();
      await tester.pump(const Duration(seconds: 5));
    }

    testWidgets('there is a photo button during a tour only', (tester) async {
      await pumpHome(tester, ConnectionStatus.connected);
      expect(find.byKey(const Key('photo-button')), findsNothing);

      await startTour(tester);

      expect(find.byKey(const Key('photo-button')), findsOneWidget);
      expect(find.text('拍照問'), findsOneWidget);
    });

    testWidgets('tapping it takes a photo and asks about it', (tester) async {
      await pumpHome(tester, ConnectionStatus.connected);
      await startTour(tester);
      qaApi.answers = [poll(status: AnswerStatus.done)];

      await tester.tap(find.byKey(const Key('photo-button')));
      for (var i = 0; i < 5; i++) {
        await tester.pump();
      }

      expect(photoSource.taken, 1);
      expect(qaApi.askedPhotos.single.compassHeading, 270);
      await wrapUp(tester);
    });

    testWidgets('a camera that cannot open shows why', (tester) async {
      await pumpHome(tester, ConnectionStatus.connected);
      await startTour(tester);
      photoSource.error = PhotoUnavailable('需要相機權限才能拍照');

      await tester.tap(find.byKey(const Key('photo-button')));
      for (var i = 0; i < 5; i++) {
        await tester.pump();
      }

      expect(find.byKey(const Key('qa-error')), findsOneWidget);
      expect(find.text('需要相機權限才能拍照'), findsOneWidget);
      await wrapUp(tester);
    });

    testWidgets('is disabled while another question is in progress', (
      tester,
    ) async {
      await pumpHome(tester, ConnectionStatus.connected);
      await startTour(tester);

      final gesture = await tester.startGesture(
        tester.getCenter(find.byKey(const Key('ask-button'))),
      );
      await tester.pump();
      await tester.pump();

      final button = tester.widget<OutlinedButton>(
        find.byKey(const Key('photo-button')),
      );
      expect(button.onPressed, isNull);
      await gesture.up();
      await wrapUp(tester);
    });
  });

  group('location access hint', () {
    testWidgets('no hint when always is granted', (tester) async {
      await pumpHome(tester, ConnectionStatus.connected);
      await tester.tap(find.byKey(const Key('tour-toggle')));
      await tester.pumpAndSettle();

      expect(find.byKey(const Key('location-hint')), findsNothing);
    });

    testWidgets(
      'the hint goes away once the user switches to always in Settings',
      (tester) async {
        await pumpHome(tester, ConnectionStatus.connected);
        location.access = LocationAccess.whileInUse;
        await tester.tap(find.byKey(const Key('tour-toggle')));
        await tester.pumpAndSettle();
        expect(find.byKey(const Key('location-hint')), findsOneWidget);

        location.access = LocationAccess.always;
        tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
        tester.binding.handleAppLifecycleStateChanged(
          AppLifecycleState.resumed,
        );
        await tester.pumpAndSettle();

        expect(find.byKey(const Key('location-hint')), findsNothing);
      },
    );

    testWidgets('while-in-use warns that locking the screen may cut it off', (
      tester,
    ) async {
      await pumpHome(tester, ConnectionStatus.connected);
      location.access = LocationAccess.whileInUse;
      await tester.tap(find.byKey(const Key('tour-toggle')));
      await tester.pumpAndSettle();

      expect(find.byKey(const Key('location-hint')), findsOneWidget);
      expect(find.textContaining('永遠'), findsOneWidget);
    });
  });

  group('stories that were not heard', () {
    final icon = find.byKey(const Key('open-stories'));

    Future<void> open(WidgetTester tester) async {
      await tester.tap(icon);
      await tester.pumpAndSettle();
    }

    testWidgets('the icon counts them, also after a tour', (tester) async {
      await pumpHome(
        tester,
        ConnectionStatus.connected,
        stories: [story('A'), story('B')],
      );
      expect(find.descendant(of: icon, matching: find.text('2')), findsOne);

      await tester.tap(find.byKey(const Key('tour-toggle')));
      await tester.pumpAndSettle();
      expect(icon, findsOne); // 旅程中也在同一個地方
      storyApi.stories = [story('A'), story('B'), story('C')];
      await tester.tap(find.byKey(const Key('tour-toggle')));
      await tester.pumpAndSettle();
      expect(find.descendant(of: icon, matching: find.text('3')), findsOne);
    });

    testWidgets('no number when there is nothing to hear', (tester) async {
      await pumpHome(tester, ConnectionStatus.connected);
      expect(find.descendant(of: icon, matching: find.text('0')), findsNothing);
      await open(tester);
      expect(find.byKey(const Key('stories-empty')), findsOne);
    });

    testWidgets('tapping one plays it, on past leaving the page', (
      tester,
    ) async {
      await pumpHome(
        tester,
        ConnectionStatus.connected,
        stories: [story('A'), story('B')],
      );
      await open(tester);
      expect(find.text('10/19 下午準備，1 分 20 秒'), findsNWidgets(2));

      await tester.tap(find.text('景點A'));
      await tester.pumpAndSettle();
      expect(storyPlayer.played, ['A-1']);
      expect(find.byKey(const Key('story-stop')), findsOne);

      await tester.pageBack();
      await tester.pumpAndSettle();
      expect(find.text('景點A'), findsOne);
      expect(find.text('補聽中'), findsOne);
      expect(
        tester.widget<CompanionView>(find.byType(CompanionView)).mood,
        CompanionMood.telling,
      );
    });

    testWidgets('during a tour the pause button is for the story', (
      tester,
    ) async {
      await pumpHome(tester, ConnectionStatus.connected, stories: [story('A')]);
      await tester.tap(find.byKey(const Key('tour-toggle')));
      await tester.pumpAndSettle();
      await open(tester);
      await tester.tap(find.text('景點A'));
      await tester.pumpAndSettle();
      await tester.pageBack();
      await tester.pumpAndSettle();

      await tester.tap(find.text('暫停故事'));
      await tester.pumpAndSettle();
      expect(storyPlayer.events.last, 'pause');
      expect(find.text('故事已暫停'), findsOne);
      await tester.tap(find.text('繼續故事'));
      await tester.pumpAndSettle();
      expect(storyPlayer.events.last, 'resume');
    });

    testWidgets('swiping one away can be undone', (tester) async {
      await pumpHome(
        tester,
        ConnectionStatus.connected,
        stories: [story('A'), story('B')],
      );
      await open(tester);
      await tester.drag(find.text('景點A'), const Offset(-500, 0));
      await tester.pumpAndSettle();
      expect(find.text('景點A'), findsNothing);
      await tester.tap(find.text('復原'));
      await tester.pumpAndSettle();
      expect(find.text('景點A'), findsOne);
      expect(storyApi.skipped, isEmpty);

      await tester.drag(find.text('景點A'), const Offset(-500, 0));
      await tester.pumpAndSettle();
      await tester.pump(const Duration(seconds: 5));
      await tester.pumpAndSettle();
      expect(storyApi.skipped, ['A-1']);
    });

    testWidgets('says why the list is not there, and retries', (tester) async {
      await pumpHome(tester, ConnectionStatus.unreachable);
      storyApi.listError = TourApiException('down');
      await open(tester);
      expect(find.byKey(const Key('stories-error')), findsOne);
      expect(find.byKey(const Key('stories-empty')), findsNothing);

      storyApi
        ..listError = null
        ..stories = [story('A')];
      await tester.tap(find.text('重試'));
      await tester.pumpAndSettle();
      expect(find.text('景點A'), findsOne);
      expect(find.byKey(const Key('stories-error')), findsNothing);
    });

    test('when it was prepared, in plain words', () {
      String at(int hour, double seconds) => StoriesScreen.describe(
        story(
          'A',
          readyAt: DateTime(2026, 12, 30, hour),
          audioSeconds: seconds,
        ),
      );
      expect(at(3, 45), '12/30 凌晨準備，45 秒');
      expect(at(9, 60), '12/30 早上準備，1 分鐘');
      expect(at(12, 119.6), '12/30 中午準備，2 分鐘');
      expect(at(19, 80), '12/30 晚上準備，1 分 20 秒');
    });
  });
}
