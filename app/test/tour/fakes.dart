import 'dart:async';
import 'dart:io';
import 'dart:typed_data';

import 'package:buddy_tour/audio/fixed_phrase.dart';
import 'package:buddy_tour/audio/narration_player.dart';
import 'package:buddy_tour/audio/phrase_player.dart';
import 'package:buddy_tour/audio/remote_controls.dart';
import 'package:buddy_tour/diagnostics/app_log.dart';
import 'package:buddy_tour/tour/location_permission.dart';
import 'package:buddy_tour/tour/location_source.dart';
import 'package:buddy_tour/tour/playback_policy.dart';
import 'package:buddy_tour/tour/stop_reminder.dart';
import 'package:buddy_tour/tour/tour_api.dart';
import 'package:buddy_tour/tour/traveler_state.dart';

// 地點 A 在 25.0560, 121.5100；往北每 0.0001 度約 11 公尺。
const placeLat = 25.0560;
const placeLon = 121.5100;
RawFix farFix([double meters = 330]) =>
    RawFix(placeLat - meters / 111195, placeLon);
RawFix nearFix() => farFix(50);

class FakeTourApi implements TourApi {
  final calls = <String>[];
  final started = <(PositionFix, TravelerState)>[];
  final reported = <(PositionFix, TravelerState)>[];

  /// 每次出發、回報位置時說使用者有沒有在聽。
  final listening = <bool>[];
  final polls = <int>[];
  final downloads = <String>[];
  final played = <String>[];

  /// 每次回報播完時說是多久以前。
  final playedAgo = <Duration>[];
  Object? playedError;
  var polled = <NarrationPoll>[];
  Object? startError;
  Object? pollError;
  Object? reportError;
  Object? endError;
  Completer<void>? endGate;
  Completer<void>? startGate;
  Completer<void>? playedGate;
  TourSummary? summary;
  Object? downloadError;
  Object? downloadErrorOnce; // 下一次下載丟這個（只丟一次）
  Completer<void>? downloadGate;
  Completer<void>? pollGate;

  void queue(
    List<NarrationInfo> narrations, {
    String? stoppedReason,
    String? voice,
  }) {
    polled.add(
      NarrationPoll(
        active: true,
        preparing: false,
        stoppedReason: stoppedReason,
        narrations: narrations,
        voice: voice,
      ),
    );
  }

  void queueInactive() {
    polled.add(
      const NarrationPoll(
        active: false,
        preparing: false,
        stoppedReason: null,
        narrations: [],
      ),
    );
  }

  @override
  Future<void> start(
    s,
    PositionFix fix,
    TravelerState traveler, {
    bool listening = true,
  }) async {
    calls.add('start');
    this.listening.add(listening);
    await startGate?.future;
    if (startError != null) throw startError!;
    started.add((fix, traveler));
  }

  @override
  Future<void> reportLocation(
    s,
    PositionFix fix,
    TravelerState traveler, {
    bool listening = true,
  }) async {
    calls.add('location');
    this.listening.add(listening);
    if (reportError != null) throw reportError!;
    reported.add((fix, traveler));
  }

  @override
  Future<TourSummary?> end(s) async {
    calls.add('end');
    await endGate?.future;
    if (endError != null) throw endError!;
    return summary;
  }

  @override
  Future<void> markPlayed(s, String id, {Duration ago = Duration.zero}) async {
    calls.add('played');
    await playedGate?.future;
    if (playedError != null) throw playedError!;
    played.add(id);
    playedAgo.add(ago);
  }

  @override
  Future<NarrationPoll> poll(s, {required int after}) async {
    polls.add(after);
    await pollGate?.future;
    if (pollError != null) throw pollError!;
    if (polled.isEmpty) {
      return const NarrationPoll(
        active: true,
        preparing: false,
        stoppedReason: null,
        narrations: [],
      );
    }
    return polled.removeAt(0);
  }

  /// 這幾段（銜接句是「介紹<接在哪一段之後」）給指定的內容；沒列的給 id 的字。
  final audio = <String, Uint8List>{};
  Object? linkError;
  Completer<void>? linkGate;

  @override
  Future<Uint8List> downloadAudio(s, String id, {String? after}) async {
    final key = after == null ? id : '$id<$after';
    downloads.add(key);
    await downloadGate?.future;
    if (after != null) await linkGate?.future;
    if (after != null && linkError != null) throw linkError!;
    final once = downloadErrorOnce;
    if (once != null) {
      downloadErrorOnce = null;
      throw once;
    }
    if (downloadError != null) throw downloadError!;
    return audio[key] ?? Uint8List.fromList(id.codeUnits);
  }
}

/// 記下寫進診斷紀錄的每一筆。
class FakeAppLog implements AppLog {
  final entries = <(String, Map<String, Object?>)>[];

  List<Map<String, Object?>> of(String event) => [
    for (final (name, data) in entries)
      if (name == event) data,
  ];

  @override
  void add(String event, [Map<String, Object?> data = const {}]) =>
      entries.add((event, data));

  List<File> kept = [];
  var clears = 0;

  @override
  Future<List<File>> files() async => kept;

  @override
  Future<void> clear() async => clears++;
}

class FakeLocation implements LocationSource {
  final controller = StreamController<RawFix>.broadcast();
  RawFix first = farFix();
  bool granted = true;

  @override
  LocationAccess access = LocationAccess.always;

  @override
  Future<bool> ensurePermission() async => granted;

  @override
  Future<LocationAccess> refreshAccess() async => access;

  @override
  Future<RawFix?> current() async => first;

  @override
  Stream<RawFix> positions() => controller.stream;
}

/// 記下提醒被延到什麼時候；null＝沒有提醒。
class FakeReminder implements StopReminder {
  DateTime? due;
  var postponed = 0;
  var cancels = 0;
  var asked = 0;
  var pausedReminders = 0;
  var pausedShown = false;

  @override
  Future<void> remindPaused() async {
    pausedReminders++;
    pausedShown = true;
  }

  @override
  Future<void> clearPaused() async => pausedShown = false;

  var outOfCallsReminders = 0;
  var outOfCallsShown = false;

  @override
  Future<void> remindOutOfCalls() async {
    outOfCallsReminders++;
    outOfCallsShown = true;
  }

  @override
  Future<void> clearOutOfCalls() async => outOfCallsShown = false;

  @override
  Future<void> askPermission() async => asked++;

  @override
  Future<void> postpone(DateTime until) async {
    postponed++;
    due = until;
  }

  @override
  Future<void> cancel() async {
    cancels++;
    due = null;
    pausedShown = false;
  }
}

class FakePlayer implements NarrationPlayer {
  final played = <String>[];
  final bytes = <Uint8List>[];
  final events = <String>[];

  /// 每次 play 給的各句起點。
  final unitStartsGiven = <List<double>>[];

  /// 每次 play 從哪裡開始。
  final starts = <Duration>[];

  /// `position` 回傳這個值，測試用來安排「播到哪裡被打斷」。
  Duration positionNow = Duration.zero;
  Completer<bool>? _current;

  @override
  Duration get position => positionNow;

  @override
  Future<bool> play(
    Uint8List wav, {
    required String title,
    Duration start = Duration.zero,
    List<double> unitStarts = const [],
    bool releaseFocus = true,
  }) {
    unitStartsGiven.add(unitStarts);
    played.add(String.fromCharCodes(wav));
    bytes.add(wav);
    events.add('play:$title');
    starts.add(start);
    focusReleasedAfter.add(releaseFocus);
    _current = Completer<bool>();
    return _current!.future;
  }

  /// 每次 play 是否要求播完就釋放 audio focus。
  final focusReleasedAfter = <bool>[];

  @override
  Future<void> release() async => events.add('release');

  /// 播放器放棄這一段（例如系統停掉了聲音）。
  void abandon() {
    if (_current?.isCompleted == false) _current!.complete(false);
  }

  /// 自然播完。
  void finish() {
    if (_current?.isCompleted == false) _current!.complete(true);
  }

  @override
  Future<void> pause() async => events.add('pause');

  @override
  Future<void> resume() async => events.add('resume');

  @override
  Future<void> stop({bool releaseFocus = true}) async {
    events.add(releaseFocus ? 'stop' : 'stop(keep focus)');
    if (_current?.isCompleted == false) _current!.complete(false);
  }

  @override
  Future<void> dispose() async {}
}

class FakeRemote implements RemoteControls {
  final controller = StreamController<RemoteCommand>.broadcast();
  final updates = <({bool paused, String? title})>[];

  @override
  Stream<RemoteCommand> get commands => controller.stream;

  @override
  void update({
    required bool tourActive,
    required bool paused,
    String? title,
  }) => updates.add((paused: paused, title: title));

  @override
  Future<void> dispose() async {}
}

class FakePhrases implements PhrasePlayer {
  final played = <FixedPhrase>[];

  /// 每次 play 是否要求念完就釋放 audio focus。
  final focusReleasedAfter = <bool>[];
  var stops = 0;
  Object? errorOnce; // 下一次 play 丟這個（Error 或 Exception 都可以）
  Completer<void>? gate; // 讓測試卡住「短句還在念」
  Completer<void>? stopGate; // 讓測試卡住「短句還沒停好」

  @override
  Future<void> play(FixedPhrase phrase, {bool releaseFocus = true}) async {
    final error = errorOnce;
    if (error != null) {
      errorOnce = null;
      throw error;
    }
    played.add(phrase);
    focusReleasedAfter.add(releaseFocus);
    await gate?.future;
  }

  @override
  Future<void> stop() async {
    stops++;
    await stopGate?.future;
  }

  @override
  Future<void> dispose() async {}
}

class FakeTourApiFailingDownload extends FakeTourApi {
  @override
  Future<Uint8List> downloadAudio(s, String id, {String? after}) async =>
      throw TourApiException('gone');
}
