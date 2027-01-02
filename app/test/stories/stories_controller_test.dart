import 'dart:async';

import 'package:buddy_tour/audio/audio_interruptions.dart';
import 'package:buddy_tour/audio/fixed_phrase.dart';
import 'package:buddy_tour/audio/phrase_player.dart';
import 'package:buddy_tour/audio/remote_controls.dart';
import 'package:buddy_tour/diagnostics/app_log.dart';
import 'package:buddy_tour/host/host_connection.dart';
import 'package:buddy_tour/qa/qa_api.dart';
import 'package:buddy_tour/qa/qa_controller.dart';
import 'package:buddy_tour/stories/heard_store.dart';
import 'package:buddy_tour/stories/stories_controller.dart';
import 'package:buddy_tour/tour/playback_policy.dart';
import 'package:buddy_tour/tour/stop_reminder.dart';
import 'package:buddy_tour/tour/tour_api.dart';
import 'package:buddy_tour/tour/tour_controller.dart';
import 'package:buddy_tour/voice/phrase_store.dart';
import 'package:buddy_tour/voice/voice_api.dart';
import 'package:buddy_tour/voice/voice_controller.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../audio/wav.dart';
import '../qa/fakes.dart';
import '../tour/fakes.dart';
import '../voice/fakes.dart';
import 'fakes.dart';

class Harness {
  final api = FakeStoryApi()..stories = [story('A'), story('B'), story('C')];
  final tourApi = FakeTourApi();
  final qaApi = FakeQaApi();
  final voiceApi = FakeVoiceApi();
  final player = FakePlayer();
  final narration = FakePlayer();
  final answer = FakePlayer();
  final preview = FakePlayer();
  final phrases = FakePhrases();
  final location = FakeLocation();
  final remote = FakeRemote();
  final reminder = FakeReminder();
  var onSpeaker = true;
  late final interruptions = AudioInterruptions(
    phoneSpeakersOnly: () async => onSpeaker,
  );
  var now = DateTime(2026, 10, 20, 15);
  late SharedPreferences prefs;
  late ProviderContainer container;

  StoriesController get stories => container.read(storiesProvider.notifier);
  StoriesState get state => container.read(storiesProvider);
  TourController get tour => container.read(tourProvider.notifier);
  TourState get tourState => container.read(tourProvider);
  QaController get qa => container.read(qaProvider.notifier);
  List<String> get listed => [for (final s in state.stories) s.place];

  Future<void> settle() => pumpEventQueue();

  Future<void> tap(String place) async {
    unawaited(
      stories.toggle(state.stories.firstWhere((s) => s.place == place)),
    );
    await settle();
  }

  Future<void> finish() async {
    player.finish();
    await settle();
  }

  /// 走到 [ids] 旁邊，主機說它們都準備好了；最前面的開始講。
  Future<void> narrate(List<String> ids) async {
    tourApi.queue([
      for (final (index, id) in ids.indexed)
        NarrationInfo(
          seq: index + 1,
          id: id,
          name: '景點$id',
          lat: placeLat,
          lon: placeLon,
          audioSeconds: 30,
          unitStarts: const [0.0, 1.5, 3.5],
        ),
    ]);
    location.controller.add(nearFix());
    await settle();
    await tour.tick();
    await settle();
  }
}

Future<Harness> makeHarness({
  Map<String, Object> stored = const {},
  Duration minGap = Duration.zero,
}) async {
  SharedPreferences.setMockInitialValues({'host.url': 'http://h:1', ...stored});
  final h = Harness()..prefs = await SharedPreferences.getInstance();
  h.container = ProviderContainer(
    overrides: [
      sharedPreferencesProvider.overrideWithValue(h.prefs),
      storyApiProvider.overrideWithValue(h.api),
      storyPlayerProvider.overrideWithValue(h.player),
      tourApiProvider.overrideWithValue(h.tourApi),
      qaApiProvider.overrideWithValue(h.qaApi),
      compassSourceProvider.overrideWithValue(FakeCompass()),
      voiceApiProvider.overrideWithValue(h.voiceApi),
      phraseStoreProvider.overrideWithValue(FakePhraseStore()),
      narrationPlayerProvider.overrideWithValue(h.narration),
      answerPlayerProvider.overrideWithValue(h.answer),
      previewPlayerProvider.overrideWithValue(h.preview),
      phrasePlayerProvider.overrideWithValue(h.phrases),
      speechRecognizerProvider.overrideWithValue(FakeRecognizer()),
      locationSourceProvider.overrideWithValue(h.location),
      remoteControlsProvider.overrideWithValue(h.remote),
      audioInterruptionsProvider.overrideWithValue(h.interruptions),
      stopReminderProvider.overrideWithValue(h.reminder),
      appLogProvider.overrideWithValue(FakeAppLog()),
      clockProvider.overrideWithValue(() => h.now),
      playbackPolicyProvider.overrideWithValue(PlaybackPolicy(minGap: minGap)),
      tourTickIntervalProvider.overrideWithValue(const Duration(hours: 1)),
      qaPollIntervalProvider.overrideWithValue(Duration.zero),
    ],
  );
  addTearDown(h.container.dispose);
  h.container.read(qaProvider);
  await h.stories.refresh();
  return h;
}

void main() {
  group('the list', () {
    test('follows the host', () async {
      final h = await makeHarness();
      expect(h.listed, ['A', 'B', 'C']);

      h.api.stories = [story('D')];
      await h.stories.refresh();
      expect(h.listed, ['D']);
    });

    test('says why when the host is out of reach, and recovers', () async {
      final h = await makeHarness();
      h.api.listError = TourApiException('down');
      await h.stories.refresh();
      expect(h.state.error, contains('連不上主機'));
      expect(h.listed, ['A', 'B', 'C']); // 手上的先留著

      h.api.listError = null;
      await h.stories.refresh();
      expect(h.state.error, isNull);
      expect(h.state.loading, isFalse);
    });

    test('a skipped story is gone; undoing puts it back in place', () async {
      final h = await makeHarness();
      final b = h.state.stories[1];
      h.stories.skip(b);
      await h.stories.refresh(); // 主機還不知道
      expect(h.listed, ['A', 'C']);
      expect(h.api.skipped, isEmpty);

      h.stories.undoSkip(b);
      await h.stories.confirmSkip(b); // 復原了：不該再送
      expect(h.listed, containsAll(['A', 'B', 'C']));
      expect(h.api.skipped, isEmpty);

      h.stories.skip(b);
      await h.stories.confirmSkip(b);
      expect(h.api.skipped, ['B-1']);
    });

    test('what the tour just told is no longer waiting', () async {
      final h = await makeHarness();
      await h.tour.start();
      await h.narrate(['A']);
      List<String> shown() => [
        for (final s in h.container.read(waitingStoriesProvider)) s.place,
      ];
      expect(shown(), ['B', 'C']); // 正在講：不必再點來聽

      h.tour.beginQuestion(); // 被打斷、等著接的也是
      await h.settle();
      expect(shown(), ['B', 'C']);
      h.tour.endQuestion();
      await h.settle();

      h.narration.finish();
      await h.settle();
      expect(h.listed, ['B', 'C']);
    });
  });

  group('without a tour', () {
    test('plays the tapped story, then the ones after it', () async {
      final h = await makeHarness();
      await h.tap('B');
      expect(h.player.played, ['B-1']);
      expect(h.state.current?.place, 'B');
      expect(h.api.downloads, ['B-1', 'C-1']); // 下一段先抓好
      expect(h.remote.updates.last, (paused: false, title: '景點B'));

      await h.finish();
      expect(h.player.played, ['B-1', 'C-1']);
      expect(h.listed, ['A', 'C']);
      expect(h.remote.updates.last.title, '景點C');
      expect(h.player.events, isNot(contains('release'))); // 兩段之間不放掉聲音

      await h.finish();
      expect(h.state.current, isNull);
      expect(h.listed, ['A']);
      expect(h.player.events.last, 'release');
      expect(h.tourApi.played, ['B-1', 'C-1']);
    });

    test('keeps going when the list was read again meanwhile', () async {
      final h = await makeHarness();
      await h.tap('B');
      h.api.stories = [story('A'), story('B'), story('C')];
      await h.stories.refresh();
      await h.finish();
      expect(h.player.played, ['B-1', 'C-1']);
    });

    test(
      'a next story that cannot be downloaded ends it with a reason',
      () async {
        final h = await makeHarness();
        h.api.gates['C-1'] = Completer();
        await h.tap('B');
        h.api.downloadError = TourApiException('down');
        h.api.gates['C-1']!.complete();
        await h.finish();

        expect(h.state.current, isNull);
        expect(h.state.error, contains('連不上主機'));
        expect(h.listed, ['A', 'C']); // 聽完的 B 照樣算聽過
      },
    );

    test('tapping again pauses and goes on', () async {
      final h = await makeHarness();
      await h.tap('A');
      await h.tap('A');
      expect(h.state.paused, isTrue);
      expect(h.player.events.last, 'pause');
      expect(h.remote.updates.last.paused, isTrue);

      await h.tap('A');
      expect(h.state.paused, isFalse);
      expect(h.player.events.last, 'resume');
    });

    test('tapping while it downloads cancels', () async {
      final h = await makeHarness();
      h.api.gates['A-1'] = Completer();
      await h.tap('A');
      expect(h.state.fetching, 'A-1');
      await h.tap('A');
      expect(h.state.fetching, isNull);

      h.api.gates['A-1']!.complete();
      await h.settle();
      expect(h.player.played, isEmpty);
    });

    test('tapping another one switches once it is ready', () async {
      final h = await makeHarness();
      await h.tap('A');
      h.api.gates['C-1'] = Completer();
      await h.tap('C');
      expect(h.state.current?.place, 'A'); // 還在抓：先繼續播

      h.api.gates['C-1']!.complete();
      await h.settle();
      expect(h.player.played, ['A-1', 'C-1']);
      expect(h.state.current?.place, 'C');
      expect(h.listed, ['A', 'B', 'C']); // A 沒聽完

      // 前一段的占用有放掉：之後的旅程照常介紹
      await h.stories.stop();
      await h.tour.start();
      await h.narrate(['Z']);
      expect(h.narration.played, ['Z']);
    });

    test('stopping leaves it on the list and gives the sound back', () async {
      final h = await makeHarness();
      await h.tap('A');
      await h.stories.stop();

      expect(h.state.current, isNull);
      expect(h.player.events.last, 'release');
      expect(h.listed, ['A', 'B', 'C']);
      expect(h.tourApi.played, isEmpty);
    });

    test('a story that will not play says so instead of moving on', () async {
      final h = await makeHarness();
      await h.tap('A');
      h.player.abandon();
      await h.settle();

      expect(h.state.current, isNull);
      expect(h.state.error, contains('播不下去'));
      expect(h.listed, ['A', 'B', 'C']);
    });

    test('a story that is gone on the host refreshes the list', () async {
      final h = await makeHarness();
      h.api
        ..downloadError = TourApiException('gone', statusCode: 404)
        ..stories = [story('B')];
      await h.tap('A');
      expect(h.listed, ['B']);
      expect(h.state.error, contains('不在主機上'));
      expect(h.state.fetching, isNull);
    });

    test('the headphone buttons control the story', () async {
      final h = await makeHarness();
      await h.tap('A');
      h.remote.controller.add(RemoteCommand.pause);
      await h.settle();
      expect(h.state.paused, isTrue);
      h.remote.controller.add(RemoteCommand.play);
      await h.settle();
      expect(h.state.paused, isFalse);
      expect(h.player.events.last, 'resume');
    });

    test('losing the headphones pauses it until play is pressed', () async {
      final h = await makeHarness();
      await h.tap('A');
      h.interruptions.loseHeadphones();
      expect(h.state.paused, isTrue);
      expect(h.player.events.last, 'pause');
    });

    test('a preview and a story never sound together', () async {
      final h = await makeHarness();
      await h.tap('A');
      unawaited(h.container.read(voiceProvider.notifier).preview('M1'));
      await h.settle();
      expect(h.state.current, isNull);
      expect(h.preview.played, hasLength(1));

      await h.tap('A');
      expect(h.preview.events.last, 'stop');
      expect(h.container.read(voiceProvider).previewing, isNull);
      expect(h.state.current?.place, 'A');
    });

    test('setting off silences the story before the greeting', () async {
      final h = await makeHarness();
      await h.tap('A');
      await h.tour.start();
      await h.settle();

      expect(h.state.current, isNull);
      expect(h.player.events.last, 'stop(keep focus)'); // 放掉的話會切斷短句
      expect(h.phrases.played, [FixedPhrase.startTour]);
      await h.narrate(['Z']);
      expect(h.narration.played, ['Z']); // 占用有放掉
    });
  });

  group('after the last word', () {
    /// A、B 各 1 秒（每秒 4 個取樣）。
    Future<Harness> recorded() async {
      final h = await makeHarness();
      h.api.audio.addAll({
        'A-1': wav([1, 1, 1, 1]),
        'B-1': wav([2, 2, 2, 2]),
        'C-1': wav([3, 3, 3, 3]),
      });
      return h;
    }

    test('it stays quiet for a moment, longer before the next story', () async {
      final h = await recorded();
      await h.tap('A');
      await h.finish();
      await h.finish();
      await h.finish();

      expect([for (final b in h.player.bytes) samples(b).length], [14, 14, 8]);
    });

    test('leaving then counts as heard', () async {
      final h = await recorded();
      await h.tap('A');
      h.player.positionNow = const Duration(milliseconds: 1500);
      await h.stories.stop();
      await h.settle();
      expect(h.tourApi.played, ['A-1']);

      await h.tap('B');
      h.player.positionNow = const Duration(milliseconds: 1500);
      await h.tap('C');
      await h.settle();
      expect(h.tourApi.played, ['A-1', 'B-1']);
      expect(h.state.current?.place, 'C');
    });

    test(
      'a question then does not repeat the end; the next one follows',
      () async {
        final h = await recorded();
        await h.tap('A');
        h.player.positionNow = const Duration(milliseconds: 1500);
        h.stories.beginQuestion();
        await h.settle();

        expect(h.stories.interrupted, isNull);
        expect(h.tourApi.played, ['A-1']);
        expect(h.player.played, hasLength(1));
        h.stories.endQuestion();
        await h.settle();
        expect(h.state.current?.place, 'B');
        expect(h.player.starts.last, Duration.zero);
      },
    );
  });

  group('what was heard', () {
    test('is kept on the phone until the host knows', () async {
      final h = await makeHarness();
      h.tourApi.playedError = TourApiException('down');
      await h.tap('C');
      await h.finish();
      expect(h.listed, ['A', 'B']);
      await h.stories.refresh(); // 主機還列著
      expect(h.listed, ['A', 'B']);

      // App 重開
      final again = await makeHarness(
        stored: {HeardStore.key: h.prefs.getStringList(HeardStore.key)!},
      );
      expect(again.tourApi.played, ['C-1']);
      expect(again.prefs.getStringList(HeardStore.key), isEmpty);
    });

    test('is reported with how long ago it was', () async {
      final h = await makeHarness();
      h.tourApi.playedError = TourApiException('down');
      await h.tap('C');
      await h.finish();
      h.now = h.now.add(const Duration(minutes: 5));
      h.tourApi.playedError = null;
      await h.stories.refresh();
      expect(h.tourApi.playedAgo, [const Duration(minutes: 5)]);
    });

    test('a broken saved value does not stop the app', () async {
      final h = await makeHarness(stored: {HeardStore.key: '壞掉的'});
      expect(h.listed, ['A', 'B', 'C']);
    });
  });

  group('during a tour', () {
    test('plays only the tapped one, then the narration goes on', () async {
      final h = await makeHarness();
      await h.tour.start();
      await h.narrate(['Z']);
      h.narration.positionNow = const Duration(seconds: 2);
      h.api.gates['A-1'] = Completer();
      await h.tap('A');
      expect(h.narration.events.last, 'play:景點Z'); // 還在下載：介紹不先停

      h.api.gates['A-1']!.complete();
      await h.settle();
      expect(h.narration.events.last, 'stop(keep focus)');
      expect(h.phrases.stops, 1); // 正在念的短句也先停
      expect(h.player.played, ['A-1']);

      await h.finish();
      expect(h.player.played, ['A-1']); // 不接 B，也不白抓
      expect(h.api.downloads, ['A-1']);
      expect(h.narration.played, ['Z', 'Z']);
      expect(h.narration.starts.last, const Duration(milliseconds: 1500));
      expect(h.remote.updates.last.title, '景點Z');
    });

    test('the next narration keeps its distance after a story', () async {
      final h = await makeHarness(minGap: const Duration(minutes: 3));
      await h.tour.start();
      await h.tap('A');
      await h.narrate(['Z']);
      await h.finish();
      await h.tour.tick();
      await h.settle();
      expect(h.narration.played, isEmpty);

      h.now = h.now.add(const Duration(minutes: 3));
      await h.tour.tick();
      await h.settle();
      expect(h.narration.played, ['Z']);
    });

    test(
      'a place picked from the list is not told again on this tour',
      () async {
        final h = await makeHarness();
        await h.tour.start();
        await h.narrate(['Z', 'A']); // Z 在講，A 在排隊
        await h.tap('A');
        await h.stories.stop(); // 沒聽完也一樣：是他自己停的
        h.narration.finish();
        await h.settle();
        await h.narrate(['A']); // 主機重寫了一份
        expect(h.narration.played, isNot(contains('A')));
      },
    );

    test('nor when the host has it ready only afterwards', () async {
      final h = await makeHarness();
      await h.tour.start();
      await h.tap('A');
      await h.finish();
      await h.narrate(['A']);
      expect(h.narration.played, isEmpty);
    });

    test(
      'a phone call shows as paused on the lock screen, still as the story',
      () async {
        final h = await makeHarness();
        await h.tour.start();
        await h.tap('A');
        final before = h.remote.updates.length;
        h.interruptions.begin();
        await h.settle();
        expect(h.remote.updates.last, (
          paused: true,
          title: '景點A',
        )); // 播放鍵才是「繼續」

        h.remote.controller.add(RemoteCommand.play);
        await h.settle();
        expect(h.remote.updates.last, (paused: false, title: '景點A'));
        expect(
          {for (final update in h.remote.updates.skip(before)) update.title},
          {'景點A'},
        ); // 旅程不插手
        expect(h.interruptions.interrupted, isFalse);
      },
    );

    test(
      'a story whose place is being told right now is not started',
      () async {
        final h = await makeHarness();
        await h.tour.start();
        await h.narrate(['A']);
        await h.tap('A');
        expect(h.player.played, isEmpty);
        expect(h.narration.events.last, 'play:景點A');
      },
    );

    test(
      'a question comes first; the story goes on from that sentence',
      () async {
        final h = await makeHarness();
        h.qaApi.answers = [
          poll(segments: 1),
          poll(status: AnswerStatus.done, segments: 1),
        ];
        await h.tour.start();
        await h.narrate(['Z']);
        await h.tap('A');
        h.player.positionNow = const Duration(seconds: 4);
        await h.qa.press();
        expect(h.player.events.last, 'stop(keep focus)');

        await h.qa.release();
        await h.settle();
        expect(h.qaApi.interrupted.single?.id, 'A-1'); // 不是更早被打斷的 Z
        expect(h.answer.played, ['a1:0']);
        expect(h.player.played, ['A-1']);

        h.answer.finish();
        await h.settle();
        expect(h.player.starts.last, const Duration(milliseconds: 3500));
        expect(h.narration.played, ['Z']); // 介紹等故事播完
        await h.finish();
        expect(h.narration.played, ['Z', 'Z']);
      },
    );

    test(
      'a story that ends as a question starts keeps the microphone',
      () async {
        final h = await makeHarness();
        await h.tour.start();
        await h.tap('A');
        h.player.finish();
        await h.qa.press();
        await h.settle();
        expect(h.player.events, isNot(contains('release')));
        expect(h.listed, ['B', 'C']);
      },
    );

    test('a story paused before a question stays paused after it', () async {
      final h = await makeHarness();
      h.qaApi.answers = [poll(status: AnswerStatus.done)];
      await h.tour.start();
      await h.tap('A');
      await h.tap('A');
      await h.qa.press();
      await h.qa.release();
      await h.settle();
      expect(h.container.read(qaProvider).phase, QaPhase.idle);
      expect(h.player.played, ['A-1']);

      await h.tap('A');
      expect(h.player.played, ['A-1', 'A-1']);
    });

    test('losing the headphones: play brings the story back, not the tour '
        'over it', () async {
      final h = await makeHarness();
      await h.tour.start();
      await h.narrate(['Z']);
      await h.tap('A');
      h.interruptions.loseHeadphones();
      await h.settle();
      expect((h.state.paused, h.tourState.headphonesLost), (true, true));

      h.remote.controller.add(RemoteCommand.play);
      await h.settle();
      expect((h.state.paused, h.tourState.headphonesLost), (false, false));
      expect(h.tourState.paused, isFalse);
      expect(h.narration.played, ['Z']);
    });

    test('headphones back on tour: the story goes on by itself', () async {
      final h = await makeHarness();
      await h.tour.start();
      await h.narrate(['Z']);
      await h.tap('A');
      h.interruptions.loseHeadphones();
      await h.settle();

      h.onSpeaker = false;
      await h.tour.tick();
      await h.settle();
      expect((h.state.paused, h.tourState.paused), (false, false));
      expect(h.player.events.last, 'resume');
      expect(h.narration.played, ['Z']); // 介紹等故事聽完
    });

    test('headphones back with the tour paused by hand: only the story '
        'goes on', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.tour.pause();
      await h.tap('A');
      h.interruptions.loseHeadphones();
      await h.settle();
      expect(h.state.paused, isTrue);

      h.onSpeaker = false;
      await h.tour.tick();
      await h.settle();
      expect((h.state.paused, h.tourState.paused), (false, true));
      expect(h.tourState.headphonesLost, isFalse);
      expect(h.narration.events, isNot(contains('resume')));
    });

    test('headphones back after asking on the speaker: the story still goes '
        'on', () async {
      final h = await makeHarness();
      await h.tour.start();
      h.tour.pause();
      await h.tap('A');
      h.interruptions.loseHeadphones();
      h.tour.beginQuestion(); // 用喇叭發問：畫面不再寫耳機斷線
      h.tour.endQuestion();
      await h.settle();
      expect(h.tourState.headphonesLost, isFalse);

      h.onSpeaker = false;
      await h.tour.tick();
      await h.settle();
      expect((h.state.paused, h.tourState.paused), (false, true));
    });

    test('headphones back: a story the user paused stays paused', () async {
      final h = await makeHarness();
      await h.tour.start();
      await h.tap('A');
      h.stories.pause();
      h.interruptions.loseHeadphones();
      await h.settle();

      h.onSpeaker = false;
      await h.tour.tick();
      await h.settle();
      expect((h.state.paused, h.tourState.paused), (true, false));
    });

    test('a paused story keeps the tour silent: reminds; a playing one '
        'does not', () async {
      final h = await makeHarness();
      h.location.first = farFix(2000);
      await h.tour.start();
      h.tour.pause();
      await h.tap('A'); // 主動介紹停著，但正在聽故事
      Future<void> walk(double meters) async {
        await h.tour.tick();
        h.location.controller.add(farFix(meters));
        await h.settle();
        h.now = h.now.add(const Duration(minutes: 6));
        await h.tour.tick();
        await h.settle();
      }

      await walk(1500);
      expect(h.reminder.pausedReminders, 0);
      expect(h.tourApi.listening.last, isFalse); // 介紹還是停著：主機不用準備

      h.stories.pause();
      await walk(1000);
      expect(h.reminder.pausedReminders, 1);

      h.stories.resume(); // 主動介紹也接著了
      h.tour.resume();
      await walk(600);
      expect(h.reminder.pausedReminders, 1);
      h.stories.pause(); // 只有故事停著，介紹也開不了口
      await walk(100);
      expect(h.reminder.pausedReminders, 2);
    });

    test(
      'the pause button on the headphones does not pause the tour',
      () async {
        final h = await makeHarness();
        await h.tour.start();
        await h.tap('A');
        h.remote.controller.add(RemoteCommand.pause);
        await h.settle();
        expect((h.state.paused, h.tourState.paused), (true, false));
      },
    );

    test('ending the tour ends the story', () async {
      final h = await makeHarness();
      await h.tour.start();
      await h.tap('A');
      await h.tour.end();
      expect(h.state.current, isNull);
      expect(h.player.events.last, 'release');
      expect(h.listed, contains('A'));
    });
  });

  group('found in review', () {
    for (final (what, cut) in <(String, void Function(AudioInterruptions))>[
      ('losing the headphones', (i) => i.loseHeadphones()),
      ('a phone call', (i) => i.begin()),
    ]) {
      test(
        '$what while a story downloads: it does not start by itself',
        () async {
          final h = await makeHarness();
          h.api.gates['A-1'] = Completer();
          await h.tap('A');
          cut(h.interruptions);
          h.api.gates['A-1']!.complete();
          await h.settle();

          expect(h.player.played, isEmpty);
          expect(h.state.fetching, isNull);
        },
      );
    }

    test('losing the headphones while the next pick downloads', () async {
      final h = await makeHarness();
      await h.tap('A');
      h.api.gates['C-1'] = Completer();
      await h.tap('C');
      h.interruptions.loseHeadphones();
      h.api.gates['C-1']!.complete();
      await h.settle();

      expect(h.player.played, ['A-1']);
      expect((h.state.current?.place, h.state.paused), ('A', true));
    });

    test(
      'a question before the story sounds: it starts from its beginning',
      () async {
        final h = await makeHarness();
        h.qaApi.answers = [poll(status: AnswerStatus.done)];
        await h.tour.start();
        h.player.positionNow = const Duration(seconds: 70); // 上一段留下來的
        h.api.gates['A-1'] = Completer();
        await h.tap('A');
        await h.qa.press();
        h.api.gates['A-1']!.complete();
        await h.settle();
        h.stories.beginQuestion(); // 還在等著出聲時又按
        expect(h.stories.interrupted, isNull); // 一句都還沒聽到
        h.stories.endQuestion();
        await h.qa.release();
        await h.settle();

        expect(h.player.starts, [Duration.zero]);
      },
    );

    test(
      'the story after an interrupted one starts from its beginning',
      () async {
        final h = await makeHarness();
        await h.tap('A');
        h.player.positionNow = const Duration(seconds: 4);
        h.stories.beginQuestion();
        await h.settle();
        h.stories.endQuestion();
        await h.settle();
        await h.finish();
        expect(h.player.played, ['A-1', 'A-1', 'B-1']);
        expect(h.player.starts.last, Duration.zero);
      },
    );

    test(
      'a cancelled question ending late does not undo the next one',
      () async {
        final h = await makeHarness();
        await h.tap('A');
        h.stories.beginQuestion();
        await h.settle();
        h.stories.beginQuestion(); // 又按住了
        h.stories.endQuestion(); // 上一次的麥克風這時才收好
        await h.settle();
        expect(h.player.played, ['A-1']);
        h.stories.endQuestion();
        await h.settle();
        expect(h.player.played, ['A-1', 'A-1']);
      },
    );

    test('setting off does not wait for the next story to download', () async {
      final h = await makeHarness();
      h.api.gates['B-1'] = Completer(); // 一直沒抓完
      await h.tap('A');
      await h.finish();
      await h.tour.start();

      expect(h.tourState.active, isTrue);
      expect(h.phrases.played, [FixedPhrase.startTour]);
    });

    test('dismissing the next one goes on with the one after it', () async {
      final h = await makeHarness();
      await h.tap('A');
      h.stories.skip(h.state.stories[1]);
      await h.finish();
      expect(h.player.played, ['A-1', 'C-1']);
    });

    test('a next story that failed to download early is tried again', () async {
      final h = await makeHarness();
      h.api.gates['B-1'] = Completer();
      await h.tap('A');
      h.api.downloadError = TourApiException('down');
      h.api.gates['B-1']!.complete();
      await h.settle();
      h.api.downloadError = null; // 網路回來了
      await h.finish();
      expect(h.player.played, ['A-1', 'B-1']);
    });

    test('goes on by age when the story itself left the list', () async {
      final h = await makeHarness();
      h.api.stories = [
        for (final (place, day) in [('A', 3), ('B', 2), ('C', 1)])
          story(place, readyAt: DateTime(2026, 10, day)),
      ];
      await h.stories.refresh();
      await h.tap('B');
      h.api.stories.removeAt(1); // 主機換過聲音：B 換了一份
      await h.stories.refresh();
      await h.finish();
      expect(h.player.played, ['B-1', 'C-1']);
    });

    test('a slow list does not bring back what was heard meanwhile', () async {
      final h = await makeHarness();
      await h.tap('C');
      h.api.listGate = Completer();
      final slow = h.stories.refresh();
      await h.settle();
      await h.finish(); // 聽完、主機也收到了，舊清單才回來
      expect(h.tourApi.played, ['C-1']);
      h.api.stories.removeWhere((s) => s.place == 'C');
      h.api.listGate!.complete();
      await slow;

      expect(h.listed, ['A', 'B']);
    });

    test('nor what the tour told and has not reported yet', () async {
      final h = await makeHarness();
      await h.tour.start();
      await h.narrate(['A']);
      h.tourApi.playedError = TourApiException('down');
      h.narration.finish();
      await h.settle();
      await h.stories.refresh();
      expect(h.listed, ['B', 'C']);
    });

    test(
      'a story stopped by setting off does not delay the first narration',
      () async {
        final h = await makeHarness(minGap: const Duration(minutes: 3));
        await h.tap('A');
        await h.tour.start();
        await h.narrate(['Z']);
        expect(h.narration.played, ['Z']);
      },
    );
  });
}
