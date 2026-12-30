import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/widgets.dart';

import 'cat_mood.dart';

abstract final class CatColors {
  static const coat = Color(0xFFD79B45);
  static const coatAtNight = Color(0xFFC08A44);
  static const dark = Color(0xFF3B2114);
  static const white = Color(0xFFFFFFFF);
  static const pink = Color(0xFFF08C84);
  static const iris = Color(0xFFDDE57C);
  static const pupil = Color(0xFF160C08);
  static const pill = Color(0xFFF1E4D0);

  static Color sky(Sky sky) => switch (sky) {
    Sky.day => const Color(0xFF8FC7D9),
    Sky.dusk => const Color(0xFFF2B8A0),
    Sky.night => const Color(0xFF24305E),
  };

  /// 寫在天空上的字。
  static Color onSky(Sky sky) => sky == Sky.night ? white : dark;
}

/// 臉畫在 390×640 的座標上，這裡決定放到畫面上時多大、放哪裡。
class CatLayout {
  const CatLayout._(this.scale, this.offset);

  static const _width = 390.0;
  static const _height = 640.0;
  static const _headTop = 146.0; // 兩耳之間的頭頂
  static const _betweenEars = 84.0; // 兩耳之間留給設定與連線狀態的高度

  /// [area] 是臉可以用的範圍、[top] 是瀏海佔掉的高度、[overlap] 是下巴可以被文字蓋住多少。
  factory CatLayout.fit(Size area, {required double top, double overlap = 0}) {
    final height = area.height + overlap;
    final clear = top + _betweenEars;
    var scale = math.min(area.width / _width, height / _height);
    if (math.max(0.0, clear - _headTop * scale) + _height * scale > height) {
      scale = (height - clear) / (_height - _headTop);
    }
    scale = math.max(scale, 0.2);
    return CatLayout._(
      scale,
      Offset(
        (area.width - _width * scale) / 2,
        math.max(0, clear - _headTop * scale),
      ),
    );
  }

  final double scale;
  final Offset offset;

  double get bottom => offset.dy + _height * scale;

  Rect _place(Rect rect) => Rect.fromLTWH(
    offset.dx + rect.left * scale,
    offset.dy + rect.top * scale,
    rect.width * scale,
    rect.height * scale,
  );

  /// 鼻子按鈕的觸控範圍，比畫出來的大一圈。
  Rect get nose => _place(const Rect.fromLTRB(95, 404, 295, 566));

  /// 鼻子上寫字的地方。
  Rect get noseLabel => _place(const Rect.fromLTRB(130, 434, 260, 510));

  @override
  bool operator ==(Object other) =>
      other is CatLayout && other.scale == scale && other.offset == offset;

  @override
  int get hashCode => Object.hash(scale, offset);
}

enum MouthShape { smile, small, sad }

/// 某一刻的表情。
class CatPose {
  const CatPose({
    this.ears = 0,
    this.gaze = Offset.zero,
    this.pupil = 17,
    this.leftEye = 1,
    this.rightEye = 1,
    this.happy = false,
    this.mouth = 0,
    this.shape = MouthShape.smile,
  });

  final double ears; // 正的豎起、負的垂下
  final Offset gaze;
  final double pupil;
  final double leftEye; // 畫面左邊那隻，1＝全開、0＝閉上
  final double rightEye;
  final bool happy; // 閉上時是瞇眼笑，不是睡著
  final double mouth; // 1＝張到最大
  final MouthShape shape;

  static CatPose lerp(CatPose a, CatPose b, double t) {
    double mix(double x, double y) =>
        (y - x).abs() < 0.02 ? y : x + (y - x) * t;
    return CatPose(
      ears: mix(a.ears, b.ears),
      gaze: Offset(mix(a.gaze.dx, b.gaze.dx), mix(a.gaze.dy, b.gaze.dy)),
      pupil: mix(a.pupil, b.pupil),
      leftEye: mix(a.leftEye, b.leftEye),
      rightEye: mix(a.rightEye, b.rightEye),
      happy: b.happy,
      mouth: mix(a.mouth, b.mouth),
      shape: b.shape,
    );
  }

  @override
  bool operator ==(Object other) =>
      other is CatPose &&
      other.ears == ears &&
      other.gaze == gaze &&
      other.pupil == pupil &&
      other.leftEye == leftEye &&
      other.rightEye == rightEye &&
      other.happy == happy &&
      other.mouth == mouth &&
      other.shape == shape;

  @override
  int get hashCode =>
      Object.hash(ears, gaze, pupil, leftEye, rightEye, happy, mouth, shape);
}

/// 石虎的臉：依 [mood] 換表情，介紹時看向 [angle]（相對行進方向，右邊是正的；不知道是 null）。
class CatFace extends StatefulWidget {
  const CatFace({
    super.key,
    required this.mood,
    required this.sky,
    required this.layout,
    this.angle,
  });

  final CatMood mood;
  final Sky sky;
  final CatLayout layout;
  final double? angle;

  @override
  State<CatFace> createState() => CatFaceState();
}

class CatFaceState extends State<CatFace> with WidgetsBindingObserver {
  /// 一秒換 12 次畫面，夠生動。用 [Timer] 而不是 Ticker：Ticker 每次螢幕更新都送一個畫面，
  /// 就算表情沒變也耗電。代價是要自己在看不到的時候停下來（見 [_seen]）。
  static const _frame = Duration(milliseconds: 83);

  /// 需要一直動的表情；其他的換好就停下來，不耗電。
  static const _lively = {
    CatMood.waiting,
    CatMood.telling,
    CatMood.thinking,
    CatMood.answering,
  };

  Timer? _timer;
  late final ValueNotifier<CatPose> _pose = ValueNotifier(_target(0));
  int _step = 0;
  bool _still = false;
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
  CatPose get pose => _pose.value;

  @override
  void initState() {
    super.initState();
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
  void didUpdateWidget(CatFace oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.mood != widget.mood) _step = 0;
    if (oldWidget.mood != widget.mood || oldWidget.angle != widget.angle) {
      _update();
    }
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
    _pose.value = CatPose.lerp(_pose.value, target, 0.45);
    if (_pose.value == target && !_lively.contains(widget.mood)) _stop();
  }

  /// 第 [step] 格該有的表情；0 是不動時的樣子。
  CatPose _target(int step) => switch (widget.mood) {
    CatMood.ready => const CatPose(leftEye: 0, rightEye: 0, happy: true),
    CatMood.asleep => const CatPose(
      ears: -10,
      leftEye: 0,
      rightEye: 0,
      shape: MouthShape.small,
    ),
    CatMood.resting => const CatPose(leftEye: 0, rightEye: 0),
    CatMood.waiting => _lookAround(step),
    CatMood.telling => CatPose(
      gaze: _towards(widget.angle),
      mouth: _talk(step),
    ),
    CatMood.answering => CatPose(pupil: 24, ears: 6, mouth: _talk(step)),
    CatMood.listening => const CatPose(
      ears: 14,
      pupil: 38,
      shape: MouthShape.small,
    ),
    CatMood.winking => const CatPose(ears: 6, rightEye: 0, happy: true),
    CatMood.thinking => CatPose(
      gaze: Offset(step ~/ 12 % 2 == 0 ? 18 : -18, -14),
      shape: MouthShape.small,
    ),
    CatMood.sorry => const CatPose(
      ears: -26,
      gaze: Offset(0, 12),
      pupil: 24,
      shape: MouthShape.sad,
    ),
  };

  static Offset _towards(double? angle) => angle == null
      ? Offset.zero
      : Offset(30 * math.sin(angle * math.pi / 180), 0);

  static CatPose _lookAround(int step) {
    const looks = [Offset.zero, Offset(-24, 0), Offset(0, -8), Offset(24, 0)];
    final open = step % 37 < 2 && step > 2 ? 0.0 : 1.0; // 約三秒眨一次眼
    return CatPose(
      gaze: looks[step ~/ 22 % looks.length],
      leftEye: open,
      rightEye: open,
    );
  }

  /// 嘴巴開合不跟聲音對齊，只要看起來在講話：大小不一，每隔幾秒停一下換氣。
  static double _talk(int step) {
    if (step == 0) return 0.7;
    if (step % 41 > 36) return 0;
    return (0.6 * math.sin(step * 1.1) + 0.4 * math.sin(step * 2.3)).abs();
  }

  @override
  Widget build(BuildContext context) => RepaintBoundary(
    child: CustomPaint(
      size: Size.infinite,
      painter: _CatPainter(_pose, widget.sky, widget.layout),
    ),
  );
}

/// 只認得這裡用到的 M、C、L、Z（都是絕對座標）。
Path _path(String data) {
  final path = Path();
  final tokens = data.split(RegExp(r'[\s,]+'));
  var i = 0;
  double next() => double.parse(tokens[i++]);
  while (i < tokens.length) {
    switch (tokens[i++]) {
      case 'M':
        path.moveTo(next(), next());
      case 'L':
        path.lineTo(next(), next());
      case 'C':
        path.cubicTo(next(), next(), next(), next(), next(), next());
      case 'Z':
        path.close();
    }
  }
  return path;
}

class _CatPainter extends CustomPainter {
  _CatPainter(this.pose, this.sky, this.layout) : super(repaint: pose);

  final ValueNotifier<CatPose> pose;
  final Sky sky;
  final CatLayout layout;

  // 臉比畫面窄時，肩膀往兩邊延伸出去
  static final _head = _path(
    'M 0 300 C 0 196 92 146 195 146 C 298 146 390 196 390 300 L 390 500 '
    'C 392 570 470 596 700 640 L -310 640 C -80 596 -2 570 0 500 Z',
  );
  static final _ear = _path(
    'M 18 236 C 6 150 22 92 46 78 C 86 88 128 128 146 168 L 146 200 Z',
  );
  static final _innerEar = _path(
    'M 42 206 C 36 154 42 124 54 112 C 78 122 100 144 112 166 Z',
  );
  static final _whiteStripe = _path(
    'M 150 292 C 138 240 142 190 160 150 L 178 147 C 168 196 168 244 176 296 Z',
  );
  static final _darkStripe = _path(
    'M 139 262 C 128 226 130 188 142 155 L 154 151 C 141 190 139 226 146 262 Z',
  );
  static final _middleStripe = _path(
    'M 186 158 C 183 190 184 214 188 236 L 202 236 C 206 214 207 190 204 158 Z',
  );
  static final _cheek = _path('M 48 388 C 60 436 100 452 146 438');
  static final _muzzle = _path(
    'M 195 408 C 270 408 318 470 318 530 C 318 574 390 566 390 641 L 0 641 '
    'C 0 566 72 574 72 530 C 72 470 120 408 195 408 Z',
  );
  static final _nose = _path(
    'M 195 422 C 246 422 278 440 272 472 C 266 512 220 552 195 552 '
    'C 170 552 124 512 118 472 C 112 440 144 422 195 422 Z',
  );
  static final _smile = _path(
    'M 136 566 C 152 590 186 590 195 562 C 204 590 238 590 254 566',
  );
  static final _sad = _path('M 150 590 C 166 566 224 566 240 590');
  static final _openMouth = _path(
    'M 142 560 C 160 574 184 570 195 556 C 206 570 230 574 248 560 '
    'C 246 616 226 632 195 632 C 164 632 144 616 142 560 Z',
  );
  static final _tongue = _path(
    'M 164 612 C 176 596 214 596 226 612 C 218 626 206 630 195 630 '
    'C 184 630 172 626 164 612 Z',
  );

  static const _spots = [
    (92.0, 206.0, 16.0, 9.0, -38.0),
    (58.0, 248.0, 13.0, 8.0, -30.0),
    (112.0, 178.0, 9.0, 6.0, -40.0),
    (24.0, 330.0, 8.0, 15.0, 8.0),
    (22.0, 388.0, 9.0, 14.0, 0.0),
    (28.0, 446.0, 9.0, 15.0, -14.0),
  ];

  static Paint _fill(Color color) => Paint()..color = color;

  static Paint _line(Color color, double width) => Paint()
    ..color = color
    ..style = PaintingStyle.stroke
    ..strokeWidth = width
    ..strokeCap = StrokeCap.round
    ..strokeJoin = StrokeJoin.round;

  @override
  void paint(Canvas canvas, Size size) {
    final face = pose.value;
    final coat = _fill(
      sky == Sky.night ? CatColors.coatAtNight : CatColors.coat,
    );
    final dark = _fill(CatColors.dark);
    final white = _fill(CatColors.white);

    canvas
      ..save()
      ..clipRect(Rect.fromLTWH(0, 0, size.width, layout.bottom))
      ..drawColor(CatColors.sky(sky), BlendMode.src)
      ..translate(layout.offset.dx, layout.offset.dy)
      ..scale(layout.scale);

    _mirrored(canvas, (_) {
      // 以耳朵根部為底伸縮，豎起或垂下都還接在頭上
      canvas
        ..save()
        ..translate(0, 206)
        ..scale(1, 1 + face.ears / 128)
        ..translate(0, -206)
        ..drawPath(_ear, coat)
        ..drawPath(_innerEar, dark)
        ..restore();
    });
    canvas.drawPath(_head, coat);
    _mirrored(canvas, (_) {
      canvas
        ..drawPath(_whiteStripe, white)
        ..drawPath(_darkStripe, dark)
        ..drawPath(_cheek, _line(CatColors.white, 20));
      for (final (x, y, rx, ry, degrees) in _spots) {
        canvas
          ..save()
          ..translate(x, y)
          ..rotate(degrees * math.pi / 180)
          ..drawOval(
            Rect.fromCenter(center: Offset.zero, width: rx * 2, height: ry * 2),
            dark,
          )
          ..restore();
      }
    });
    canvas
      ..drawPath(_middleStripe, dark)
      ..drawPath(_muzzle, white);
    _eye(canvas, 106, face.leftEye, face);
    _eye(canvas, 284, face.rightEye, face);
    _mirrored(canvas, (_) {
      for (final (from, to) in const [
        (524.0, 508.0),
        (542.0, 544.0),
        (560.0, 580.0),
      ]) {
        canvas.drawLine(
          Offset(107, from),
          Offset(9, to),
          _line(CatColors.dark, 2.5),
        );
      }
    });
    _mouth(canvas, face);
    canvas
      ..drawPath(_nose, _fill(CatColors.pink))
      ..drawPath(_nose, _line(CatColors.dark, 7))
      ..restore();
  }

  void _mirrored(Canvas canvas, void Function(bool right) draw) {
    draw(false);
    canvas
      ..save()
      ..translate(390, 0)
      ..scale(-1, 1);
    draw(true);
    canvas.restore();
  }

  void _eye(Canvas canvas, double x, double open, CatPose face) {
    if (open < 0.2) {
      final up = face.happy ? 1.0 : -1.0; // 笑是往上彎，睡著是往下彎
      final y = 346 + 16 * up;
      canvas.drawPath(
        Path()
          ..moveTo(x - 50, y)
          ..cubicTo(x - 34, y - 44 * up, x + 34, y - 44 * up, x + 50, y),
        _line(CatColors.dark, 13),
      );
      return;
    }
    final shape = Path()
      ..moveTo(x - 60, 346)
      ..cubicTo(x - 46, 346 - 54 * open, x + 46, 346 - 54 * open, x + 60, 346)
      ..cubicTo(x + 44, 346 + 50 * open, x - 44, 346 + 50 * open, x - 60, 346)
      ..close();
    final centre = Offset(x, 346) + face.gaze;
    canvas
      ..save()
      ..clipPath(shape)
      ..drawPath(shape, _fill(CatColors.iris))
      ..drawOval(
        Rect.fromCenter(
          center: centre,
          width: face.pupil * 2,
          height: math.max(34, face.pupil) * 2,
        ),
        _fill(CatColors.pupil),
      )
      ..drawCircle(centre + const Offset(-9, -18), 8, _fill(CatColors.white))
      ..restore()
      ..drawPath(shape, _line(CatColors.dark, 7));
  }

  void _mouth(Canvas canvas, CatPose face) {
    if (face.mouth > 0.08) {
      canvas
        ..save()
        ..translate(0, 560)
        ..scale(1, 0.25 + 0.75 * face.mouth)
        ..translate(0, -560)
        ..drawPath(_openMouth, _fill(CatColors.dark))
        ..drawPath(_tongue, _fill(CatColors.pink))
        ..restore();
      return;
    }
    switch (face.shape) {
      case MouthShape.smile:
        canvas.drawPath(_smile, _line(CatColors.dark, 7));
      case MouthShape.small:
        canvas.drawOval(
          Rect.fromCenter(
            center: const Offset(195, 582),
            width: 26,
            height: 30,
          ),
          _fill(CatColors.dark),
        );
      case MouthShape.sad:
        canvas.drawPath(_sad, _line(CatColors.dark, 7));
    }
  }

  @override
  bool shouldRepaint(_CatPainter old) =>
      old.sky != sky || old.layout != layout || old.pose != pose;
}
