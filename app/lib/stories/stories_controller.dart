import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:http/http.dart' as http;

import '../audio/audio_interruptions.dart';
import '../audio/join_wav.dart';
import '../audio/narration_player.dart';
import '../audio/phrase_player.dart';
import '../audio/remote_controls.dart';
import '../diagnostics/app_log.dart';
import '../host/host_connection.dart';
import '../host/host_http.dart';
import '../tour/playback_policy.dart';
import '../tour/resume_point.dart';
import '../tour/tour_controller.dart';
import '../voice/voice_controller.dart';
import 'heard_store.dart';
import 'story_api.dart';

final storyApiProvider = Provider<StoryApi>((ref) {
  final client = http.Client();
  ref.onDispose(client.close);
  return HttpStoryApi(client);
});

/// 故事用自己的播放器：被打斷的介紹才接得回去。
final storyPlayerProvider = Provider<NarrationPlayer>(
  (ref) => throw UnimplementedError('storyPlayerProvider must be overridden'),
);

final storiesProvider = NotifierProvider<StoriesController, StoriesState>(
  StoriesController.new,
);

/// 清單上看得到的：正在主動介紹的那一段不算。
final waitingStoriesProvider = Provider<List<Story>>((ref) {
  // 旅程狀態變了才重算；正在講哪裡不在狀態裡
  ref.watch(tourProvider.select((tour) => (tour.active, tour.nowPlaying)));
  final telling = ref.read(tourProvider.notifier).tellingPlace;
  return [
    for (final story in ref.watch(storiesProvider.select((s) => s.stories)))
      if (story.place != telling) story,
  ];
});

class StoriesState {
  const StoriesState({
    this.stories = const [],
    this.loading = false,
    this.fetching,
    this.current,
    this.paused = false,
    this.error,
  });

  /// 還沒聽的，新的在前。
  final List<Story> stories;
  final bool loading;

  /// 點了、正在下載錄音的故事 id。
  final String? fetching;

  /// 正在播（含暫停、被問題打斷等著接）的故事。
  final Story? current;
  final bool paused;
  final String? error;

  StoriesState copyWith({
    List<Story>? stories,
    bool? loading,
    Object? fetching = _keep,
    Object? current = _keep,
    bool? paused,
    Object? error = _keep,
  }) => StoriesState(
    stories: stories ?? this.stories,
    loading: loading ?? this.loading,
    fetching: identical(fetching, _keep) ? this.fetching : fetching as String?,
    current: identical(current, _keep) ? this.current : current as Story?,
    paused: paused ?? this.paused,
    error: identical(error, _keep) ? this.error : error as String?,
  );
}

const Object _keep = Object();

/// 「還沒聽的故事」：清單以主機為準，點了才下載來播。
///
/// 沒有旅程時播完自動接下一段；旅程中只播點的那一段。播放期間對旅程來說和發問一樣：主動介紹先停、
/// 之後從被打斷的那一句接著播。耳機鍵、鎖定畫面在播放期間由這裡接管。
class StoriesController extends Notifier<StoriesState> {
  static const _tail = Duration(milliseconds: 1200); // 說完之後留一段安靜
  static const _between = Duration(milliseconds: 2500); // 接著播下一段時

  late AppLog _log;
  late HeardStore _heard;
  final _skipped = <String>{}; // 不聽了（可能還在等使用者要不要復原）
  int _refreshes = 0;
  int _fetches = 0; // 每次點播、取消加一
  int _run = 0; // 每次開播、停下加一，讓前一次自己收尾
  Completer<Uint8List?> _over = Completer(); // 這一次播放該收尾了：不必等還在下載的
  Future<void> _performance = Future.value(); // 最近一次播放（含收尾）
  int _questions = 0; // 使用者正在發問、等答案或聽答案；取消後馬上再問，兩次會短暫重疊
  Duration? _resumeAt; // 被問題打斷，答完從這裡接著播
  Duration _from = Duration.zero; // 這一段（下一次）從哪裡開始播
  bool _sounding = false; // 播放器正在播這一段：這時它的位置才算數
  bool _begun = false; // 這一段開始播過了
  Duration? _end; // 這一段講到哪裡結束，之後是安靜
  bool _told = false; // 講完了，在後面的安靜裡被問題打斷
  int _settled = 0; // 主機收下幾次聽完的回報
  Completer<void>? _wake; // 等著可以出聲
  Future<void>? _reporting;
  bool _awaitingHeadphones = false; // 耳機斷線才停的，不是使用者按的

  @override
  StoriesState build() {
    _log = ref.watch(appLogProvider);
    _heard = HeardStore(ref.watch(sharedPreferencesProvider));
    final commands = ref.watch(remoteControlsProvider).commands.listen((
      command,
    ) {
      if (state.current == null) return;
      command == RemoteCommand.pause ? pause() : resume();
    });
    final headphones = ref
        .watch(audioInterruptionsProvider)
        .headphonesLost
        .listen((_) {
          _cancelFetch(); // 抓好了也不能自己從手機喇叭播出來
          final playing = state.current != null && !state.paused;
          pause();
          if (playing) _awaitingHeadphones = true;
        });
    // 來電、Siri：播放器自己會停、會接回來，這裡只讓鎖定畫面的鍵對得上
    final interruptions = ref.watch(audioInterruptionsProvider).changes.listen((
      interrupted,
    ) {
      if (interrupted) _cancelFetch(); // 通話中不能自己開播
      _syncRemote();
    });
    ref.onDispose(() {
      commands.cancel();
      interruptions.cancel();
      headphones.cancel();
      _endRun();
      _fetches++;
      _wakeUp();
    });
    return const StoriesState();
  }

  DateTime get _now => ref.read(clockProvider)();

  bool get _asking => _questions > 0;

  /// 正在播、被問題打斷的故事與接著播的地方：發問時告訴主機他聽到哪裡。
  InterruptedAt? get interrupted {
    final story = state.current, at = _resumeAt;
    if (story == null || at == null || !_begun) return null;
    return (id: story.id, at: at, after: null); // 開場就在錄音裡
  }

  /// 補送聽完的回報，並重讀清單。
  Future<void> refresh() async {
    final generation = ++_refreshes;
    if (!ref.read(settingsProvider).isConfigured) return;
    state = state.copyWith(loading: true);
    await _report();
    if (!ref.mounted || generation != _refreshes) return;
    try {
      List<Story> stories;
      int settled;
      do {
        // 讀的途中主機又收下一段聽完的：讀到的可能是之前的清單，再讀一次
        settled = _settled;
        stories = await ref
            .read(storyApiProvider)
            .list(ref.read(settingsProvider));
        if (!ref.mounted || generation != _refreshes) return;
      } while (settled != _settled);
      state = state.copyWith(
        stories: stories.where(_isWaiting).toList(),
        loading: false,
        error: null,
      );
    } on TourApiException catch (error) {
      debugPrint('讀取故事清單失敗：$error');
      if (!ref.mounted || generation != _refreshes) return;
      state = state.copyWith(loading: false, error: '連不上主機，讀不到清單');
    }
  }

  bool _isWaiting(Story story) =>
      !_heard.contains(story.id) &&
      !_heard.contains(story.place) &&
      !ref.read(tourProvider.notifier).hasUnreported(story.place) &&
      !_skipped.contains(story.id);

  bool _isListed(Story story) =>
      state.stories.any((other) => other.id == story.id);

  /// 點一下：開始播；正在播的就暫停或接著播；正在下載的就取消。
  Future<void> toggle(Story story) async {
    if (state.current?.id == story.id) {
      state.paused ? resume() : pause();
      return;
    }
    final fetch = ++_fetches;
    if (state.fetching == story.id) {
      state = state.copyWith(fetching: null);
      return;
    }
    state = state.copyWith(fetching: story.id, error: null);
    final Uint8List wav;
    try {
      wav = await _download(story);
    } on TourApiException catch (error) {
      if (!ref.mounted || fetch != _fetches) return;
      if (error.statusCode == 404) {
        await refresh(); // 清單舊了：這段重寫過，或在別的地方聽過了
        if (!ref.mounted) return;
      }
      state = state.copyWith(
        fetching: null,
        error: error.statusCode == 404 ? '這段已經不在主機上了' : '下載不了這段：連不上主機',
      );
      return;
    }
    if (!ref.mounted || fetch != _fetches) return;
    state = state.copyWith(fetching: null);
    // 下載的時候，主動介紹剛好開始講這一段
    if (ref.read(tourProvider.notifier).tellingPlace == story.place) return;
    await _perform(story, wav);
  }

  Future<Uint8List> _download(Story story) =>
      ref.read(storyApiProvider).download(ref.read(settingsProvider), story.id);

  Future<void> _perform(Story first, Uint8List wav) async {
    _noteToldAll();
    final run = _endRun();
    final over = _over;
    final tour = ref.read(tourProvider.notifier);
    final player = ref.read(storyPlayerProvider);
    final before = _performance;
    final done = Completer<void>();
    _performance = done.future;
    // 先占住再停前一段：前一段收尾放掉它的占用時，介紹才不會在中間被接回去
    final session = tour.beginStory(first.place);
    _resumeAt = null;
    _rewind();
    state = state.copyWith(current: first, paused: false);
    _syncRemote();
    _wakeUp(); // 前一段可能在等
    try {
      await player.stop(releaseFocus: false);
      await before;
      await _untilAllowed(run);
      if (run != _run) return;
      // 短句與試聽先收完：晚到的收尾會把故事的聲音切斷
      await ref.read(voiceProvider.notifier).stopPreview();
      await _stopPhrase();
      var story = first;
      var bytes = wav;
      while (true) {
        // 先抓好下一段：鎖著螢幕時，兩段之間安靜太久 App 會被系統停住
        final expected = tour.isActive ? null : _after(story);
        final early = expected == null ? null : _prefetch(expected);
        final tail = expected == null ? _tail : _between;
        if (!await _play(run, story, bytes, tail)) return;
        // 播的時候清單可能變了（不聽了、重讀過）：接哪一段現在才決定
        final next = tour.isActive ? null : _after(story);
        reportLater({story.id: _now});
        if (next == null) return;
        var fetched = next.id == expected?.id
            ? await Future.any([early!, over.future])
            : null;
        if (run != _run) return;
        fetched ??= await Future.any([_prefetch(next), over.future]);
        if (run != _run) return;
        if (fetched == null) {
          state = state.copyWith(error: '下載不了下一段：連不上主機');
          return;
        }
        story = next;
        bytes = fetched;
        state = state.copyWith(current: next);
        _syncRemote();
      }
    } finally {
      if (ref.mounted && run == _run) {
        _endRun();
        _resumeAt = null;
        state = state.copyWith(current: null, paused: false);
        // 正在錄音或播答案的話不能放掉聲音；問答結束時會放
        if (!_asking) await player.release();
      }
      if (ref.mounted) tour.endStory(session);
      done.complete();
    }
  }

  /// 播一段，被問題打斷就等答完接著播。播到最後是 true。
  Future<bool> _play(int run, Story story, Uint8List wav, Duration tail) async {
    final player = ref.read(storyPlayerProvider);
    final (:bytes, :end) = withTail(wav, tail);
    _end = end;
    while (true) {
      await _untilAllowed(run);
      if (run != _run) return false;
      final from = _from = _resumeAt ?? _from;
      _resumeAt = null;
      _sounding = _begun = true;
      _log.add('story_start', {'id': story.id, 'from_ms': from.inMilliseconds});
      var completed = false;
      try {
        completed = await player.play(
          bytes,
          title: story.name,
          start: from,
          unitStarts: withEnd(story.unitStarts, end),
          releaseFocus: false,
        );
      } on Exception catch (error) {
        debugPrint('播放故事失敗：$error');
      }
      completed = completed || _told;
      _log.add('story_end', {'id': story.id, 'completed': completed});
      if (run != _run) return false;
      _sounding = false;
      if (completed) {
        _rewind();
        return true;
      }
      if (_resumeAt == null) {
        state = state.copyWith(error: '這段播不下去，再點一次試試');
        return false;
      }
    }
  }

  /// 這一次播放到此為止；回傳新的編號。
  int _endRun() {
    _awaitingHeadphones = false;
    _over.complete(null);
    _over = Completer();
    return ++_run;
  }

  /// 故事講完了，只剩後面的安靜。
  bool get _toldAll {
    final end = _end;
    return _sounding &&
        end != null &&
        ref.read(storyPlayerProvider).position >= end;
  }

  /// 在安靜的時候停下或換一段：算聽過了。
  void _noteToldAll() {
    final story = state.current;
    if (story == null || !_toldAll) return;
    _sounding = false;
    reportLater({story.id: _now});
  }

  /// 換一段：從頭播。
  void _rewind() {
    _from = Duration.zero;
    _sounding = _begun = _told = false;
  }

  void _cancelFetch() {
    _fetches++;
    if (state.fetching != null) state = state.copyWith(fetching: null);
  }

  /// 清單上的下一段；自己已經不在清單上（主機換了一份）時，照準備的先後找。
  Story? _after(Story story) {
    final stories = state.stories;
    final index = stories.indexWhere((other) => other.id == story.id);
    if (index < 0) {
      return stories
          .where((other) => other.readyAt.isBefore(story.readyAt))
          .firstOrNull;
    }
    return stories.elementAtOrNull(index + 1);
  }

  Future<Uint8List?> _prefetch(Story story) async {
    try {
      return await _download(story);
    } on TourApiException catch (error) {
      debugPrint('先抓下一段失敗：$error');
      return null;
    }
  }

  Future<void> _untilAllowed(int run) async {
    while (run == _run && (_asking || state.paused)) {
      await (_wake ??= Completer<void>()).future;
    }
  }

  void _wakeUp() {
    _wake?.complete();
    _wake = null;
  }

  /// 原生端卡住也不能讓故事播不出來，所以最多等 1 秒。
  Future<void> _stopPhrase() => ref
      .read(phrasePlayerProvider)
      .stop()
      .timeout(const Duration(seconds: 1), onTimeout: () {});

  void pause() {
    if (state.current == null || state.paused) return;
    state = state.copyWith(paused: true);
    unawaited(ref.read(storyPlayerProvider).pause());
    _syncRemote();
  }

  void resume() {
    if (state.current == null) return;
    state = state.copyWith(paused: false);
    ref.read(tourProvider.notifier).userWantsSound();
    _goOn();
  }

  /// 故事因為耳機斷線停著，等耳機接回來。
  bool get awaitingHeadphones => _awaitingHeadphones;

  /// 旅程中耳機接回來了：因為斷線才停的故事接著播。沒有旅程時照一般播放器，等使用者按播放。
  void headphonesBack() {
    if (state.current == null || !_awaitingHeadphones) return;
    state = state.copyWith(paused: false);
    _goOn();
  }

  void _goOn() {
    _awaitingHeadphones = false;
    unawaited(ref.read(storyPlayerProvider).resume());
    _syncRemote();
    _wakeUp();
  }

  /// 停下（也取消正在下載的）；完成時已經完全安靜。[releaseFocus] 為 false 時不恢復其他 App 的
  /// 音量（接著還有別的聲音要播）。
  Future<void> stop({bool releaseFocus = true}) async {
    _cancelFetch();
    if (state.current == null) return;
    _noteToldAll();
    _endRun();
    _resumeAt = null;
    state = state.copyWith(current: null, paused: false);
    _wakeUp();
    final player = ref.read(storyPlayerProvider);
    await player.stop(releaseFocus: false);
    await _performance;
    if (releaseFocus && ref.mounted && state.current == null && !_asking) {
      await player.release();
    }
  }

  /// 使用者開始發問：停下、記住從哪一句接著播。
  void beginQuestion() {
    _questions++;
    final story = state.current;
    if (story == null || _resumeAt != null) return;
    final player = ref.read(storyPlayerProvider);
    if (_toldAll) {
      _told = true;
      unawaited(player.stop(releaseFocus: false));
      return;
    }
    // 還沒出聲時，播放器的位置是上一段留下來的
    _resumeAt = _sounding
        ? resumePoint(player.position, story.unitStarts)
        : _from;
    unawaited(player.stop(releaseFocus: false));
  }

  void endQuestion() {
    _questions--;
    _wakeUp();
  }

  /// 不聽了：先從清單拿掉，[undoSkip] 可以放回來，[confirmSkip] 才告訴主機。
  void skip(Story story) {
    _skipped.add(story.id);
    if (state.current?.id == story.id || state.fetching == story.id) {
      unawaited(stop());
    }
    state = state.copyWith(stories: state.stories.where(_isWaiting).toList());
  }

  void undoSkip(Story story) {
    if (!_skipped.remove(story.id) || _isListed(story)) return;
    state = state.copyWith(
      stories: [...state.stories, story]
        ..sort((a, b) => b.readyAt.compareTo(a.readyAt)),
    );
  }

  Future<void> confirmSkip(Story story) async {
    if (!_skipped.contains(story.id)) return;
    try {
      await ref
          .read(storyApiProvider)
          .skip(ref.read(settingsProvider), story.id);
    } on TourApiException catch (error) {
      debugPrint('不聽了沒送到主機，下次開 App 會再列出來：$error');
    }
  }

  /// 主動介紹播完了這裡（旅程自己會回報主機）。
  void toldOnTour(String place) {
    state = state.copyWith(
      stories: state.stories.where((story) => story.place != place).toList(),
    );
  }

  /// 旅程結束了、還沒送達的播完回報：交給這裡之後補送。
  void reportLater(Map<String, DateTime> heard) {
    if (heard.isEmpty) return;
    heard.forEach(_heard.add);
    state = state.copyWith(stories: state.stories.where(_isWaiting).toList());
    unawaited(_report());
  }

  /// 主機收下了：之後讀到的清單才不會再有它。
  void hostKnows() => _settled++;

  /// 一次一個送；送不出去就留著，下次重讀清單時再送。
  Future<void> _report() =>
      _reporting ??= _postHeard().whenComplete(() => _reporting = null);

  Future<void> _postHeard() async {
    while (ref.mounted && _heard.all.isNotEmpty) {
      final MapEntry(key: id, value: at) = _heard.all.entries.first;
      final ago = _now.difference(at);
      try {
        await ref
            .read(tourApiProvider)
            .markPlayed(
              ref.read(settingsProvider),
              id,
              ago: ago.isNegative ? Duration.zero : ago,
            );
      } on TourApiException catch (error) {
        debugPrint('回報聽完失敗（之後再送）：$error');
        return;
      }
      _heard.remove(id);
      hostKnows();
    }
  }

  void _syncRemote() {
    final story = state.current;
    if (story == null) return;
    final interrupted = ref.read(audioInterruptionsProvider).interrupted;
    ref
        .read(remoteControlsProvider)
        .update(
          tourActive: true,
          paused: state.paused || interrupted, // 播放鍵才會是「繼續」
          title: story.name,
        );
  }
}
