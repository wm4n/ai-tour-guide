import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:http/http.dart' as http;

import '../host/host_client.dart';
import '../host/host_connection.dart';
import '../tour/tour_api.dart';
import '../tour/tour_controller.dart';
import 'claude_api.dart';

final claudeApiProvider = Provider<ClaudeApi>((ref) {
  final client = http.Client();
  ref.onDispose(client.close);
  return HttpClaudeApi(client);
});

final claudeProvider = NotifierProvider<ClaudeController, ClaudeState>(
  ClaudeController.new,
);

class ClaudeState {
  const ClaudeState({
    this.limits,
    this.unavailable,
    this.failure,
    this.goingOn = false,
  });

  /// 主機上的數字，加上剛按、還沒送到的；讀不到是 null。
  final ClaudeLimits? limits;

  /// 為什麼讀不到。
  final String? unavailable;

  /// 上一次調整沒有成功。留到下一次調整，或使用者再打開設定頁。
  final String? failure;

  /// 本來因為次數用完停著，剛調高、主機接著準備了。
  final bool goingOn;
}

/// 在 App 調整 Claude 的次數上限。數字按了馬上變，停手一下才送出最後的結果。
class ClaudeController extends Notifier<ClaudeState> {
  static const sendAfter = Duration(milliseconds: 600);
  static const minPerTrip = 5, maxPerTrip = 200, perTripStep = 5;
  static const minTotal = 0, maxTotal = 10000, totalStep = 10;

  int _reads = 0;
  int _host = 0; // 換了主機：之前那台的結果與還沒送的都不算
  Timer? _timer;
  bool _sending = false;
  _Edit _edit = const _Edit();
  _Edit _unsure = const _Edit(); // 送了但不知道主機有沒有收到

  @override
  ClaudeState build() {
    ref.onDispose(() => _timer?.cancel());
    ref.listen(settingsProvider, (before, after) {
      if (before?.url == after.url && before?.token == after.token) {
        unawaited(refresh()); // 位址沒變的「儲存」：剛按的調整照樣要送
        return;
      }
      _host++;
      _timer?.cancel();
      _sending = false; // 還沒回來的是之前那台的，不擋新的
      _edit = _unsure = const _Edit();
      state = const ClaudeState();
      unawaited(refresh());
    });
    return const ClaudeState();
  }

  /// 重讀主機的數字；正在調整時不蓋掉。
  Future<void> refresh() async {
    final read = ++_reads;
    final settings = ref.read(settingsProvider);
    if (!settings.isConfigured) {
      _show(null, ConnectionStatus.notConfigured.label);
      return;
    }
    ClaudeLimits? limits;
    String? unavailable;
    try {
      limits = await ref.read(claudeApiProvider).read(settings);
    } on TourApiException catch (error) {
      debugPrint('讀取 Claude 次數失敗：$error');
      unavailable = _whyUnavailable(error);
    }
    if (!ref.mounted || read != _reads || _sending || !_edit.isEmpty) return;
    _show(limits, unavailable);
  }

  /// 使用者再打開設定頁：數字就在眼前，之前的失敗不必再說。
  void opened() {
    if (_unsure.isEmpty) {
      state = ClaudeState(limits: state.limits, unavailable: state.unavailable);
    }
    unawaited(refresh());
  }

  void raisePerTrip() => _step(up: true, perTrip: true);
  void lowerPerTrip() => _step(up: false, perTrip: true);
  void raiseTotal() => _step(up: true, perTrip: false);
  void lowerTotal() => _step(up: false, perTrip: false);

  /// 按一下 ＋／− 會變成多少；已經到底是 null。數字一律停在整的刻度上。
  static int? nextPerTrip(int now, {required bool up}) =>
      _next(now, perTripStep, minPerTrip, maxPerTrip, up: up);
  static int? nextTotal(int now, {required bool up}) =>
      _next(now, totalStep, minTotal, maxTotal, up: up);

  static int? _next(int now, int step, int min, int max, {required bool up}) {
    if (up ? now >= max : now <= min) return null;
    final next = up ? (now ~/ step + 1) * step : ((now - 1) ~/ step) * step;
    return next.clamp(min, max);
  }

  void _step({required bool up, required bool perTrip}) {
    final limits = state.limits;
    if (limits == null) return;
    final edit = perTrip
        ? _Edit(perTrip: nextPerTrip(limits.perTrip, up: up))
        : _Edit(total: nextTotal(limits.total, up: up));
    if (edit.isEmpty) return;
    _edit = _edit.then(edit);
    _unsure = const _Edit();
    state = ClaudeState(limits: edit.applyTo(limits));
    _timer?.cancel();
    _timer = Timer(sendAfter, flush);
  }

  /// 馬上送出還沒送的調整（停手一下之後、App 進背景時）。
  Future<void> flush() async {
    _timer?.cancel();
    if (_sending || _edit.isEmpty) return; // 送到一半的，送完會接著送
    _sending = true;
    final host = _host;
    final wasOut = isOutOfCalls(ref.read(tourProvider).stoppedReason);
    bool stale() => !ref.mounted || host != _host;
    var sent = const _Edit();
    try {
      ClaudeLimits? limits;
      while (!_edit.isEmpty) {
        sent = _edit;
        _edit = const _Edit();
        limits = await ref
            .read(claudeApiProvider)
            .change(
              ref.read(settingsProvider),
              perTrip: sent.perTrip,
              total: sent.total,
            );
        if (stale()) return;
      }
      _reads++; // 改之前就送出的讀取還是舊的數字
      state = ClaudeState(limits: limits, goingOn: wasOut && limits!.left > 0);
    } on TourApiException catch (error) {
      debugPrint('調整 Claude 次數失敗：$error');
      if (stale()) return;
      // 逾時不代表主機沒收到：以主機的數字為準
      _unsure = sent.then(_edit);
      _edit = const _Edit();
    } finally {
      if (host == _host) _sending = false;
    }
    if (!_unsure.isEmpty) await refresh();
  }

  void _show(ClaudeLimits? limits, String? unavailable) {
    final unsure = _unsure;
    var failure = state.failure;
    if (!unsure.isEmpty) {
      failure = limits == null
          ? '剛才調整 Claude 次數時連不上主機，不確定有沒有改成'
          : unsure.isIn(limits)
          ? null
          : '剛才調整的 Claude 次數沒有改成，現在是主機上的數字';
      if (limits != null) _unsure = const _Edit();
    }
    state = ClaudeState(
      limits: limits,
      unavailable: unavailable,
      failure: failure,
      goingOn: state.goingOn && limits != null && limits.left > 0,
    );
  }

  static String _whyUnavailable(TourApiException error) =>
      switch (error.statusCode) {
        401 => 'Token 不正確，看不到 Claude 次數',
        404 => '主機的版本比較舊，更新之後才能在這裡調整',
        _ => '連不上主機，現在看不到也改不了 Claude 次數',
      };
}

/// 一次調整：沒動到的是 null。
class _Edit {
  const _Edit({this.perTrip, this.total});

  final int? perTrip;
  final int? total;

  bool get isEmpty => perTrip == null && total == null;

  _Edit then(_Edit later) =>
      _Edit(perTrip: later.perTrip ?? perTrip, total: later.total ?? total);

  ClaudeLimits applyTo(ClaudeLimits limits) =>
      limits.copyWith(perTrip: perTrip, total: total);

  bool isIn(ClaudeLimits limits) =>
      (perTrip ?? limits.perTrip) == limits.perTrip &&
      (total ?? limits.total) == limits.total;
}
