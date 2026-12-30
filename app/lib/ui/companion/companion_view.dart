import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/widgets.dart';

import '../../tour/geo.dart';
import 'character.dart';
import 'companion_mood.dart';
import 'scene.dart';

/// 人物放在畫面上時多大、放哪裡。
class CompanionLayout {
  const CompanionLayout._(this.scale, this.center);

  static const _width = 390.0; // 以這個寬度的手機為準
  static const _above = 150.0; // 臉的中心到頭髮頂端
  static const _shown = 330.0; // 臉的中心往下最多露出多少身體
  static const _least = 190.0; // 位置不夠時先裁身體，至少留到肩膀

  /// [clearTop] 以上留給文字。
  factory CompanionLayout.fit(
    Size area, {
    required double clearTop,
    required bool onLeft,
  }) {
    final height = math.max<double>(area.height - clearTop, 60);
    final scale = math.min(
      0.84 * area.width / _width,
      height / (_above + _least),
    );
    final below = math.min(_shown * scale, height - _above * scale);
    final x = area.width * 158 / _width;
    return CompanionLayout._(
      scale,
      Offset(onLeft ? area.width - x : x, area.height - below),
    );
  }

  final double scale;

  /// 臉的中心。
  final Offset center;

  Rect get head => Rect.fromLTRB(
    center.dx - 100 * scale,
    center.dy - _above * scale,
    center.dx + 100 * scale,
    center.dy + 116 * scale,
  );

  void apply(Canvas canvas) => canvas
    ..translate(center.dx, center.dy)
    ..scale(scale);

  @override
  bool operator ==(Object other) =>
      other is CompanionLayout &&
      other.scale == scale &&
      other.center == center;

  @override
  int get hashCode => Object.hash(scale, center);
}

/// 陪你走的人站在街上：依 [mood] 換表情，介紹時看向景點那一側。
class CompanionView extends StatefulWidget {
  const CompanionView({
    super.key,
    required this.character,
    required this.mood,
    required this.sky,
    required this.clearTop,
    this.place,
    this.angle,
  });

  final CompanionCharacter character;
  final CompanionMood mood;
  final Sky sky;

  /// 上面留給文字的高度，人物與街景不會高過這裡。
  final double clearTop;

  /// 正在介紹的地方，決定旁邊畫哪種建築。
  final String? place;

  /// 景點相對行進方向的角度，右邊是正的；不知道是 null。
  final double? angle;

  @override
  State<CompanionView> createState() => CompanionViewState();
}

class CompanionViewState extends State<CompanionView>
    with WidgetsBindingObserver {
  /// 一秒換 12 次畫面，夠生動。用 [Timer] 而不是 Ticker：Ticker 每次螢幕更新都送一個畫面，
  /// 就算表情沒變也耗電。代價是要自己在看不到的時候停下來（見 [_seen]）。
  static const _frame = Duration(milliseconds: 83);

  /// 需要一直動的表情；其他的換好就停下來，不耗電。
  static const _lively = {
    CompanionMood.waiting,
    CompanionMood.telling,
    CompanionMood.listening,
    CompanionMood.thinking,
    CompanionMood.answering,
  };

  Timer? _timer;
  late final ValueNotifier<CompanionPose> _pose = ValueNotifier(_target(0));
  int _step = 0;
  bool _still = false;
  bool _onLeft = false;
  bool _covered = false;

  /// 有沒有人看得到：沒被別的頁面蓋住，App 也不在背景（帶在口袋裡時鎖著螢幕）。
  bool get _seen =>
      !_covered &&
      switch (WidgetsBinding.instance.lifecycleState) {
        AppLifecycleState.hidden ||
        AppLifecycleState.paused ||
        AppLifecycleState.detached => false,
        _ => true,
      };

  @visibleForTesting
  CompanionPose get pose => _pose.value;

  @visibleForTesting
  bool get moving => _timer != null;

  /// 景點在畫面左邊：整個構圖左右對調。
  @visibleForTesting
  bool get onLeft => _onLeft;

  @override
  void initState() {
    super.initState();
    _chooseSide();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) => _update();

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    // iPhone 的「減少動態效果」只會設 reduceMotion
    _still =
        MediaQuery.disableAnimationsOf(context) ||
        MediaQuery.reduceMotionOf(context);
    _covered = !TickerMode.valuesOf(context).enabled;
    _update();
  }

  @override
  void didUpdateWidget(CompanionView oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.mood != widget.mood) _step = 0;
    if (oldWidget.mood != widget.mood || oldWidget.angle != widget.angle) {
      _chooseSide();
      _update();
    }
  }

  /// 正前方、正後方或還不知道方向時維持原本那一側，不讓畫面左右跳來跳去。
  void _chooseSide() {
    final angle = widget.angle;
    if (angle == null) return;
    final side = sideName(angle);
    if (side == '左邊') _onLeft = true;
    if (side == '右邊') _onLeft = false;
  }

  @override
  void dispose() {
    _timer?.cancel();
    WidgetsBinding.instance.removeObserver(this);
    _pose.dispose();
    super.dispose();
  }

  void _update() {
    if (_still) _pose.value = _target(0);
    if (_still || !_seen) {
      _stop();
    } else {
      _timer ??= Timer.periodic(_frame, (_) => _onFrame());
    }
  }

  void _stop() {
    _timer?.cancel();
    _timer = null;
  }

  void _onFrame() {
    final target = _target(++_step);
    _pose.value = CompanionPose.lerp(_pose.value, target);
    if (_pose.value == target && !_lively.contains(widget.mood)) _stop();
  }

  /// 第 [step] 格該有的表情；0 是不動時的樣子。
  CompanionPose _target(int step) {
    final seconds = step * _frame.inMilliseconds / 1000;
    final eyes = step % 37 < 2 && step > 2 ? 0.0 : 1.0; // 約三秒眨一次眼
    final side = _onLeft ? -1.0 : 1.0;
    double wave(double speed) => math.sin(seconds * speed);
    return switch (widget.mood) {
      CompanionMood.ready => const CompanionPose(brow: 2),
      CompanionMood.asleep => const CompanionPose(
        leftEye: 0,
        rightEye: 0,
        smile: 0,
        nod: 6,
      ),
      CompanionMood.resting => const CompanionPose(
        leftEye: 0,
        rightEye: 0,
        smile: 0.6,
      ),
      CompanionMood.waiting => _lookAround(seconds, eyes),
      CompanionMood.telling => () {
        final atYou = seconds % 7 > 5; // 講一講就回頭看你一下
        return CompanionPose(
          turn: atYou ? 0.1 * side : side,
          gaze: atYou ? Offset.zero : Offset(4 * side, 0),
          leftEye: eyes,
          rightEye: eyes,
          mouth: _talk(step),
          brow: 2 + 3 * math.max(0, wave(2.1)),
          nod: 1.5 * wave(3.1),
        );
      }(),
      CompanionMood.answering => CompanionPose(
        turn: 0.12 * wave(0.8),
        leftEye: eyes,
        rightEye: eyes,
        glassesUp: 1,
        mouth: _talk(step),
        brow: 2 + 3 * math.max(0, wave(2.4)),
        nod: 1.5 * wave(3.1),
      ),
      CompanionMood.listening => CompanionPose(
        leftEye: eyes,
        rightEye: eyes,
        glassesUp: 1,
        brow: 5,
        nod: seconds % 2.6 < 0.5
            ? 4 * math.sin(seconds % 2.6 * 2 * math.pi)
            : 0,
      ),
      CompanionMood.winking => const CompanionPose(
        rightEye: 0,
        glassesUp: 1,
        brow: 4,
      ),
      CompanionMood.thinking => CompanionPose(
        turn: 0.45 * side,
        gaze: Offset(4 * side, -6),
        leftEye: eyes,
        rightEye: eyes,
        glassesUp: 1,
        brow: 4,
        smile: -0.1,
      ),
      CompanionMood.sorry => const CompanionPose(
        gaze: Offset(0, 2),
        glassesUp: 1,
        brow: 4,
        worry: 1,
        smile: -0.8,
      ),
    };
  }

  static CompanionPose _lookAround(double seconds, double eyes) {
    const looks = [0.0, 0.8, 0.0, -0.8];
    final turn = looks[seconds ~/ 2.4 % looks.length];
    return CompanionPose(
      turn: turn,
      gaze: Offset(turn * 3.75, 0),
      leftEye: eyes,
      rightEye: eyes,
    );
  }

  /// 嘴巴開合不跟聲音對齊，只要看起來在講話：大小不一，每隔幾秒停一下換氣。
  static double _talk(int step) {
    if (step == 0) return 0.7;
    if (step % 41 > 36) return 0;
    return (0.6 * math.sin(step * 1.1) + 0.4 * math.sin(step * 2.3)).abs();
  }

  @override
  Widget build(BuildContext context) => LayoutBuilder(
    builder: (context, area) {
      final layout = CompanionLayout.fit(
        area.biggest,
        clearTop: widget.clearTop,
        onLeft: _onLeft,
      );
      return ClipRect(
        child: Stack(
          fit: StackFit.expand,
          children: [
            // 街景與身體不會動：自己一層，臉在動的時候不必重畫
            RepaintBoundary(
              child: CustomPaint(
                painter: ScenePainter(
                  sky: widget.sky,
                  kind: PlaceKind.of(widget.place),
                  lit: widget.mood == CompanionMood.telling,
                  onLeft: _onLeft,
                  clearTop: widget.clearTop,
                ),
                foregroundPainter: _BodyPainter(widget.character, layout),
              ),
            ),
            RepaintBoundary(
              child: CustomPaint(
                painter: _HeadPainter(widget.character, _pose, layout),
              ),
            ),
          ],
        ),
      );
    },
  );
}

class _BodyPainter extends CustomPainter {
  const _BodyPainter(this.character, this.layout);

  final CompanionCharacter character;
  final CompanionLayout layout;

  @override
  void paint(Canvas canvas, Size size) {
    layout.apply(canvas);
    paintBody(canvas, character);
  }

  @override
  bool shouldRepaint(_BodyPainter old) =>
      old.character != character || old.layout != layout;
}

class _HeadPainter extends CustomPainter {
  _HeadPainter(this.character, this.pose, this.layout) : super(repaint: pose);

  final CompanionCharacter character;
  final ValueNotifier<CompanionPose> pose;
  final CompanionLayout layout;

  @override
  void paint(Canvas canvas, Size size) {
    layout.apply(canvas);
    paintHead(canvas, character, pose.value);
  }

  @override
  bool shouldRepaint(_HeadPainter old) =>
      old.character != character || old.pose != pose || old.layout != layout;
}
