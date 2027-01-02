import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:http/http.dart' as http;

import '../audio/fixed_phrase.dart';
import '../audio/narration_player.dart';
import '../audio/phrase_player.dart';
import '../diagnostics/app_log.dart';
import '../host/host_connection.dart';
import '../tour/playback_policy.dart';
import '../tour/tour_api.dart';
import '../stories/stories_controller.dart';
import '../tour/tour_controller.dart';
import '../tour/traveler_state.dart';
import 'compass_source.dart';
import 'photo_source.dart';
import 'qa_api.dart';
import 'recommended_places.dart';
import 'speech_recognizer.dart';

final qaApiProvider = Provider<QaApi>((ref) {
  final client = http.Client();
  ref.onDispose(client.close);
  return HttpQaApi(client);
});

/// 拍照提問用的相機與指南針；模擬器沒有，端到端測試改用固定的假來源（見 main.dart）。
final photoSourceProvider = Provider<PhotoSource>((ref) => CameraPhotoSource());

final compassSourceProvider = Provider<CompassSource>(
  (ref) => FlutterCompassSource(),
);

final speechRecognizerProvider = Provider<SpeechRecognizer>(
  (ref) => SpeechToTextRecognizer(),
);

final questionListenerProvider = Provider<QuestionListener>(
  (ref) => QuestionListener(ref.watch(speechRecognizerProvider)),
);

/// 播答案各段的播放器（和主動介紹的播放器分開，檔名也不同）。
final answerPlayerProvider = Provider<NarrationPlayer>(
  (ref) => throw UnimplementedError('answerPlayerProvider must be overridden'),
);

final qaPollIntervalProvider = Provider<Duration>(
  (ref) => const Duration(milliseconds: 600),
);

/// 問完這麼久還沒有任何一段答案，就補一句「我想想怎麼說比較好」。
final qaSlowAfterProvider = Provider<Duration>(
  (ref) => const Duration(seconds: 8),
);

/// 等答案的上限；主機可能還在做，但使用者不會一直等。
final qaTimeoutProvider = Provider<Duration>(
  (ref) => const Duration(minutes: 2),
);

/// 推薦完問他對哪一家有興趣：安靜這麼久讓他回話，故事才接著播。
final qaReplyWaitProvider = Provider<Duration>(
  (ref) => const Duration(seconds: 12),
);

enum QaPhase {
  idle,
  listening, // 按住中
  photographing, // 相機開著，等使用者拍照
  asking, // 放開了，辨識完成、送出去、等第一段答案
  answering, // 答案的語音已經開始（或排好要播）
}

class QaState {
  const QaState({
    this.phase = QaPhase.idle,
    this.searchingWeb = false,
    this.question,
    this.error,
    this.quotaExhausted = false,
    this.mode,
    this.awaitingReply = false,
  });

  final QaPhase phase;

  /// 主機說 Claude 正在上網查。
  final bool searchingWeb;

  /// 這一題聽到的問題（拍照提問沒有）；讓使用者看得到有沒有聽錯。
  final String? question;

  /// 這一題沒能完成的原因（畫面提示用）；下一次按住說話就清掉。
  final String? error;

  /// Claude 額度用完：畫面提示、不念；下一次發問會再試（主機額度恢復後就會成功）。
  final bool quotaExhausted;

  /// 最近一次實際採用的辨識方式（本機或線上）。
  final RecognitionMode? mode;

  /// 剛問了他一句，正安靜等他按住說話。
  final bool awaitingReply;

  QaState copyWith({
    QaPhase? phase,
    bool? searchingWeb,
    String? question,
    Object? error = _keep,
    bool? quotaExhausted,
    Object? mode = _keep,
  }) => QaState(
    phase: phase ?? this.phase,
    searchingWeb: searchingWeb ?? this.searchingWeb,
    question: question ?? this.question,
    error: identical(error, _keep) ? this.error : error as String?,
    quotaExhausted: quotaExhausted ?? this.quotaExhausted,
    mode: identical(mode, _keep) ? this.mode : mode as RecognitionMode?,
    awaitingReply: awaitingReply,
  );
}

const Object _keep = Object();

final qaProvider = NotifierProvider<QaController, QaState>(QaController.new);

/// 「再多說一點」：主機要在旅程摘要裡帶上剛剛講的那段（設計文件第 8 節）。
bool isMoreRequest(String text) {
  const phrases = ['再多說', '多說一點', '再說一點', '再多講', '多講一點', '再講一點', '說多一點'];
  return phrases.any(text.contains);
}

/// 一次按住說話發問的完整流程：辨識 → 立刻回一句短句 → 送給主機 → 一段一段下載並播出答案。
class QaController extends Notifier<QaState> {
  static const _maxPollFailures = 3;

  late AppLog _log;
  int _generation = 0; // 每次按下、取消加一，讓遲到的非同步結果自己作廢
  RecognitionSession? _session;
  bool _releaseRequested = false; // 麥克風還沒開好就放開了
  bool _holding = false; // 已經通知旅程「正在發問」
  int _openings = 0;
  Future<void> _audio = Future.value(); // 要念、要播的東西排成一列，一件一件來
  // 按下說話那一刻的位置與面對的方向：開車時說完一句話，「這棟」已經在後面了
  PositionFix? _askedAt;
  Future<double?>? _facing;
  Future<void>? _starting; // 最近一次開或收麥克風；沒收乾淨之前，下一次不能開始
  String? _answerId; // 主機已經收下、還在等的答案；放棄時要通知主機
  bool _answerHeard = false; // 這題至少有一段開始播了
  bool _answerLost = false; // 這題有某一段因為連不上而下載不到
  Completer<void>? _audible; // 耳機斷了或通話中：要播的東西等在這裡
  Timer? _replyWait; // 安靜等他回話；這段時間仍然占著，故事不會接著播
  bool _disposed = false;

  @override
  QaState build() {
    _log = ref.watch(appLogProvider);
    ref.onDispose(() {
      _generation++;
      _disposed = true;
      _replyWait?.cancel();
    });
    ref.listen(tourProvider, (previous, next) {
      // 旅程結束：還在進行的發問就不用了
      if ((previous?.active ?? false) &&
          !next.active &&
          state.phase != QaPhase.idle) {
        unawaited(cancel());
      }
      if ((previous?.headphonesLost ?? false) != next.headphonesLost) {
        _onHeadphones(lost: next.headphonesLost);
      }
      if (!_mustWait(next)) {
        _audible?.complete();
        _audible = null;
      }
      final goesOn = (previous?.paused ?? false) && !next.paused; // 按了「繼續介紹」
      if (!next.active || _mustWait(next) || goesOn) _stopWaitingForReply();
    });
    // 他從清單點了一段故事來聽，或按了暫停、繼續：不用再等他回話
    ref.listen(storiesProvider.select((s) => (s.current?.id, s.paused)), (
      _,
      story,
    ) {
      if (story.$1 != null) _stopWaitingForReply();
    });
    return const QaState();
  }

  DateTime get _now => ref.read(clockProvider)();

  /// 耳機斷線：正在播的回答也停在原地，之後的各段等使用者按「繼續介紹」才播。
  void _onHeadphones({required bool lost}) {
    final player = ref.read(answerPlayerProvider);
    if (!lost) {
      // 因為旅程結束而解除的不接著播（cancel 會停掉它）
      if (ref.read(tourProvider).active) unawaited(player.resume());
    } else if (state.phase == QaPhase.asking ||
        state.phase == QaPhase.answering) {
      unawaited(player.pause());
    }
  }

  /// 按下：開始聽。
  Future<void> press() async {
    if (state.phase != QaPhase.idle) return;
    if (!ref.read(tourProvider).active) {
      state = QaState(error: '出發之後才能發問', mode: state.mode);
      return;
    }
    _replyWait?.cancel();
    final generation = ++_generation;
    _releaseRequested = false;
    state = QaState(phase: QaPhase.listening, mode: state.mode);
    _log.add('question', {'kind': 'voice'});
    _askedAt = ref.read(tourProvider.notifier).position;
    // 開車時手機架在車上，用行進方向
    _facing = ref.read(travellingProvider).mode == TravelMode.driving
        ? null
        : _readFacing();
    _hold();
    final started = _start(generation, _starting);
    _starting = started.then<void>((_) {}, onError: (Object _) {});
    final session = await started;
    if (session == null) return; // 失敗已經顯示，或這次已經被取消
    _session = session;
    state = state.copyWith(mode: ref.read(questionListenerProvider).mode);
    if (_releaseRequested) _submitInBackground(generation);
  }

  /// 開麥克風。上一次的錄音還沒收乾淨時先等它：舊的那次回來發現已取消，會對同一個辨識引擎
  /// 呼叫 cancel，不等的話會把新的錄音一起殺掉。回傳 null＝失敗（已顯示）或已被取消。
  Future<RecognitionSession?> _start(
    int generation,
    Future<void>? previous,
  ) async {
    if (previous != null) await previous;
    if (generation != _generation) return null;
    // 短句還在念的話先停下、放掉聲音：念完才放的話會把錄音切斷
    await _stopPhrase();
    if (generation != _generation) return null;
    final RecognitionSession session;
    try {
      session = await ref.read(questionListenerProvider).start();
    } on SpeechPermissionDenied {
      _fail(generation, '需要麥克風與語音辨識的權限，請到「設定」開啟');
      return null;
    } on RecognitionFailed catch (error) {
      _fail(generation, '語音辨識失敗：${error.message}');
      return null;
    } on Exception catch (error) {
      debugPrint('開始聽失敗：$error');
      _fail(generation, '無法開始聽，再試一次');
      return null;
    }
    if (generation != _generation) {
      await session.cancel(); // 等麥克風的時候已經取消了
      return null;
    }
    return session;
  }

  /// 停下短句。原生端卡住也不能讓麥克風打不開、或讓取消停不下答案，所以最多等 1 秒。
  Future<void> _stopPhrase() => ref
      .read(phrasePlayerProvider)
      .stop()
      .timeout(const Duration(seconds: 1), onTimeout: () {});

  /// 放開：問完了。辨識、送出、等答案、播答案都在背景進行，這裡立刻回來。
  Future<void> release() async {
    if (state.phase != QaPhase.listening) return;
    if (_session == null) {
      _releaseRequested = true; // 麥克風開好之後馬上送出
      return;
    }
    _submitInBackground(_generation);
  }

  /// 放棄這次發問（旅程結束、離開畫面）：丟掉錄音、停止播放、不再輪詢。
  ///
  /// 畫面馬上回到待命；介紹等麥克風收好、聲音放掉之後才接著播，不然剛接回來就被切斷。
  Future<void> cancel() async {
    _log.add('question_cancelled');
    final generation = ++_generation;
    final session = _session;
    _session = null;
    _releaseRequested = false;
    // 這次的占用由這裡放開：收麥克風的途中使用者可能又按住說話，那一次自己另外占
    final held = _holding;
    _holding = false;
    state = QaState(mode: state.mode);
    final answerId = _answerId;
    _answerId = null;
    if (answerId != null) _abandon(answerId);
    try {
      // 下一次開麥克風也要等這次收好：是同一個辨識引擎，不等的話新的錄音會一起被關掉
      final away = _starting = _putAway(session, _starting);
      // 原生端卡住也不能讓介紹永遠不接著播，所以這裡最多等 1 秒
      await away.timeout(const Duration(seconds: 1), onTimeout: () {});
      if (_disposed) return;
      await _stopPhrase();
      if (_disposed) return;
      final player = ref.read(answerPlayerProvider);
      await player.stop();
      // 答案各段不釋放 focus；被取消時要補上，不然其他 App 會一直被壓低。
      // 又開始問了就不放：會切斷新的錄音，那一次結束時會放
      if (generation == _generation) await player.release();
    } finally {
      if (held && !_disposed) _letGo();
    }
  }

  /// 收掉麥克風；還沒開好的，等它開好、自己收掉（見 [_start]）。收不完的最多等 1 秒，之後才能再發問。
  Future<void> _putAway(
    RecognitionSession? session,
    Future<void>? starting,
  ) async {
    try {
      await session?.cancel().timeout(
        const Duration(seconds: 1),
        onTimeout: () {},
      );
    } catch (error) {
      debugPrint('收麥克風失敗：$error');
    }
    await starting;
  }

  void _submitInBackground(int generation) =>
      _inBackground(generation, () => _submit(generation));

  void _inBackground(int generation, Future<void> Function() flow) {
    unawaited(
      flow().catchError((Object error, StackTrace stack) {
        // 任何沒料到的錯都不能讓畫面卡在「處理中」
        debugPrint('發問流程出錯：$error\n$stack');
        _fail(generation, '這題出了點問題，再問一次看看');
      }),
    );
  }

  Future<void> _submit(int generation) async {
    final session = _session!;
    _session = null;
    state = state.copyWith(phase: QaPhase.asking);
    // 放開的當下就回一句：讓人知道有聽到、在處理，不用等辨識的最終結果（最久要等幾秒）。
    // 麥克風已經停了，不會把這句錄進去。
    _sayOpening();
    String heard;
    try {
      heard = (await session.finish()).trim();
    } on Exception catch (error) {
      debugPrint('結束辨識失敗：$error');
      heard = '';
    }
    if (generation != _generation) return;
    if (heard.isEmpty) {
      _fail(generation, '沒聽清楚，再說一次');
      return;
    }
    state = state.copyWith(question: heard);
    final facing = await _facing;
    if (generation != _generation) return;
    await _send(
      generation,
      '問題送不出去',
      (position) => ref
          .read(qaApiProvider)
          .ask(
            ref.read(settingsProvider),
            heard,
            position,
            ref.read(travellingProvider),
            more: isMoreRequest(heard),
            facing: facing,
            interrupted: _interrupted,
          ),
      from: _askedAt,
    );
  }

  /// 拍照提問：開相機 → 讀指南針 → 回一句短句 → 連照片送給主機 → 之後和一般問答一樣聽答案。
  /// 使用者取消拍照就安靜結束（暫停的介紹接著播）。開相機之後的流程在背景進行，這裡立刻回來。
  Future<void> askWithPhoto() async {
    if (state.phase != QaPhase.idle) return;
    if (!ref.read(tourProvider).active) {
      state = QaState(error: '出發之後才能發問', mode: state.mode);
      return;
    }
    _replyWait?.cancel();
    final generation = ++_generation;
    state = QaState(phase: QaPhase.photographing, mode: state.mode);
    _log.add('question', {'kind': 'photo'});
    _hold(); // 相機一開，正在播的介紹就先停下（也不要讓新的介紹蓋過拍照）
    _inBackground(generation, () => _photoFlow(generation));
  }

  Future<void> _photoFlow(int generation) async {
    final Uint8List? photo;
    try {
      photo = await ref.read(photoSourceProvider).take();
    } on PhotoUnavailable catch (error) {
      _fail(generation, error.message);
      return;
    }
    if (generation != _generation) return;
    if (photo == null) {
      unawaited(_finish(generation)); // 使用者取消：沒有發生過這件事
      return;
    }
    // 照片拍完、手機還對著那個東西：這時讀指南針
    final compass = await ref.read(compassSourceProvider).cameraHeading();
    if (generation != _generation) return;
    state = state.copyWith(phase: QaPhase.asking);
    _sayOpening();
    await _send(
      generation,
      '照片送不出去',
      (position) => ref
          .read(qaApiProvider)
          .askPhoto(
            ref.read(settingsProvider),
            '這是什麼？',
            position,
            ref.read(travellingProvider),
            photo!,
            compassHeading: compass,
            interrupted: _interrupted,
          ),
    );
  }

  /// 指南針只是輔助，壞了也要能發問。
  Future<double?> _readFacing() async {
    try {
      return await ref.read(compassSourceProvider).facing();
    } catch (error) {
      debugPrint('讀不到手機方向：$error');
      return null;
    }
  }

  /// 把問題送給主機並開始聽答案；[send] 回傳答案的 id，[from] 是問的時候在哪裡（沒有就用現在的）。
  Future<void> _send(
    int generation,
    String failure,
    Future<String> Function(PositionFix position) send, {
    PositionFix? from,
  }) async {
    final tour = ref.read(tourProvider.notifier);
    final position = from ?? tour.position;
    if (position == null) {
      _fail(generation, '還沒有定位，等一下再問');
      return;
    }
    final String id;
    try {
      id = await send(position);
    } on TourApiException catch (error) {
      _hostFailed(generation, error, failure);
      return;
    }
    if (generation != _generation) {
      _abandon(id); // 等主機回應的時候已經取消了：這題主機已經開始做，要請它停
      return;
    }
    tour.noteHostReached();
    _answerId = id;
    await _follow(generation, id);
  }

  /// 通知主機這個答案不要了。送不到也沒關係（主機最多多做一個答案），所以不等、不報錯。
  void _abandon(String id) {
    if (_disposed) return;
    unawaited(
      ref.read(qaApiProvider).cancel(ref.read(settingsProvider), id).catchError(
        (Object error) {
          debugPrint('通知主機放棄答案失敗：$error');
        },
      ),
    );
  }

  void _sayOpening() {
    final opening = _openings.isEven
        ? FixedPhrase.thinkingLookup
        : FixedPhrase.thinkingGoodQuestion;
    _openings++;
    _say(opening);
  }

  /// 輪詢答案：出現一段就下載一段、排進播放；等不到時補短句；結束時整理畫面。
  Future<void> _follow(int generation, String id) async {
    _answerHeard = false;
    _answerLost = false;
    final asked = _now;
    final timeout = ref.read(qaTimeoutProvider);
    final slowAfter = ref.read(qaSlowAfterProvider);
    final queued = <int>{};
    var failures = 0;
    var saidSlow = false;
    var saidWeb = false;
    var notedPlaces = false;
    final driving = ref.read(travellingProvider).mode == TravelMode.driving;

    while (true) {
      final AnswerPoll poll;
      try {
        poll = await ref
            .read(qaApiProvider)
            .answer(ref.read(settingsProvider), id);
      } on TourApiException catch (error) {
        if (generation != _generation) return;
        failures++;
        // 主機明確拒絕（4xx，含 404＝已經沒有這題）重試沒有用；連不上或 5xx 多試幾次
        if (!_isOutage(error) || failures >= _maxPollFailures) {
          _hostFailed(generation, error, '等不到答案');
          return;
        }
        await _pause();
        if (generation != _generation) return;
        continue;
      }
      if (generation != _generation) return;
      failures = 0;
      ref.read(tourProvider.notifier).noteHostReached();

      for (final segment in poll.segments) {
        if (queued.add(segment.index)) {
          _queueSegment(generation, id, segment.index);
          state = state.copyWith(phase: QaPhase.answering);
        }
      }
      if (!notedPlaces &&
          (poll.places.isNotEmpty || poll.invitesReply) &&
          poll.text.isNotEmpty) {
        notedPlaces = true;
        ref
            .read(recommendedPlacesProvider.notifier)
            .note(poll, driving: driving);
      }
      if (poll.searchingWeb && !state.searchingWeb) {
        state = state.copyWith(searchingWeb: true);
      }
      final silent = queued.isEmpty; // 還沒有任何答案的語音，才需要用短句填空檔
      if (silent && poll.searchingWeb && !saidWeb) {
        saidWeb = true;
        _say(FixedPhrase.thinkingWeb);
      }
      if (silent &&
          !saidWeb &&
          !saidSlow &&
          _now.difference(asked) >= slowAfter) {
        saidSlow = true;
        _say(FixedPhrase.thinkingHowToPutIt);
      }

      if (poll.status != AnswerStatus.answering) {
        await _audio;
        _conclude(generation, poll);
        return;
      }
      if (_now.difference(asked) > timeout) {
        await _audio;
        if (generation != _generation) return;
        _abandon(id);
        _fail(generation, '答案等太久了，先不等了');
        return;
      }
      await _pause();
      if (generation != _generation) return;
    }
  }

  void _queueSegment(int generation, String id, int index) {
    final download = _download(generation, id, index); // 先開始下載，輪到它播時多半已經好了
    _enqueue(generation, () async {
      final bytes = await download;
      await _untilAudible(generation); // 下載的時候耳機可能斷線、電話可能進來
      if (bytes == null || generation != _generation) return;
      _answerHeard = true;
      _log.add('answer_play_start', {'index': index, 'bytes': bytes.length});
      final completed = await ref
          .read(answerPlayerProvider)
          // 各段之間不釋放：其他 App 的音量先壓著，整個答案播完才恢復
          // 被來電打斷就從這一段的開頭接著播（主機沒給段內各句的起點）
          .play(bytes, title: '回答', unitStarts: const [0], releaseFocus: false);
      _log.add('answer_play_end', {'index': index, 'completed': completed});
    });
  }

  /// 失敗回傳 null（這一段就跳過）。404＝主機已經沒有這段；其他失敗算一次斷線。
  Future<Uint8List?> _download(int generation, String id, int index) async {
    try {
      return await ref
          .read(qaApiProvider)
          .downloadSegment(ref.read(settingsProvider), id, index);
    } on TourApiException catch (error) {
      debugPrint('下載答案第 $index 段失敗：$error');
      if (_isOutage(error) && generation == _generation) {
        _answerLost = true;
        ref.read(tourProvider.notifier).noteHostFailed();
      }
      return null;
    }
  }

  void _conclude(int generation, AnswerPoll poll) {
    if (generation != _generation) return;
    final reason = poll.reason;
    final failed = poll.status == AnswerStatus.failed;
    if (!failed && !_answerHeard && _answerLost) {
      _failUnreachable(generation, '答案下載不了：連不上主機');
      return;
    }
    unawaited(
      _finish(
        generation,
        error: failed && reason != 'quota' ? _failureText(reason) : null,
        quotaExhausted: failed && reason == 'quota',
        invitesReply: !failed && _answerHeard && poll.invitesReply,
      ),
    );
  }

  static String _failureText(String? reason) => switch (reason) {
    'llm_budget' => '這一趟的 Claude 次數用完了，這題沒辦法回答。到設定調高再問',
    'llm_total' => 'Claude 的總次數用完了，這題沒辦法回答。到設定調高再問',
    'forbidden_model' => '主機拒絕使用不允許的模型，這題沒辦法回答',
    'no_audio' => '這題的答案沒能合成語音，再問一次看看',
    _ => '這題沒能回答，再問一次看看',
  };

  /// 主機有回應、只是拒絕這個請求（404＝沒有這一段／這一題，例如重啟過；400、401、413…）：
  /// 不算斷線，只在畫面顯示。算斷線的是沒有回應（連不上、逾時）與 5xx。
  static bool _isOutage(TourApiException error) {
    final code = error.statusCode;
    return code == null || code >= 500;
  }

  static bool _isGone(TourApiException error) => error.statusCode == 404;

  void _hostFailed(int generation, TourApiException error, String what) {
    if (generation != _generation) return;
    if (!_isOutage(error)) {
      _fail(
        generation,
        _isGone(error) ? '$what：主機已經沒有這一題' : '$what：主機回應 ${error.statusCode}',
      );
      return;
    }
    // 和輪詢失敗一樣記一次失敗（退避重試）
    ref.read(tourProvider.notifier).noteHostFailed();
    final code = error.statusCode;
    _failUnreachable(
      generation,
      code == null ? '$what：連不上主機' : '$what：主機回應 $code',
    );
  }

  /// 這題因為連不上而失敗：使用者問了就要聽得到回應（手機可能已經放回口袋），每題都念，
  /// 不受背景提示的一分鐘與十分鐘限制。取消或旅程結束就不念（[_enqueue] 會略過）；
  /// 耳機斷了或通話中也不念，只顯示在畫面上。
  void _failUnreachable(int generation, String message) {
    if (!_mustWait(ref.read(tourProvider))) {
      _enqueue(generation, () async {
        ref.read(tourProvider.notifier).noteUnreachableSaid();
        await ref
            .read(phrasePlayerProvider)
            .play(FixedPhrase.hostUnreachable, releaseFocus: false);
      });
    }
    _fail(generation, message);
  }

  void _fail(int generation, String message) =>
      unawaited(_finish(generation, error: message));

  /// 收尾：回到待命、恢復其他 App 的音量、讓暫停的介紹接著播。
  /// 還在念的短句（例如「好，我來查一下」）先念完，不然提早失敗時介紹會和它疊在一起。
  Future<void> _finish(
    int generation, {
    String? error,
    bool quotaExhausted = false,
    bool invitesReply = false,
  }) async {
    if (generation != _generation) return;
    await _audio;
    if (generation != _generation) return;
    _log.add('question_end', {
      'error': ?error,
      if (quotaExhausted) 'quota': true,
    });
    unawaited(ref.read(answerPlayerProvider).release());
    final tour = ref.read(tourProvider);
    final waits = invitesReply && tour.active && !_mustWait(tour);
    if (!waits) _unhold();
    _session = null;
    _answerId = null;
    state = QaState(
      error: error,
      quotaExhausted: quotaExhausted,
      mode: state.mode,
      awaitingReply: waits,
    );
    if (waits) {
      _replyWait = Timer(ref.read(qaReplyWaitProvider), _stopWaitingForReply);
    }
  }

  /// 他沒有要回話，或不適合再等：故事接著播。按住說話不走這裡，會直接接手這次的占用。
  void _stopWaitingForReply() {
    _replyWait?.cancel();
    if (!state.awaitingReply) return;
    state = QaState(mode: state.mode);
    _unhold();
  }

  // 短句不釋放 focus：後面緊接著是答案，整個答案播完才由答案播放器一次恢復其他 App 的音量
  void _say(FixedPhrase phrase) => _enqueue(
    _generation,
    () => ref.read(phrasePlayerProvider).play(phrase, releaseFocus: false),
  );

  void _enqueue(int generation, Future<void> Function() task) {
    _audio = _audio.then((_) async {
      await _untilAudible(generation);
      if (generation != _generation) return;
      try {
        await task();
      } catch (error) {
        // 連 Error 也要接住：否則這一列會永遠是失敗狀態，之後每個答案都沒聲音
        debugPrint('播放答案時出錯：$error');
      }
    });
  }

  static bool _mustWait(TourState tour) =>
      tour.headphonesLost || tour.audioInterrupted;

  /// 耳機斷線等使用者按繼續、通話中等通話結束。
  Future<void> _untilAudible(int generation) async {
    while (generation == _generation && _mustWait(ref.read(tourProvider))) {
      await (_audible ??= Completer<void>()).future;
    }
  }

  Future<void> _pause() =>
      Future<void>.delayed(ref.read(qaPollIntervalProvider));

  /// 這一題打斷了哪一段：清單上的故事優先（它先打斷了介紹）。
  InterruptedAt? get _interrupted =>
      ref.read(storiesProvider.notifier).interrupted ??
      ref.read(tourProvider.notifier).interruptedNarration;

  void _hold() {
    if (_holding) return;
    _holding = true;
    ref.read(storiesProvider.notifier).beginQuestion();
    ref.read(tourProvider.notifier).beginQuestion();
  }

  void _unhold() {
    if (!_holding) return;
    _holding = false;
    _letGo();
  }

  void _letGo() {
    ref.read(storiesProvider.notifier).endQuestion();
    ref.read(tourProvider.notifier).endQuestion();
  }
}
