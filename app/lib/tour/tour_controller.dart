import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:http/http.dart' as http;

import '../audio/audio_interruptions.dart';
import '../audio/fixed_phrase.dart';
import '../audio/join_wav.dart';
import '../audio/narration_player.dart';
import '../audio/phrase_player.dart';
import '../audio/remote_controls.dart';
import '../diagnostics/app_log.dart';
import '../host/host_connection.dart';
import '../stories/stories_controller.dart';
import '../voice/voice_controller.dart';
import 'geo.dart';
import 'host_reachability.dart';
import 'location_permission.dart';
import 'location_source.dart';
import 'playback_policy.dart';
import 'position_filter.dart';
import 'ride_detector.dart';
import 'speed_meter.dart';
import 'resume_point.dart';
import 'stop_reminder.dart';
import 'tour_api.dart';
import 'traveler_state.dart';
import 'trip_store.dart';

final tourApiProvider = Provider<TourApi>((ref) {
  final client = http.Client();
  ref.onDispose(client.close);
  return HttpTourApi(client);
});

final locationSourceProvider = Provider<LocationSource>(
  (ref) =>
      throw UnimplementedError('locationSourceProvider must be overridden'),
);

final narrationPlayerProvider = Provider<NarrationPlayer>(
  (ref) =>
      throw UnimplementedError('narrationPlayerProvider must be overridden'),
);

final remoteControlsProvider = Provider<RemoteControls>(
  (ref) =>
      throw UnimplementedError('remoteControlsProvider must be overridden'),
);

final clockProvider = Provider<DateTime Function()>((ref) => DateTime.now);

/// 照目前選的走路／開車決定什麼時候講；旅程中切換了，下一次評估就用新的。
/// 兩段介紹之間的最短間隔預設走路 90 秒、開車 30 秒；開發時可用
/// `--dart-define=MIN_GAP_SECONDS=…` 調整（兩種都用它）。
final playbackPolicyProvider = Provider<PlaybackPolicy>(
  (ref) => switch (ref.watch(travellingProvider.select((t) => t.mode))) {
    TravelMode.walking => const PlaybackPolicy(
      minGap: Duration(
        seconds: int.fromEnvironment('MIN_GAP_SECONDS', defaultValue: 90),
      ),
    ),
    TravelMode.driving => const PlaybackPolicy.driving(
      minGap: Duration(
        seconds: int.fromEnvironment('MIN_GAP_SECONDS', defaultValue: 30),
      ),
    ),
  },
);

final tourTickIntervalProvider = Provider<Duration>(
  (ref) => const Duration(seconds: 5),
);

/// 剛聽完前一段、這一段抓好就要講了：最多等銜接句這麼久。
final linkWaitProvider = Provider<Duration>((_) => const Duration(seconds: 5));

final locationReportIntervalProvider = Provider<Duration>(
  (ref) => const Duration(seconds: 10),
);

final travelerStoreProvider = Provider<TravelerStore>(
  (ref) => TravelerStore(ref.watch(sharedPreferencesProvider)),
);

final travelerProvider = NotifierProvider<TravelerNotifier, TravelerState>(
  TravelerNotifier.new,
);

class TravelerNotifier extends Notifier<TravelerState> {
  @override
  TravelerState build() => ref.watch(travelerStoreProvider).load();

  Future<void> save(TravelerState value) async {
    await ref.read(travelerStoreProvider).save(value);
    state = value;
  }
}

/// 從定位看出正在搭車（[RideDetector]）；由旅程控制器更新。
final ridingProvider = NotifierProvider<RidingNotifier, bool>(
  RidingNotifier.new,
);

class RidingNotifier extends Notifier<bool> {
  @override
  bool build() => false;

  void set({required bool riding}) => state = riding;
}

/// 實際上怎麼移動：選了走路、但正在搭車時，當作開車（講與準備的規則、告訴主機的都用這個）。
/// 使用者選的本身不動，下車就恢復。
final travellingProvider = Provider<TravelerState>(
  (ref) => _travelling(ref.watch(travelerProvider), ref.watch(ridingProvider)),
);

TravelerState _travelling(TravelerState chosen, bool riding) =>
    riding ? chosen.copyWith(mode: TravelMode.driving) : chosen;

class TourState {
  const TourState({
    this.active = false,
    this.paused = false,
    this.headphonesLost = false,
    this.audioInterrupted = false,
    this.nowPlaying,
    this.placeAngle,
    this.stoppedReason,
    this.error,
    this.summary,
    this.locationAccess = LocationAccess.always,
    this.voiceChanging = false,
    this.locationPoor = false,
    this.resumed = false,
  });

  final bool active;

  /// 使用者按了暫停鍵：主動介紹暫停，繼續之前不會開始新的。
  final bool paused;

  /// 耳機斷線才停下來的：按繼續之前任何聲音（含回答）都不播，免得從喇叭出來。
  final bool headphonesLost;

  /// 被系統中斷（來電、Siri 或別的 App）：等結束，或使用者按繼續。
  final bool audioInterrupted;
  final String? nowPlaying;

  /// 正在介紹的景點在行進方向的哪一邊（度，右邊是正的）；還不知道行進方向時是 null。
  final double? placeAngle;

  /// 主機停止準備的原因（`quota` 等）；畫面提示用，不念出來。
  final String? stoppedReason;
  final String? error;

  /// 上一趟結束時主機回報的用量摘要；下一次出發就清掉。
  final TourSummary? summary;

  /// 這一趟拿到的定位權限程度；不是「永遠」時畫面會提醒鎖定螢幕可能收不到位置。
  final LocationAccess locationAccess;

  /// 旅程中換了聲音、新聲音的介紹還沒開始：畫面提示「這段播完就換，下一段準備中…」。
  final bool voiceChanging;

  /// 定位一直太粗、沒有採用：畫面提示，也說明怎麼打開「精確位置」。
  final bool locationPoor;

  /// App 重開後自動接續的，還沒開始介紹：畫面說明為什麼已經在旅程中。
  final bool resumed;

  TourState copyWith({
    bool? active,
    bool? paused,
    bool? headphonesLost,
    bool? audioInterrupted,
    Object? nowPlaying = _keep,
    Object? placeAngle = _keep,
    Object? stoppedReason = _keep,
    Object? error = _keep,
    Object? summary = _keep,
    LocationAccess? locationAccess,
    bool? voiceChanging,
    bool? locationPoor,
    bool? resumed,
  }) => TourState(
    active: active ?? this.active,
    paused: paused ?? this.paused,
    headphonesLost: headphonesLost ?? this.headphonesLost,
    audioInterrupted: audioInterrupted ?? this.audioInterrupted,
    nowPlaying: identical(nowPlaying, _keep)
        ? this.nowPlaying
        : nowPlaying as String?,
    placeAngle: identical(placeAngle, _keep)
        ? this.placeAngle
        : placeAngle as double?,
    stoppedReason: identical(stoppedReason, _keep)
        ? this.stoppedReason
        : stoppedReason as String?,
    error: identical(error, _keep) ? this.error : error as String?,
    summary: identical(summary, _keep) ? this.summary : summary as TourSummary?,
    locationAccess: locationAccess ?? this.locationAccess,
    voiceChanging: voiceChanging ?? this.voiceChanging,
    locationPoor: locationPoor ?? this.locationPoor,
    resumed: resumed ?? this.resumed,
  );
}

const Object _keep = Object();

/// 換聲音時告訴主機的播放狀況，見 [TourController.playbackReport]。
typedef PlaybackReport = ({
  String? playingId,
  List<String> playedIds,
  Map<String, Duration> playedAgo,
});

final tourProvider = NotifierProvider<TourController, TourState>(
  TourController.new,
);

/// 一趟旅程在手機端的流程：回報位置、問主機有什麼準備好了、依時機規則播放。
class TourController extends Notifier<TourState> {
  late AppLog _log;
  late AudioInterruptions _interruptions;
  late TripStore _trips;
  late StopReminder _reminder;
  int _session = 0; // 每次出發／結束加一，讓遲到的非同步結果自己作廢
  StreamSubscription<RawFix>? _positions;
  Timer? _timer;
  var _heading = HeadingTracker();
  var _course = HeadingTracker(minMoveM: 40);
  var _rides = RideDetector();
  var _speed = SpeedMeter();
  var _filter = PositionFilter();
  PositionFix? _position; // 最近一筆採用的定位
  bool _startPending = false; // 已經出發，但還沒有夠準的位置可以告訴主機
  DateTime? _lastReportAt;
  bool _hostKnowsCompany = false; // 主機最近一次知道的：有沒有別人一起聽
  DateTime? _lastFinishedAt;
  int _cursor = 0;
  bool _busy = false;
  bool _speaking = false; // 正在念短句：念完之前不開始介紹
  var _host = HostReachability();

  DateTime? _aliveNotedAt; // 上次記下「App 還在跑」
  static const _noteAliveEvery = Duration(minutes: 1);
  static const _remindAfter = Duration(minutes: 3); // App 停掉後最多這麼久就提醒
  bool _speaker = false; // 使用者就是用手機喇叭聽的
  // 耳機斷線才停的（不是使用者按的）：接回來就接著講。使用者問過問題之後，畫面不再寫耳機斷線，這裡仍記著
  bool _awaitingHeadphones = false;
  bool _checkingHeadphones = false;

  DateTime? _quietSince; // 從什麼時候起停著、不會自己出聲
  PositionFix? _quietFrom;
  bool _resting = false; // 停了 [_restAfter] 以上：當作沒在聽，主機先不準備
  bool? _toldResting = false; // 最近一次這樣告訴主機；null＝沒收到回應，不知道送到了沒
  bool _pausedReminded = false;
  static const _restAfter = Duration(minutes: 5);
  static const _remindAfterWalkingM = 300.0; // 停著卻走了這麼遠：多半不知道停著

  Future<TourSummary?>? _ending; // 正在把「結束」送給主機
  Future<void>? _starting; // 正在向主機出發

  final _unreportedPlayed = <String, DateTime>{}; // 播完了、還沒成功告訴主機的 → 播完的時間
  static const _maxUnreportedPlayed = 20;
  Future<void>? _reportingPlayed; // 正在回報播完的
  bool _polling = false; // 輪詢逾時比 tick 間隔長，不讓它們疊在一起
  final _queue = <QueuedNarration>[];
  final _audio = <String, _Audio>{}; // 佇列裡每一段的音檔：抓好了才輪得到它播
  final _farFixes = <String, int>{}; // 佇列裡的介紹連續幾筆定位都太遠
  static const _farFixesToDrop = 3; // 一兩筆可能只是漂移
  final _setAside = <QueuedNarration>[]; // 走遠了收起來的：走回來再抓一次音檔
  final _seen = <String>{};
  // 這趟自動播完的 → 哪一份稿子、什麼時候播完（新的在後）
  final _heard = <String, ({String? version, DateTime at})>{};
  static const _justHeardFor = Duration(minutes: 30); // 這麼久以內才能說「剛剛」
  static const _newAreaM = 5000.0; // 離上次交代位置這麼遠，就再交代一次
  NarrationInfo? _placed; // 這趟最近一次交代「大概在哪裡」的是哪一段
  static const _linkGap = Duration(milliseconds: 750); // 銜接句與故事之間
  static const _tail = Duration(milliseconds: 1200); // 說完之後留一段安靜
  // 使用者正在發問、等答案或聽答案、試聽、聽清單上的故事：不開始新的主動介紹。
  // 每個占用都會自己放開，所以出發／結束時不歸零：歸零的話，上一趟晚到的放開會扣掉這一趟的
  int _questionHolds = 0;
  int _storyHolds = 0; // 其中幾個是清單上的故事：耳機鍵與鎖定畫面由它接管
  final _ownChoice = <String>{}; // 使用者自己從清單點來聽的地方：這趟不再自動講
  // 使用者點了新聲音、還沒換好或失敗：不開始任何介紹（正在播的照常播完）。
  // 跟著換聲音的請求走、不跟旅程走，所以出發／結束時不歸零：切換途中重新出發，
  // 新的這趟在換好之前也不會開播，換好時就不會有這趟的回報被當成已隨切換送出
  int _voiceHolds = 0;
  _Playing? _playing; // 正在播（含使用者暫停中、或被問題打斷等著接續）的介紹
  _Interrupted? _interrupted; // 被問題打斷、等答完從那一句的開頭接著播

  /// 佇列裡的介紹該是哪個聲音（聲音鍵）；舊主機沒有聲音鍵時是 null（什麼都收）。
  String? _voiceKey;
  // 每換一次聲音、或多了別人一起聽就加一，讓換之前送出的請求自己作廢
  int _switches = 0;

  @override
  TourState build() {
    _log = ref.watch(appLogProvider);
    _trips = ref.watch(tripStoreProvider);
    _reminder = ref.watch(stopReminderProvider);
    final remote = ref.watch(remoteControlsProvider);
    final commands = remote.commands.listen((command) {
      if (!state.active || _storyHolds > 0) return;
      switch (command) {
        case RemoteCommand.pause:
          pause();
        case RemoteCommand.play:
          resume();
      }
    });
    _interruptions = ref.watch(audioInterruptionsProvider);
    final headphones = _interruptions.headphonesLost.listen(
      (_) => _onHeadphonesLost(),
    );
    final interruptions = _interruptions.changes.listen(_onInterruption);
    ref.listen(travelerProvider, (before, now) {
      if (now.inCompany && before?.inCompany == false) _someoneJoined();
    });
    ref.onDispose(() {
      commands.cancel();
      headphones.cancel();
      interruptions.cancel();
      _cancelWatching();
    });
    return const TourState();
  }

  DateTime get _now => ref.read(clockProvider)();

  /// 最近一次定位；問答要把它連同問題一起送給主機。還沒出發或還沒定位時是 null。
  PositionFix? get position => _position?.at(_now);

  /// 被問題打斷、答完會接著播的介紹，與從哪裡接著播；沒有就是 null。問答要告訴主機他聽到哪裡。
  InterruptedAt? get interruptedNarration {
    final interrupted = _interrupted;
    if (interrupted == null) return null;
    // 主機只知道故事本身多長：扣掉前面先說的那一句，另外告訴它是哪一句
    final inStory = interrupted.resumeAt - interrupted.playing.clip.lead;
    return (
      id: interrupted.playing.item.info.id,
      at: inStory.isNegative ? Duration.zero : inStory,
      after: interrupted.playing.clip.after,
    );
  }

  /// 使用者開始發問：正在播的介紹先停下、記住位置，到 [endQuestion] 之前不開始新的主動介紹
  /// （也不念「連不上主機」），免得蓋過答案。答完從被打斷的那一句的開頭接著播。
  /// 可以疊加，每個 begin 都要有對應的 end。
  void beginQuestion() {
    _questionHolds++;
    // 使用者自己開口問、按試聽：知道會從手機出聲。主動介紹仍然暫停著
    if (state.headphonesLost) state = state.copyWith(headphonesLost: false);
    if (_questionHolds == 1) unawaited(_interruptNarration());
    _interruptions.end(); // 使用者要聽：系統沒通知中斷結束也不再等
  }

  void endQuestion() {
    if (_questionHolds > 0) _questionHolds--;
    if (_questionHolds == 0) _evaluate();
  }

  bool get isActive => state.active;

  /// 正在介紹（或被打斷、等著接）的地方。
  String? get tellingPlace => (_playing ?? _interrupted?.playing)?.item.info.id;

  /// 播完了、主機還不知道的。
  bool hasUnreported(String place) => _unreportedPlayed.containsKey(place);

  /// 使用者從清單點了 [place] 的故事：和發問一樣，介紹先停下，到 [endStory] 才接著播。
  /// 回傳值結束時還給 [endStory]。
  int beginStory(String place) {
    _storyHolds++;
    beginQuestion();
    if (!state.active) return _session;
    _ownChoice.add(place);
    for (final item in _queue.where((q) => q.info.id == place).toList()) {
      _drop(item, 'own_choice');
    }
    _setAside.removeWhere((item) => item.info.id == place);
    return _session;
  }

  void endStory(int session) {
    _storyHolds--;
    // 剛聽完一段：下一段介紹照平常的間隔。因為出發才停的不算
    if (session == _session) _lastFinishedAt = _now;
    if (_storyHolds == 0) _syncRemote();
    endQuestion();
  }

  /// 使用者按了繼續聽故事：耳機斷線後的「等他按繼續」、系統中斷都算結束。
  void userWantsSound() {
    if (state.headphonesLost) resume();
    _interruptions.end();
  }

  /// 問答連不上主機：和輪詢失敗一樣記一次失敗（退避重試，持續連不上才念「連不上」）。
  void noteHostFailed() => _onHostFailed(_session);

  /// 問答自己念了「連不上」：背景的提示把它算進間隔，不緊接著再念一次。
  void noteUnreachableSaid() => _host.announced(_now);

  /// 問答連上了主機：結束斷線，安靜恢復。
  void noteHostReached() => _onHostReached();

  /// 使用者點了新聲音：換好（[useVoice]）或失敗之前，不開始任何舊聲音的介紹，被問題打斷的也先不接。
  /// 正在播的照常播完。可以疊加（切換中又點了別的），每個 hold 都要有對應的 [releaseVoiceSwitch]。
  void holdForVoiceSwitch() => _voiceHolds++;

  void releaseVoiceSwitch() {
    if (_voiceHolds > 0) _voiceHolds--;
    if (_voiceHolds == 0) _evaluate();
  }

  /// 換聲音的請求要帶的：正在播、會用舊聲音播完的那段（主機不必重做），以及主機該先記成講過的
  /// （播完了還沒送達的回報，加上被問題打斷、換了聲音就不再接續的那段）。
  PlaybackReport get playbackReport {
    final playing = _playing;
    final interrupted = _interrupted?.playing;
    return (
      playingId:
          playing == null || playing.finished || identical(playing, interrupted)
          ? null
          : playing.item.info.id,
      playedIds: [..._unreportedPlayed.keys, ?interrupted?.item.info.id],
      playedAgo: _unreportedPlayed.map((id, at) => MapEntry(id, _since(at))),
    );
  }

  /// 使用者換了聲音、主機已經換成這個聲音（聲音鍵）：旅程中提示「這段播完就換，下一段準備中…」。
  /// [reported] 是隨換聲音的請求送出、主機已記成講過的（[playbackReport] 的 playedIds）。
  void useVoice(String key, {List<String> reported = const []}) {
    _unreportedPlayed.removeWhere((id, _) => reported.contains(id));
    ref.read(storiesProvider.notifier).hostKnows();
    _saveTrip();
    if (key == _voiceKey) return;
    _switchTo(key, reported: reported);
    if (state.active) state = state.copyWith(voiceChanging: true);
  }

  /// 佇列裡別的聲音的介紹丟掉（正在播的那段照常播完），也不再算「看過」，
  /// 主機用新聲音重做的同一個景點（同一個 id）才進得來。被問題打斷的那段不接續、算講過。
  void _switchTo(String key, {List<String> reported = const []}) {
    _voiceKey = key;
    _switches++;
    if (!state.active) return;
    _dropInterrupted(reported);
    for (final item in _queue.where((q) => !_inCurrentVoice(q.info)).toList()) {
      _drop(item, 'voice_changed');
      _seen.remove(item.info.id);
    }
    _setAside.removeWhere((item) {
      if (_inCurrentVoice(item.info)) return false;
      _seen.remove(item.info.id);
      return true;
    });
  }

  /// 一個人時做的可能不適合大家一起聽：還沒播的都丟掉，主機會用新的狀態重新準備（id 可能相同）。
  /// 正在播的照常播完；丟掉的還在「還沒聽的故事」裡，由使用者自己點。
  void _someoneJoined() {
    if (!state.active) return;
    _switches++;
    // 剛才就是為大家做的留著：只切到「一個人」一下子，主機不知道，不會重做
    bool alone(QueuedNarration item) => item.info.forCompany != true;
    for (final item in _queue.where(alone).toList()) {
      _drop(item, 'in_company');
      _seen.remove(item.info.id);
    }
    for (final item in _setAside.where(alone)) {
      _seen.remove(item.info.id);
    }
    _setAside.removeWhere(alone);
    final position = _position;
    if (position != null) _reportNow(position);
  }

  /// 換了聲音：被打斷的舊聲音介紹不接著講（也不用新聲音重講），當作講完了。
  /// 主機還不知道的（打斷時換聲音的請求已經送出）照一般播完回報。
  void _dropInterrupted(List<String> reported) {
    final interrupted = _interrupted;
    if (interrupted == null) return;
    _interrupted = null;
    final playing = interrupted.playing;
    final id = playing.item.info.id;
    _logDropped(playing.item, 'voice_changed');
    if (!reported.contains(id)) _notePlayed(id, _session);
    // 被打斷時 _playClip 刻意沒收尾（還在「講」這一段）：替它收尾，下一段才開得了
    _finishPlaying(playing);
  }

  bool _inCurrentVoice(NarrationInfo info) =>
      info.voice == null || _voiceKey == null || info.voice == _voiceKey;

  /// 旅程中主機的聲音和 App 記的不同（例如換聲音的回應沒收到）：跟上主機，補下載它的短句。
  void _followHost(String key) {
    _switchTo(key);
    if (ref.read(voiceProvider).current?.key != key) {
      unawaited(ref.read(voiceProvider.notifier).refresh());
    }
  }

  Future<void> start() async {
    if (state.active) return;
    final settings = ref.read(settingsProvider);
    if (!settings.isConfigured) {
      state = state.copyWith(error: '尚未設定主機位址');
      return;
    }
    final location = ref.read(locationSourceProvider);
    if (!await location.ensurePermission()) {
      state = state.copyWith(error: '需要定位權限才能出發');
      return;
    }
    final first = await location.current();
    if (first == null) {
      state = state.copyWith(error: '拿不到目前位置');
      return;
    }
    if (state.active) return; // 等定位的時候已經接續了上一趟

    final session = ++_session;
    _resetTour();
    _voiceKey = ref.read(voiceProvider).current?.key;
    final fix = _accept(first);
    if (fix == null) {
      // 剛打開定位時第一筆常常很粗。照常出發，等有夠準的位置再告訴主機（tick）
      _startPending = true;
    } else {
      try {
        await _startOnHost(fix);
      } on TourApiException catch (error) {
        state = state.copyWith(error: '連不上主機：${error.message}');
        return;
      }
    }
    if (session != _session) return; // 等待期間已經結束或重新出發
    // 正在聽的故事停好了才念短句：晚到的收尾會把短句切斷
    await ref.read(storiesProvider.notifier).stop(releaseFocus: false);
    if (session != _session) return;

    _interruptions.end(); // 上一次的中斷可能沒有通知結束
    _lastReportAt = fix?.time;
    _speaker = false;
    _log.add('tour_start', {'location_access': location.access.name});
    _run(
      TourState(
        active: true,
        locationAccess: location.access,
        locationPoor: _filter.poor,
      ),
    );
    unawaited(_noteSpeaker());
    unawaited(_say(FixedPhrase.startTour));
    unawaited(_reminder.askPermission()); // 已經出發了才問，不擋出發；不允許也沒關係
  }

  /// 進入旅程：開始聽位置、定時問主機，並記住這一趟還開著。
  void _run(TourState started) {
    state = started;
    _syncRemote();
    _positions = ref.read(locationSourceProvider).positions().listen(_onRawFix);
    _timer = Timer.periodic(ref.read(tourTickIntervalProvider), (_) => tick());
    _noteAlive();
  }

  /// App 被系統關掉後重開：不到 2 小時、沒按過結束，就接著走同一趟。
  ///
  /// 只在使用者打開 App（到前景）時呼叫：接續之後會自己出聲，不能趁背景時發生。使用者沒有按出發，
  /// 所以安靜地接（不念短句）；使用者按過暫停的維持暫停，原本戴耳機、現在只剩喇叭的，等他戴上
  /// 或按繼續。
  /// 不必連得上主機：有了位置、連上之後才告訴它，主機用同一個 2 小時規則認出是同一趟。
  Future<void> resumeTrip() async {
    final trip = _trips.load();
    if (trip == null || state.active) return;
    final away = _now.difference(trip.aliveAt);
    if (away >= TripStore.resumeWindow) {
      _log.add('trip_expired', {'away_s': away.inSeconds});
      ref.read(storiesProvider.notifier).reportLater(trip.heard);
      _forgetTrip();
      return;
    }
    if (!ref.read(settingsProvider).isConfigured) return;
    final session = _session;
    final access = await ref.read(locationSourceProvider).refreshAccess();
    final onSpeaker = await _interruptions.onPhoneSpeaker;
    if (session != _session || state.active) return; // 期間已經出發或接續了
    if (!access.canTrack) {
      state = state.copyWith(error: '需要定位權限才能接續剛才的旅程');
      return;
    }
    final headphonesGone =
        onSpeaker && (!trip.speaker || trip.awaitingHeadphones);
    final userPaused = trip.paused && !trip.awaitingHeadphones;
    _session++;
    unawaited(ref.read(storiesProvider.notifier).stop());
    _resetTour();
    _voiceKey = ref.read(voiceProvider).current?.key;
    _startPending = true;
    _speaker = trip.speaker;
    _awaitingHeadphones = headphonesGone && !userPaused;
    _resting = userPaused || headphonesGone; // 開 App 只是看一眼的話，不必先準備
    _unreportedPlayed.addAll(trip.heard);
    _seen.addAll(trip.heard.keys); // 主機不知道講過了，可能又準備一次
    _log.add('trip_resumed', {
      'away_s': away.inSeconds,
      'paused': trip.paused,
      'headphones_gone': headphonesGone,
      'location_access': access.name,
    });
    unawaited(_reminder.cancel()); // 已經顯示的提醒收掉
    _run(
      TourState(
        active: true,
        resumed: true,
        paused: userPaused || headphonesGone,
        headphonesLost: headphonesGone,
        locationAccess: access,
      ),
    );
  }

  /// 記下 App 還在跑（重開時算隔了多久），並把「旅程停住了」的提醒往後延。
  void _noteAlive() {
    _aliveNotedAt = _now;
    _saveTrip();
    unawaited(_reminder.postpone(_now.add(_remindAfter)));
  }

  void _saveTrip() {
    if (!state.active) return;
    _trips.save(
      OpenTrip(
        aliveAt: _aliveNotedAt ?? _now,
        paused: state.paused,
        awaitingHeadphones: _awaitingHeadphones,
        speaker: _speaker,
        heard: _unreportedPlayed,
      ),
    );
  }

  void _forgetTrip() {
    _trips.clear();
    unawaited(_reminder.cancel());
  }

  /// 使用者自己按的（出發、繼續）當下從哪裡出聲，就是他要的。
  Future<void> _noteSpeaker() async {
    final session = _session;
    final speaker = await _interruptions.onPhoneSpeaker;
    if (!ref.mounted || session != _session || !state.active) return;
    _speaker = speaker;
    _saveTrip();
  }

  /// 沒戴耳機出發、途中才戴上：改記成戴耳機聽。只往這個方向改——戴著耳機時忽然讀到喇叭，
  /// 不代表使用者要用喇叭聽。
  Future<void> _noteHeadphones() async {
    if (!_speaker || _silenced) return;
    final session = _session;
    final onSpeaker = await _interruptions.onPhoneSpeaker;
    if (!ref.mounted || session != _session || onSpeaker) return;
    _speaker = false;
    _saveTrip();
  }

  /// 向主機出發。上一趟的「結束」還沒送達就先補送，不然主機會把這趟當成接續、次數也不重算。
  Future<void> _startOnHost(PositionFix fix) async {
    final session = _session;
    if (_pendingEndAge() != null) {
      try {
        await _sendEnd();
      } on TourApiException catch (error) {
        // 主機收到但拒絕：不能因此永遠出不了門
        if (error.statusCode == null) rethrow;
        debugPrint('主機不收上一趟的結束：$error');
      }
      if (session != _session) return; // 等的時候按了結束：這一趟不必開始了
    }
    final resting = _resting;
    final traveler = _travellingNow;
    final starting = _starting = ref
        .read(tourApiProvider)
        .start(
          ref.read(settingsProvider),
          fix.at(_now),
          traveler,
          listening: !resting,
        );
    try {
      await starting;
    } finally {
      if (identical(_starting, starting)) _starting = null;
    }
    // 已經是新的一趟：再補送會把它結束掉。等的時候又按了結束的話，那個記號是這一趟的，要留著
    if (session != _session) return;
    _trips.endPendingSince = null;
    _toldResting = resting;
    _hostKnowsCompany = traveler.inCompany;
  }

  /// 「結束」按下多久了還沒送達；沒有要補送的是 null。
  /// 超過 2 小時的不必送：主機下次出發時會自己替那一趟收尾，時間也算得比較準。
  Duration? _pendingEndAge() {
    final since = _trips.endPendingSince;
    if (since == null) return null;
    final age = _now.difference(since);
    if (age < TripStore.resumeWindow) return age;
    _log.add('end_expired', {'late_s': age.inSeconds});
    _trips.endPendingSince = null;
    return null;
  }

  /// 同時只送一次：按結束後馬上又出發，也要等這一次有結果。
  Future<TourSummary?> _sendEnd() =>
      _ending ??= _postEnd().whenComplete(() => _ending = null);

  Future<TourSummary?> _postEnd() async {
    // 「出發」還在路上：等它有結果再送，不然主機先收到結束、再收到出發，會留著一趟沒結束的
    try {
      await _starting;
    } on TourApiException {
      // 沒送成也一樣要送結束：主機可能收到了，只是回應沒回來
    }
    if (_trips.endPendingSince == null) return null; // 等的時候已經是新的一趟
    final summary = await ref
        .read(tourApiProvider)
        .end(ref.read(settingsProvider));
    _trips.endPendingSince = null;
    return summary;
  }

  /// 連上主機時補送沒送達的「結束」。用量摘要不顯示：主機算到收到為止，走了多久會不對。
  Future<void> sendPendingEnd() async {
    final age = _pendingEndAge();
    if (age == null) return;
    try {
      await _sendEnd();
      _log.add('end_delivered_late', {'late_s': age.inSeconds});
    } on TourApiException catch (error) {
      _log.add('end_undelivered', _failure(error));
    }
  }

  /// App 回到前景：使用者可能剛到「設定」把定位改成「永遠」，重讀一次讓畫面的提醒跟上。
  Future<void> refreshLocationAccess() async {
    if (!state.active) return;
    final session = _session;
    final access = await ref.read(locationSourceProvider).refreshAccess();
    if (session == _session && state.active) {
      state = state.copyWith(locationAccess: access);
    }
  }

  Future<void> end() async {
    if (!state.active) return;
    _log.add('tour_end', {'queued': _queue.length});
    // 先記下再送：送到一半 App 被關掉，重開後既不接續、也會補送
    _trips.endPendingSince = _now;
    _forgetTrip();
    _session++;
    _cancelWatching();
    final stories = ref.read(storiesProvider.notifier);
    final playing = _playing;
    if (playing != null && _toldAll(playing)) {
      playing.finished = true; // 只剩後面的安靜：算聽過
      _unreportedPlayed[playing.item.info.id] = _now;
    }
    stories.reportLater(_unreportedPlayed);
    _resetTour();
    state = const TourState();
    _syncRemote();
    await stories.stop();
    await ref.read(narrationPlayerProvider).stop();
    try {
      final summary = await _sendEnd();
      if (!state.active) state = state.copyWith(summary: summary);
    } on TourApiException catch (error) {
      // 連上主機後、或下次出發前補送
      _log.add('end_undelivered', _failure(error));
    }
  }

  void pause() {
    if (!state.active || state.paused) return;
    _log.add('tour_pause');
    state = state.copyWith(paused: true);
    unawaited(ref.read(narrationPlayerProvider).pause());
    _syncRemote();
    _saveTrip();
  }

  /// 系統中斷（來電、Siri）：看得到在等；結束後，正在播的由播放器接著播，其餘重新評估。
  void _onInterruption(bool began) {
    if (!state.active) return;
    state = state.copyWith(audioInterrupted: began);
    _syncRemote();
    if (!began) _evaluate();
  }

  /// 使用者暫停中或系統中斷中：不開始任何聲音。
  bool get _silenced => state.paused || state.audioInterrupted;

  /// 耳機斷線：看得到地暫停，等耳機接回來，或使用者按繼續（就是要用喇叭聽）。
  void _onHeadphonesLost() {
    if (!state.active) return;
    if (!state.paused) _awaitingHeadphones = true; // 使用者自己先按的暫停不算
    pause();
    state = state.copyWith(headphonesLost: true);
  }

  void resume() {
    if (!state.active || !_silenced) return;
    _log.add('tour_resume');
    state = state.copyWith(paused: false, headphonesLost: false);
    _interruptions.end(); // iOS 不保證會通知中斷結束：以使用者說的為準
    _goOn();
    unawaited(_noteSpeaker());
  }

  void _goOn() {
    _awaitingHeadphones = false;
    unawaited(ref.read(narrationPlayerProvider).resume());
    _syncRemote();
    _saveTrip();
    _watchQuiet();
    _evaluate();
  }

  /// 因為耳機斷線才停的：耳機接回來就接著講。手機通常在口袋裡，等人按繼續的話會整趟安靜（#123）。
  ///
  /// 每次 tick 問一次現在從哪裡出聲，不靠系統的接上通知：耳機被別的裝置搶走又回來時不一定有。
  Future<void> _checkHeadphonesBack() async {
    bool waiting() =>
        _awaitingHeadphones ||
        state.headphonesLost ||
        ref.read(storiesProvider.notifier).awaitingHeadphones;
    if (!waiting() || _checkingHeadphones) return;
    _checkingHeadphones = true;
    final session = _session;
    try {
      final onSpeaker = await _interruptions.onPhoneSpeaker;
      if (!ref.mounted || session != _session || onSpeaker) return;
      if (!waiting()) return; // 等的時候使用者按了繼續
      _log.add('headphones_back');
      _speaker = false;
      // 使用者自己先按的介紹暫停不解除；因為斷線才停的故事、回答照樣接著播
      final wasTelling = _awaitingHeadphones;
      state = state.copyWith(
        paused: wasTelling ? false : null,
        headphonesLost: false,
      );
      ref.read(storiesProvider.notifier).headphonesBack();
      if (wasTelling) _goOn(); // 通話中的話，結束後才會出聲
    } finally {
      _checkingHeadphones = false;
    }
  }

  /// 停著、不會自己出聲多久了：久了就告訴主機先別準備，人還在走就提醒一次。
  void _watchQuiet() {
    final story = ref.read(storiesProvider);
    final hasStory = story.current != null;
    // 暫停中的故事也擋著介紹
    if (!_silenced && !(hasStory && story.paused)) return _endQuiet();
    final position = _position;
    final from = _quietFrom ??= position;
    final since = _quietSince ??= _now;
    if (_now.difference(since) < _restAfter) return;
    _resting = true;
    _tellListening();
    // 正在聽故事就不必提醒
    if (hasStory && !story.paused && !state.audioInterrupted) return;
    if (_pausedReminded || from == null || position == null) return;
    final walked = haversineM(from.lat, from.lon, position.lat, position.lon);
    if (walked < _remindAfterWalkingM) return;
    _pausedReminded = true;
    _log.add('paused_reminder', {
      'quiet_s': _now.difference(since).inSeconds,
      'headphones': _awaitingHeadphones,
    });
    unawaited(_reminder.remindPaused());
  }

  /// 次數用完時提醒一次；調高之後收掉，下次再用完再提醒。
  void _noteOutOfCalls(String? stoppedReason) {
    final out = isOutOfCalls(stoppedReason);
    if (out == isOutOfCalls(state.stoppedReason)) return;
    unawaited(out ? _reminder.remindOutOfCalls() : _reminder.clearOutOfCalls());
  }

  void _endQuiet() {
    _quietSince = _quietFrom = null;
    if (_pausedReminded) unawaited(_reminder.clearPaused());
    _pausedReminded = false;
    _resting = false;
    _tellListening(); // 又在聽了：馬上準備這附近的
  }

  /// 有沒有在聽和主機知道的不同就馬上說，不等下一筆定位：人可能站著不動。沒送到的下次再送。
  void _tellListening() {
    final position = _position;
    if (position == null || !_host.reachable) return;
    if (_toldResting != _resting) _reportNow(position);
  }

  /// 問主機有什麼新的準備好了，然後看現在該不該播。
  ///
  /// 連不上主機時照退避間隔重試；已經下載好的介紹仍照常評估播放。
  Future<void> tick() async {
    if (!state.active) return;
    final noted = _aliveNotedAt;
    if (noted == null || _now.difference(noted) >= _noteAliveEvery) {
      _noteAlive();
      unawaited(_noteHeadphones());
    }
    unawaited(_checkHeadphonesBack());
    _watchQuiet();
    _noteRiding(); // 下車後停著不動，不會有新的定位
    final session = _session;
    if (!_polling && _host.canTry(_now)) {
      _polling = true;
      try {
        if (!await _poll(session)) return;
      } finally {
        if (session == _session) _polling = false;
      }
    }
    if (session != _session) return;
    final position = _position;
    // 停著切換成開車時不會有新的定位：在這裡也看一次有沒有該拿回來的
    if (position != null) _takeBack(position);
    _tellAboutCompany();
    _fetchAudio();
    _evaluate();
  }

  /// 多了別人一起聽，主機卻還不知道（回報沒送到、或出發途中才改的）：人站著不動就沒有新的回報，
  /// 主機會一直照一個人的準備。
  void _tellAboutCompany() {
    final position = _position;
    if (position == null || _hostKnowsCompany || !_host.canTry(_now)) return;
    if (!ref.read(travelerProvider).inCompany) return;
    final last = _lastReportAt;
    final every = ref.read(locationReportIntervalProvider);
    if (last != null && _now.difference(last) < every) return;
    _reportNow(position);
  }

  /// 回傳 false 代表這一輪已處理完畢（例如主機重新開始），不必再評估播放。
  Future<bool> _poll(int session) async {
    final settings = ref.read(settingsProvider);
    final switches = _switches;
    try {
      final poll = await ref
          .read(tourApiProvider)
          .poll(settings, after: _cursor);
      if (session != _session) return false;
      _log.add('poll', {
        'ok': true,
        'active': poll.active,
        'preparing': poll.preparing,
        'stopped_reason': ?poll.stoppedReason,
        'new': poll.narrations.length,
        'queued': _queue.length,
      });
      _onHostReached();
      unawaited(_reportPlayed(session)); // 連得上了：把之前送不出去的補送
      // 換聲音（或多了別人一起聽）之前送出的：裡面可能有不能播的介紹、或把聲音拉回去。不採用，游標不動，下一輪重抓
      if (switches != _switches) return true;
      _noteOutOfCalls(poll.stoppedReason);
      state = state.copyWith(stoppedReason: poll.stoppedReason);
      if (!poll.active || _startPending) {
        await _restartOnHost(session);
        return false;
      }
      final voice = poll.voice;
      if (voice != null && voice != _voiceKey) _followHost(voice);
      for (final info in poll.narrations) {
        if (info.seq > _cursor) _cursor = info.seq;
        // 換聲音之前做好的：主機會用新聲音重做（同一個 id、新的 seq）
        if (!_inCurrentVoice(info)) continue;
        // 主機還不知道有別人時做的：它知道之後會重新準備（同一個 id、新的 seq）
        if (info.forCompany == false && ref.read(travelerProvider).inCompany) {
          continue;
        }
        if (_ownChoice.contains(info.id)) continue;
        if (_replace(info)) continue;
        if (_seen.add(info.id)) {
          _log.add('narration_ready', {
            'id': info.id,
            'name': info.name,
            'lat': info.lat,
            'lon': info.lon,
          });
          _enqueue(QueuedNarration(info, _now));
        }
      }
    } on TourApiException catch (error) {
      _log.add('poll', {'ok': false, ..._failure(error)});
      _onHostFailed(session);
    }
    return true;
  }

  void _onHostFailed(int session) {
    if (session == _session && _host.recordFailure(_now)) {
      _log.add('host_link', {'reachable': false});
    }
  }

  static Map<String, Object?> _failure(TourApiException error) => {
    'status': ?error.statusCode,
    'error': error.message,
  };

  /// 連上主機：恢復是安靜的（不念），並把斷線期間沒送出的最新位置補報。
  void _onHostReached() {
    if (!_host.recordSuccess()) return;
    _log.add('host_link', {'reachable': true});
    for (final audio in _audio.values) {
      audio.retryAt = null; // 沒抓到的不必等完間隔
    }
    final position = _position;
    if (position != null) _reportNow(position);
  }

  void _reportNow(PositionFix fix) {
    if (_startPending) return; // 主機還不知道這一趟：出發時會帶上位置
    final now = _now;
    _lastReportAt = now;
    unawaited(_report(fix.at(now)));
  }

  Future<void> _restartOnHost(int session) async {
    final position = _position;
    if (position == null) return;
    // 出發會讓主機忘掉已發布的介紹：App 關掉之前播完、還沒回報的要先送，才記得成講過
    await _reportPlayed(session);
    if (session != _session) return;
    try {
      await _startOnHost(position);
      if (session != _session) return;
      _startPending = false;
      _cursor = 0; // 主機重新開始計數
    } on TourApiException catch (error) {
      debugPrint('重新通知主機出發失敗：$error');
    }
  }

  /// 佇列裡還沒有音檔的就去抓；連不上主機時等它回來再說。
  void _fetchAudio() {
    if (!_host.canTry(_now)) return;
    for (final MapEntry(key: id, value: audio) in _audio.entries.toList()) {
      final retryAt = audio.retryAt;
      if (audio.bytes != null || audio.downloading) continue;
      if (retryAt != null && _now.isBefore(retryAt)) continue;
      unawaited(_download(id, audio));
    }
  }

  /// 失敗了隔一陣子再抓。不算斷線：檔案大、訊號弱時抓不完很平常，連不連得上看輪詢。
  /// 404 是主機還在、只是這段已經不存在（例如主機重啟過）：直接丟掉。
  Future<void> _download(String id, _Audio audio) async {
    audio.downloading = true;
    final elapsed = Stopwatch()..start();
    // 還是佇列裡的那一份：等的時候可能已經丟掉、換了聲音重做、或換了一趟
    bool wanted() => identical(_audio[id], audio);
    try {
      final bytes = await ref
          .read(tourApiProvider)
          .downloadAudio(ref.read(settingsProvider), id);
      _log.add('download', {
        'id': id,
        'ok': true,
        'bytes': bytes.length,
        'ms': elapsed.elapsedMilliseconds,
      });
      if (wanted()) await _downloadLinks(id, audio);
      audio.bytes = bytes; // 已經丟掉的那一份也無妨：沒有人會再用它
      _onHostReached();
      _evaluate(); // 人可能已經在景點旁邊等著了
    } on TourApiException catch (error) {
      final gone = error.statusCode == 404;
      final retryIn = gone || !wanted() ? null : audio.failed(_now);
      _log.add('download', {
        'id': id,
        'ok': false,
        'ms': elapsed.elapsedMilliseconds,
        ..._failure(error),
        'retry_in_s': ?retryIn?.inSeconds,
      });
      if (gone && wanted()) {
        _drop(_queue.firstWhere((q) => q.info.id == id), 'gone');
        // 主機之後若重新發布同一個 id（例如換聲音重做），要進得來
        _seen.remove(id);
      }
    } finally {
      audio.downloading = false;
    }
  }

  /// 抓銜接句與開場句，抓不到就算了。先抓現在開播會用到的那一句，只等它一下；其他的慢慢抓。
  Future<void> _downloadLinks(String id, _Audio audio) async {
    final info = _queue.firstWhere((item) => item.info.id == id).info;
    final first = _openingsFor(info).firstOrNull;
    final others = [
      for (final link in info.links)
        if (link.after != first) link.after,
    ];
    final fetching = _fetchLinks(info, audio, [?first]);
    unawaited(fetching.then((_) => _fetchLinks(info, audio, others)));
    if (first != null) {
      await fetching.timeout(ref.read(linkWaitProvider), onTimeout: () {});
    }
  }

  Future<void> _fetchLinks(
    NarrationInfo info,
    _Audio audio,
    List<String> wanted,
  ) async {
    final id = info.id;
    for (final after in wanted) {
      if (!identical(_audio[id], audio)) return; // 開播了，或已經丟掉
      try {
        audio.links[after] = await ref
            .read(tourApiProvider)
            .downloadAudio(ref.read(settingsProvider), id, after: after);
        _log.add('download', {'id': id, 'after': after, 'ok': true});
      } on TourApiException catch (error) {
        _log.add('download', {
          'id': id,
          'after': after,
          'ok': false,
          ..._failure(error),
        });
      }
    }
  }

  /// 這句接的那一份稿子，這趟剛聽完。
  bool _justHeard(NarrationLink link) {
    final heard = _heard[link.after];
    return heard != null &&
        heard.version == link.version &&
        _since(heard.at) <= _justHeardFor;
  }

  /// 現在開播的話，故事前面可以先說哪一句，最合適的在前：剛聽完的裡面最近一段的銜接句，
  /// 再來是開場句。這趟的第一段、或離上次交代位置已經很遠，才交代大概在哪裡；每段都報會很煩。
  List<String> _openingsFor(NarrationInfo info) {
    final has = {for (final link in info.links) link.after};
    final linked = {
      for (final link in info.links.where(_justHeard)) link.after,
    };
    final placed = _placed;
    final newArea =
        placed == null ||
        haversineM(placed.lat, placed.lon, info.lat, info.lon) > _newAreaM;
    const near = NarrationLink.near, far = NarrationLink.far;
    return [
      ..._heard.keys.toList().reversed.where(linked.contains),
      ...(newArea ? [far, near] : [near, far]).where(has.contains),
    ];
  }

  /// 開播時決定前面接哪一句。
  _Clip _clipFor(QueuedNarration item, _Audio audio) {
    final clip = _withLink(item, audio);
    final (:bytes, :end) = withTail(clip.bytes, _tail);
    return _Clip(
      bytes,
      unitStarts: clip.unitStarts,
      lead: clip.lead,
      after: clip.after,
      end: end,
    );
  }

  _Clip _withLink(QueuedNarration item, _Audio audio) {
    final story = audio.bytes!;
    final unitStarts = item.info.unitStarts;
    for (final after in _openingsFor(item.info)) {
      final link = audio.links[after];
      if (link == null) continue;
      final joined = joinWav(link, story, gap: _linkGap);
      if (joined == null) continue;
      final lead = joined.lead.inMicroseconds / Duration.microsecondsPerSecond;
      return _Clip(
        joined.bytes,
        // 不知道各句在哪時維持空的：被打斷就從打斷的位置接
        unitStarts: unitStarts.isEmpty
            ? const []
            : [0, for (final start in unitStarts) lead + start],
        lead: joined.lead,
        after: after,
      );
    }
    return _Clip(story, unitStarts: unitStarts);
  }

  void _onRawFix(RawFix raw) {
    if (!state.active) return;
    final fix = _accept(raw);
    if (state.locationPoor != _filter.poor) {
      state = state.copyWith(locationPoor: _filter.poor);
    }
    if (_filter.poor && state.placeAngle != null) {
      state = state.copyWith(placeAngle: null);
    }
    if (fix == null) return;
    final playing = _playing;
    if (playing != null) {
      state = state.copyWith(placeAngle: _angleTo(playing.item.info));
    }
    _sortByDistance(fix);
    final lastReport = _lastReportAt;
    if (_host.reachable &&
        (lastReport == null ||
            fix.time.difference(lastReport) >=
                ref.read(locationReportIntervalProvider))) {
      _reportNow(fix);
    }
    _evaluate();
  }

  PlaybackPolicy get _policy =>
      ref.read(playbackPolicyProvider).at(_position?.speedKmh);

  /// 太遠的收起來（音檔放掉，也不再重抓）、走回來的放回佇列。
  void _sortByDistance(PositionFix fix) {
    final policy = _policy;
    for (final item in _queue.toList()) {
      final id = item.info.id;
      if (!policy.isTooFar(item.info, fix)) {
        _farFixes.remove(id);
      } else if ((_farFixes[id] = (_farFixes[id] ?? 0) + 1) >=
          _farFixesToDrop) {
        _drop(item, 'too_far');
        _setAside.add(item);
      }
    }
    _takeBack(fix);
  }

  /// 收起來的裡面，回到附近的放回佇列。
  void _takeBack(PositionFix fix) {
    final policy = _policy;
    final back = _setAside.where((i) => policy.isBack(i.info, fix)).toList();
    for (final item in back) {
      _setAside.remove(item);
      _log.add('narration_back', {'id': item.info.id});
      _enqueue(item);
    }
  }

  /// 主機又送來手上（佇列裡或收起來的）那一段：換成新的，不管舊的過期了沒。
  /// 舊的還沒過期、音檔也一樣（主機重啟後重新發布）就沿用，不再抓一次。
  /// 正在播或播過的不在這裡，照樣不收。
  bool _replace(NarrationInfo info) {
    for (final items in [_queue, _setAside]) {
      final index = items.indexWhere((item) => item.info.id == info.id);
      if (index < 0) continue;
      final old = items[index];
      final sameAudio = !old.isStale(_now) && old.info.hasSameAudio(info);
      items[index] = QueuedNarration(info, _now);
      if (identical(items, _queue) && !sameAudio) _audio[info.id] = _Audio();
      _log.add('narration_replaced', {'id': info.id, 'same_audio': sameAudio});
      return true;
    }
    return false;
  }

  void _enqueue(QueuedNarration item) {
    _queue.add(item);
    _audio[item.info.id] = _Audio();
  }

  /// 稿子過期的丟掉（收起來的也算），也不再算「看過」：主機會為還在附近的重寫一份，id 相同。
  void _dropStale() {
    final now = _now;
    final stale = [..._queue, ..._setAside].where((i) => i.isStale(now));
    for (final item in stale.toList()) {
      _drop(item, 'too_old');
      _setAside.remove(item);
      _seen.remove(item.info.id);
    }
  }

  /// 景點在行進方向的哪一邊。取整到 5 度：定位的小抖動不必讓畫面跟著重畫。
  double? _angleTo(NarrationInfo info) {
    final here = _position;
    final heading = here?.heading;
    // 定位不準時人可能已經走過頭，寧可不說左右
    if (_filter.poor || here == null || heading == null) return null;
    if (info.reachM != null) return null; // 講的是這一帶，沒有方向
    final bearing = bearingDeg(here.lat, here.lon, info.lat, info.lon);
    return (relativeAngleDeg(bearing, heading) / 5).round() * 5.0;
  }

  /// 定位夠可信才採用；不採用的只進診斷紀錄，回傳 null。
  PositionFix? _accept(RawFix raw) {
    final rejected = _filter.reject(raw);
    _log.add('location', {
      'lat': raw.lat,
      'lon': raw.lon,
      'accuracy_m': ?raw.accuracy,
      'rejected': ?rejected,
    });
    if (rejected != null) return null;
    final fix = PositionFix(
      lat: raw.lat,
      lon: raw.lon,
      time: _now,
      heading: _heading.update(raw.lat, raw.lon),
      course: _course.update(raw.lat, raw.lon),
      speedKmh: _speed.add(raw.lat, raw.lon, _now),
    );
    _position = fix;
    _rides.add(raw.lat, raw.lon, _now);
    _noteRiding();
    return fix;
  }

  void _noteRiding() {
    final riding = _rides.riding(_now);
    if (riding == ref.read(ridingProvider)) return;
    _log.add('riding', {'riding': riding});
    ref.read(ridingProvider.notifier).set(riding: riding);
  }

  /// 同 [travellingProvider]。`travelerProvider` 剛變就要回報時，那個 provider 還沒更新。
  TravelerState get _travellingNow =>
      _travelling(ref.read(travelerProvider), ref.read(ridingProvider));

  Future<void> _report(PositionFix fix) async {
    final session = _session;
    final resting = _toldResting = _resting;
    final traveler = _travellingNow;
    try {
      await ref
          .read(tourApiProvider)
          .reportLocation(
            ref.read(settingsProvider),
            fix,
            traveler,
            listening: !resting,
          );
      if (session == _session) _hostKnowsCompany = traveler.inCompany;
    } on TourApiException catch (error) {
      if (session == _session) _toldResting = null;
      debugPrint('回報位置失敗：$error');
    }
  }

  void _logDropped(QueuedNarration item, String reason) =>
      _log.add('narration_dropped', {'id': item.info.id, 'reason': reason});

  /// 丟掉佇列裡的一段，並記下原因。
  void _drop(QueuedNarration item, String reason) {
    _logDropped(item, reason);
    _queue.remove(item);
    _audio.remove(item.info.id);
    _farFixes.remove(item.info.id);
  }

  void _evaluate() {
    if (!state.active || _questionHolds > 0 || _speaking) return;
    if (_interrupted != null) {
      // 被問題打斷的介紹先接著講完；使用者按了暫停就等他按繼續，正在換聲音就等換好
      // （換成了就不接）
      if (!_silenced && _voiceHolds == 0) unawaited(_resumeInterrupted());
      return;
    }
    // 播放中或暫停時先等，念得出來才念
    if (!_busy && !_silenced && _host.shouldAnnounce(_now)) {
      _host.announced(_now);
      unawaited(_say(FixedPhrase.hostUnreachable));
      return;
    }
    _dropStale();
    final next = _policy.decide(
      now: _now,
      position: _position,
      queue: List.of(_queue),
      lastFinishedAt: _lastFinishedAt,
      paused: _silenced || _voiceHolds > 0 || _filter.leftBehind,
      busy: _busy,
      ready: (item) => _audio[item.info.id]?.bytes != null,
    );
    if (next != null) {
      _queue.remove(next);
      final audio = _audio.remove(next.info.id)!;
      _busy = true; // 同步設定，下一次評估就不會再開始別段
      unawaited(
        _playClip(_session, next, _clipFor(next, audio), Duration.zero),
      );
    }
  }

  /// 念短句；念完（或念不出來）才重新評估，介紹不會疊上去。
  Future<void> _say(FixedPhrase phrase) async {
    final session = _session;
    _speaking = true;
    try {
      await ref.read(phrasePlayerProvider).play(phrase);
    } catch (error) {
      debugPrint('念短句 ${phrase.number} 失敗：$error');
    }
    if (session != _session) return;
    _speaking = false;
    _evaluate();
  }

  /// 播一段介紹（或從 [start] 接著播）。被問題打斷時不算播完，也不收尾（還在「講」這一段）。
  Future<void> _playClip(
    int session,
    QueuedNarration item,
    _Clip clip,
    Duration start,
  ) async {
    state = state.copyWith(
      nowPlaying: item.info.name,
      placeAngle: _angleTo(item.info),
      // 新聲音的介紹開始了：不必再提示「下一段準備中」
      voiceChanging: state.voiceChanging && !_inCurrentVoice(item.info),
      resumed: false,
    );
    _syncRemote(title: item.info.name);
    final playing = _Playing(item, clip);
    _playing = playing;
    if (clip.after == NarrationLink.far) _placed = item.info;
    _log.add('play_start', {
      'id': item.info.id,
      'from_ms': start.inMilliseconds,
      'audio_seconds': item.info.audioSeconds,
      'after': ?clip.after,
    });
    try {
      final played = await ref
          .read(narrationPlayerProvider)
          .play(
            clip.bytes,
            title: item.info.name,
            start: start,
            unitStarts: withEnd(clip.unitStarts, clip.end),
          );
      final completed = played || playing.finished;
      _log.add('play_end', {
        'id': item.info.id,
        'completed': completed,
        if (!completed) 'interrupted': playing.interrupted,
      });
      if (completed && session == _session) {
        playing.finished = true;
        // 剛好在播完的同一刻被問：已經講完了，答完不用再接
        if (_interrupted?.playing == playing) _interrupted = null;
        // 播到最後才算講過（被打斷、結束時被停掉的不算）
        _notePlayed(item.info.id, session);
        _heard.remove(item.info.id); // 再聽一次的排到最後
        _heard[item.info.id] = (version: item.info.scriptVersion, at: _now);
      }
    } on Exception catch (error) {
      _log.add('play_end', {
        'id': item.info.id,
        'completed': false,
        'error': '$error',
      });
    } finally {
      if (session == _session && (playing.finished || !playing.interrupted)) {
        _finishPlaying(playing);
      }
      playing.done.complete(); // 這一次播放（含收尾）結束了：接續才可以開始
    }
  }

  void _finishPlaying(_Playing playing) {
    if (identical(_playing, playing)) _playing = null;
    _lastFinishedAt = _now;
    _busy = false;
    state = state.copyWith(nowPlaying: null, placeAngle: null);
    _syncRemote();
  }

  /// 發問開始：停下正在播的介紹，記住要從哪一句的開頭接著播。
  Future<void> _interruptNarration() async {
    final playing = _playing;
    // 已經播完的不用打斷；已經在等著接續的（例如使用者暫停中又問一次）要保留原本的接續點，
    // 這時播放器已經停了，位置不可靠
    if (playing == null || playing.finished || playing.interrupted) return;
    final player = ref.read(narrationPlayerProvider);
    if (_toldAll(playing)) {
      playing.finished = true; // 都講完了，只剩後面的安靜：答完不用再接
      await player.stop(releaseFocus: false);
      return;
    }
    playing.interrupted = true;
    _interrupted = _Interrupted(
      playing,
      resumePoint(player.position, playing.clip.unitStarts),
    );
    // 不釋放 audio focus：緊接著要念短句、播答案，其他 App 的音量不要在中間跳回來
    await player.stop(releaseFocus: false);
  }

  /// 故事講完了，只剩後面的安靜。
  bool _toldAll(_Playing playing) {
    final end = playing.clip.end;
    return end != null &&
        !playing.finished &&
        !playing.interrupted &&
        ref.read(narrationPlayerProvider).position >= end;
  }

  Future<void> _resumeInterrupted() async {
    final interrupted = _interrupted;
    if (interrupted == null) return;
    _interrupted = null; // 同步清掉，下一次評估不會再接一次
    final session = _session;
    // 被停掉的那一次播放要先收尾完（播放器、暫存檔），才能開始下一次
    await interrupted.playing.done.future;
    if (session != _session) return;
    if (_questionHolds > 0 || _silenced || _voiceHolds > 0) {
      // 等收尾的時候又開始發問、使用者按了暫停、或點了新聲音：接續點留著，等之後
      _interrupted = interrupted;
      return;
    }
    await _playClip(
      session,
      interrupted.playing.item,
      interrupted.playing.clip,
      interrupted.resumeAt,
    );
  }

  /// 告訴主機這段講過了；主機一直不收就只留最近的，不無限累積。
  void _notePlayed(String id, int session) {
    _unreportedPlayed[id] = _now;
    ref.read(storiesProvider.notifier).toldOnTour(id);
    if (_unreportedPlayed.length > _maxUnreportedPlayed) {
      _unreportedPlayed.remove(_unreportedPlayed.keys.first);
    }
    _saveTrip();
    unawaited(_reportPlayed(session));
  }

  /// 手機時鐘可能往回調：主機不收負的，會連後面的回報一起卡住。
  Duration _since(DateTime at) {
    final elapsed = _now.difference(at);
    return elapsed.isNegative ? Duration.zero : elapsed;
  }

  /// 一次一個、照順序送；送不出去就留著，下次輪詢連上時再送。不算斷線（輪詢才是心跳）。
  Future<void> _reportPlayed(int session) {
    final running = _reportingPlayed;
    if (running != null) return running;
    late final Future<void> report;
    report = _postPlayed(session).whenComplete(() {
      if (identical(_reportingPlayed, report)) _reportingPlayed = null;
    });
    return _reportingPlayed = report;
  }

  Future<void> _postPlayed(int session) async {
    try {
      while (_unreportedPlayed.isNotEmpty && session == _session) {
        final MapEntry(key: id, value: at) = _unreportedPlayed.entries.first;
        await ref
            .read(tourApiProvider)
            .markPlayed(ref.read(settingsProvider), id, ago: _since(at));
        if (session != _session) return;
        _unreportedPlayed.remove(id);
        ref.read(storiesProvider.notifier).hostKnows();
        _saveTrip();
      }
    } on TourApiException catch (error) {
      debugPrint('回報播完失敗（連上後再送）：$error');
    }
  }

  void _syncRemote({String? title}) {
    if (_storyHolds > 0) return;
    ref
        .read(remoteControlsProvider)
        .update(
          tourActive: state.active,
          paused: _silenced, // 中斷中也算：耳機的播放鍵才會是「繼續」
          title: title ?? state.nowPlaying,
        );
  }

  void _cancelWatching() {
    _positions?.cancel();
    _positions = null;
    _timer?.cancel();
    _timer = null;
  }

  void _resetTour() {
    _heading = HeadingTracker();
    _course = HeadingTracker(minMoveM: 40);
    _rides = RideDetector();
    _speed = SpeedMeter();
    _noteRiding();
    _filter = PositionFilter();
    _position = null;
    _startPending = false;
    _lastReportAt = null;
    _lastFinishedAt = null;
    _cursor = 0;
    _busy = false;
    _speaking = false;
    _host = HostReachability();
    _polling = false;
    _unreportedPlayed.clear();
    _reportingPlayed = null;
    _queue.clear();
    _audio.clear();
    _farFixes.clear();
    _setAside.clear();
    _seen.clear();
    _heard.clear();
    _placed = null;
    _ownChoice.clear();
    _playing = null;
    _interrupted = null;
    _awaitingHeadphones = false;
    _quietSince = _quietFrom = null;
    _resting = _toldResting = false;
    _pausedReminded = false;
  }
}

/// 一段介紹的音檔：正在抓、抓好了、或失敗了等一下再抓。
class _Audio {
  Uint8List? bytes;
  final links = <String, Uint8List>{}; // 接在哪一段之後 → 銜接句
  bool downloading = false;
  int _failures = 0;
  DateTime? retryAt;

  /// 失敗後隔多久再抓：10、20、40 秒，之後都是 60 秒。
  Duration failed(DateTime now) {
    final seconds = math.min(60, 10 << math.min(_failures++, 3));
    final delay = Duration(seconds: seconds);
    retryAt = now.add(delay);
    return delay;
  }
}

/// 要播的聲音：故事，前面可能接了一句銜接句。
class _Clip {
  const _Clip(
    this.bytes, {
    required this.unitStarts,
    this.lead = Duration.zero,
    this.after,
    this.end,
  });

  final Uint8List bytes;
  final List<double> unitStarts;

  /// 故事從哪裡開始。
  final Duration lead;

  /// 銜接句接的是哪一段；沒有銜接句是 null。
  final String? after;

  /// 故事講到哪裡結束，之後是安靜；不知道是 null。
  final Duration? end;
}

/// 一次播放。每次播放各有一個，旗標與完成訊號不會和下一次混在一起。
class _Playing {
  _Playing(this.item, this.clip);

  final QueuedNarration item;
  final _Clip clip;

  /// 被問題打斷了（等答完接著播）。
  bool interrupted = false;

  /// 自然播到最後。
  bool finished = false;

  /// 這一次播放（含收尾）結束。
  final done = Completer<void>();
}

class _Interrupted {
  const _Interrupted(this.playing, this.resumeAt);

  final _Playing playing;

  /// 答完要從這裡接著播（被打斷那一句的開頭）。
  final Duration resumeAt;
}
