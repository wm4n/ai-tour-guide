import 'dart:math' as math;

import 'package:flutter/widgets.dart';

import 'pen.dart';

part 'women.dart';

/// 主畫面上陪你走的人，跟著聲音換（主機 `voice.toml` 的 `character`）。
///
/// 座標以臉的中心為原點：頭髮頂端約 -150、下巴 116、身體往下畫到 520，肩膀寬 ±254。
enum CompanionCharacter {
  shades, // 往後梳的短髮、墨鏡、紅花襯衫
  curls, // 捲髮、圓框眼鏡、掛著耳機
  chic, // 中分長捲髮、米白西裝外套、垂墜耳環
  sweet; // 空氣瀏海、及肩內彎髮、粉色針織外套

  bool get isWoman => this == chic || this == sweet;

  /// 沒設定、舊主機、或這版 App 不認得的都用第一位。
  static CompanionCharacter named(String? name) =>
      values.asNameMap()[name] ?? shades;
}

/// 膚色：底色、陰影、深色線、亮處。
class _Skin {
  const _Skin(this.base, this.shade, this.deep, this.light);

  final Color base, shade, deep, light;

  static const _tan = _Skin(
    Color(0xFFEDB48C),
    Color(0xFFC98463),
    Color(0xFF9A5A42),
    Color(0xFFFBD5B0),
  );
  static const _fair = _Skin(
    Color(0xFFFBD9C0),
    Color(0xFFEBB193),
    Color(0xFFC4826B),
    Color(0xFFFFF0E2),
  );

  static _Skin of(CompanionCharacter who) => who.isWoman ? _fair : _tan;
}

/// 某一刻的姿勢與表情。
class CompanionPose {
  const CompanionPose({
    this.turn = 0,
    this.gaze = Offset.zero,
    this.leftEye = 1,
    this.rightEye = 1,
    this.brow = 0,
    this.worry = 0,
    this.mouth = 0,
    this.smile = 1,
    this.glassesUp = 0,
    this.nod = 0,
  });

  final double turn; // -1 看左邊、0 看著你、1 看右邊
  final Offset gaze;
  final double leftEye; // 1＝全開、0＝閉上
  final double rightEye;
  final double brow; // 眉毛抬高多少
  final double worry; // 1＝八字眉
  final double mouth; // 1＝張到最大
  final double smile; // 1＝笑、-1＝嘴角往下
  final double glassesUp; // 1＝墨鏡推到頭上（只有 shades 會）
  final double nod;

  List<double> get _values => [
    turn, gaze.dx, gaze.dy, leftEye, rightEye, //
    brow, worry, mouth, smile, glassesUp, nod,
  ];

  /// 往 [b] 靠近一格：眼皮與嘴巴很快，轉頭與眉毛慢一點才自然。
  static CompanionPose lerp(CompanionPose a, CompanionPose b) {
    final from = a._values, to = b._values;
    const quick = {3, 4, 7}; // 兩眼與嘴巴
    final v = [
      for (var i = 0; i < to.length; i++)
        (to[i] - from[i]).abs() < 0.02
            ? to[i]
            : mix(from[i], to[i], quick.contains(i) ? 0.9 : 0.48),
    ];
    return CompanionPose(
      turn: v[0],
      gaze: Offset(v[1], v[2]),
      leftEye: v[3],
      rightEye: v[4],
      brow: v[5],
      worry: v[6],
      mouth: v[7],
      smile: v[8],
      glassesUp: v[9],
      nod: v[10],
    );
  }

  @override
  bool operator ==(Object other) {
    if (other is! CompanionPose) return false;
    final mine = _values, theirs = other._values;
    for (var i = 0; i < mine.length; i++) {
      if (mine[i] != theirs[i]) return false;
    }
    return true;
  }

  @override
  int get hashCode => Object.hashAll(_values);
}

// ───── 頭 ─────

final _face = Morph(
  'M -70 -70 C -75 -34 -75 0 -71 26 C -67 50 -58 72 -42 90 '
      'C -28 106 -14 116 0 116 C 14 116 28 106 42 90 C 58 72 67 50 71 26 '
      'C 72 14 73 2 73 -10 C 74 -22 74 -36 72 -52 C 72 -90 50 -112 0 -112 '
      'C -50 -112 -72 -90 -70 -70 Z',
  'M -66 -70 C -72 -34 -72 0 -68 26 C -65 50 -56 70 -40 87 '
      'C -24 104 -4 116 14 116 C 27 116 38 106 48 90 C 60 72 69 48 72 24 '
      'C 74 10 69 2 69 -8 C 70 -22 76 -30 74 -48 C 72 -84 60 -110 0 -112 '
      'C -46 -112 -62 -96 -66 -70 Z',
);
final _ears = [
  Morph(
    'M -70 -6 C -85 -18 -93 0 -88 20 C -84 38 -76 46 -68 40 Z',
    'M -66 -6 C -82 -18 -92 0 -86 20 C -82 38 -72 48 -64 42 Z',
  ),
  Morph(
    'M 70 -6 C 85 -18 93 0 88 20 C 84 38 76 46 68 40 Z',
    'M 60 -6 C 66 -18 68 0 66 20 C 64 38 62 46 58 40 Z', // 轉過去就藏在臉後面
  ),
];
final _shades = [
  Morph(
    'M -90 -80 L -62 -80 C -64 -40 -60 -14 -62 10 C -60 32 -52 50 -42 66 '
        'C -30 84 -14 102 0 106 L 0 130 L -90 110 Z',
    'M -90 -80 L -48 -80 C -58 -40 -52 -14 -56 10 C -54 30 -44 44 -34 58 '
        'C -22 80 -2 100 34 106 L 20 130 L -90 110 Z',
  ),
  Morph(
    'M 90 -80 L 62 -80 C 64 -40 60 -14 62 10 C 60 32 52 50 42 66 '
        'C 30 84 14 102 0 106 L 0 130 L 90 110 Z',
    'M 90 -80 L 80 -80 C 82 -40 82 -14 82 10 C 80 32 72 58 62 80 '
        'C 54 96 46 106 36 114 L 20 130 L 90 110 Z',
  ),
];
final _underHair = Morph(
  'M -76 -62 C -40 -40 40 -40 76 -62 L 76 -32 C 40 -24 -40 -24 -76 -32 Z',
  'M -60 -60 C -30 -40 40 -36 80 -64 L 80 -30 C 40 -22 -20 -26 -56 -36 Z',
);
final _cheekLight = svgPath(
  'M 62 22 C 68 20 72 22 74 24 C 72 44 64 66 54 82 C 58 62 62 42 62 22 Z',
);
final _noseShade = svgPath(
  'M 12 4 C 10 18 5 28 4 37 C 5 43 11 44 16 42 C 12 32 14 16 17 4 Z',
);
final _nose = Morph(
  'M 14 36 C 15 40 14 43 11 43 C 8 43 4 47 0 47 C -4 47 -8 43 -11 43',
  'M 28 28 C 31 34 33 38 31 42 C 29 46 24 46 20 47 C 16 48 13 47 10 45',
);
final _nostril = Morph(
  'M -14 36 C -15 40 -14 43 -11 43',
  'M 4 38 C 3 43 6 46 10 45',
);
final _brows = [
  Morph(
    'M -56 -24 C -44 -38 -24 -39 -9 -30 L -11 -22 C -26 -29 -42 -29 -54 -19 Z',
    'M -52 -25 C -40 -40 -18 -40 -2 -30 L -4 -22 C -20 -30 -38 -30 -50 -20 Z',
  ),
  Morph(
    'M 9 -30 C 24 -39 44 -38 56 -24 L 54 -19 C 42 -29 26 -29 11 -22 Z',
    'M 27 -30 C 37 -40 54 -41 66 -27 L 64 -22 C 54 -31 41 -31 29 -23 Z',
  ),
];

void paintHead(Canvas canvas, CompanionCharacter who, CompanionPose pose) {
  final t = pose.turn.abs().clamp(0.0, 1.0);
  final mirrored = pose.turn < 0;
  final gaze = mirrored ? Offset(-pose.gaze.dx, pose.gaze.dy) : pose.gaze;
  final (left, right) = mirrored
      ? (pose.rightEye, pose.leftEye)
      : (pose.leftEye, pose.rightEye);
  final hair = switch (who) {
    CompanionCharacter.shades => const Color(0xFF1B1516),
    CompanionCharacter.curls => const Color(0xFF33201A),
    CompanionCharacter.chic => const Color(0xFF38211C),
    CompanionCharacter.sweet => const Color(0xFF6E4030),
  };
  final woman = who.isWoman;
  final skin = _Skin.of(who);
  canvas.placed(pose.turn * 5, pose.nod, scaleX: mirrored ? -1 : 1, () {
    for (final ear in _ears) {
      canvas.shape(ear.at(t), skin.shade, 5);
    }
    if (woman) _paintHairBehind(canvas, who, t, hair);
    final face = switch (who) {
      CompanionCharacter.chic => _womanFace,
      CompanionCharacter.sweet => _roundFace,
      _ => _face,
    }.at(t);
    canvas
      ..fill(face, skin.base)
      ..clipped(face, () {
        for (final shade in _shades) {
          canvas.fill(shade.at(t), skin.shade);
        }
        canvas
          ..fill(
            _underHair.at(t),
            skin.shade.withValues(alpha: woman ? 0.55 : 0.75),
          )
          ..fill(_cheekLight, skin.light.withValues(alpha: 0.8 * t));
      })
      ..line(face, 6)
      ..placed(
        woman ? mix(0, 5, t) : 0,
        woman ? 8 : 0,
        scaleX: woman ? 0.7 : 1,
        scaleY: woman ? 0.82 : 1,
        () {
          canvas
            ..fill(
              _noseShade,
              skin.shade.withValues(alpha: woman ? t * 0.6 : t),
            )
            ..line(_nose.at(t), 3.6)
            ..line(_nostril.at(t), 3);
        },
      )
      ..oval(mix(0, 24, t), mix(35, 32, t), 2.6, 4, skin.light);
    if (woman) {
      final blush = Color(
        who == CompanionCharacter.sweet ? 0x73F0705F : 0x38E8604F,
      );
      canvas
        ..oval(mix(-45, -38, t), 43, 14, 8, blush)
        ..oval(mix(45, 54, t), 43, mix(14, 9, t), 8, blush);
    }
    _paintEye(
      canvas,
      mix(-31, -24, t),
      mix(20.5, 22, t),
      1,
      left,
      gaze,
      mirrored: mirrored,
      lashes: woman,
    );
    _paintEye(
      canvas,
      mix(31, woman ? 42 : 44, t),
      mix(20.5, 16.5, t),
      -1,
      right,
      gaze,
      mirrored: mirrored,
      lashes: woman,
    );
    for (final (i, brow) in (woman ? _womanBrows : _brows).indexed) {
      final x = i == 0 ? -31.0 : mix(31, 34, t);
      canvas.placed(
        x,
        (woman ? -30 : -26) - pose.brow,
        degrees: (i == 0 ? -9 : 9) * pose.worry,
        () => canvas.fill(brow.at(t).shift(Offset(-x, 26)), hair),
      );
    }
    (woman ? _paintLips : _paintMouth)(canvas, t, pose.mouth, pose.smile);
    switch (who) {
      case CompanionCharacter.shades:
        _paintSlickHair(canvas, t, hair);
        _paintSunglasses(canvas, t, pose.glassesUp, mirrored);
      case CompanionCharacter.curls:
        _paintCurls(canvas, t, hair);
        _paintRoundGlasses(canvas, t);
      case CompanionCharacter.chic || CompanionCharacter.sweet:
        _paintHairFront(canvas, who, t, hair);
    }
  });
}

/// [side]：1 是畫面左邊那隻、-1 是右邊那隻（左右對稱）。
void _paintEye(
  Canvas canvas,
  double x,
  double halfWidth,
  double side,
  double open,
  Offset gaze, {
  required bool mirrored,
  required bool lashes,
}) {
  final light = mirrored ? -1.0 : 1.0; // 反光永遠在同一側
  final s = halfWidth / 22 * (lashes ? 1.12 : 1);
  double px(double v) => x + side * v * s;
  final tall = lashes ? 1.28 : 1.0;
  double py(double v) => 6 + (v - 6) * open * tall;
  if (lashes) {
    final y = open < 0.16 ? 5.0 : py(1); // 眼尾往外翹的睫毛
    canvas.fill(
      Path()
        ..moveTo(px(-15), y - (open < 0.16 ? 0 : 7 * open))
        ..cubicTo(px(-22), y - 3, px(-27), y - 6, px(-34), y - 9)
        ..cubicTo(px(-31), y - 1, px(-26), y + 5, px(-19), y + 6)
        ..close(),
      ink,
    );
  }
  if (open < 0.16) {
    canvas.line(
      Path()
        ..moveTo(px(-20), 4)
        ..cubicTo(px(-10), 12, px(10), 12, px(20), 4),
      4.6,
    );
    return;
  }
  final white = Path()
    ..moveTo(px(-22), py(5))
    ..cubicTo(px(-14), py(-12), px(10), py(-15), px(21), py(2))
    ..cubicTo(px(13), py(14), px(-11), py(15), px(-22), py(5))
    ..close();
  final iris = math.min(1.0, s + 0.1) * (lashes ? 1.16 : 1);
  final cx = x + gaze.dx, cy = 1 + gaze.dy;
  canvas
    ..fill(white, const Color(0xFFFFFAF0))
    ..clipped(white, () {
      canvas
        ..oval(cx, cy, 11 * iris, 13 * tall, const Color(0xFF5A331F))
        ..oval(cx, cy, 6 * iris, 7.5 * tall, const Color(0xFF0D0807))
        ..oval(
          cx + 3.2 * light,
          cy - 5,
          3.4 * tall,
          3.4 * tall,
          const Color(0xFFFFFFFF),
        );
      if (lashes) {
        canvas.oval(cx - 4 * light, cy + 6, 2, 2, const Color(0xCCFFFFFF));
      }
    })
    ..shape(
      Path()
        ..moveTo(px(-24), py(7))
        ..cubicTo(px(-16), py(-14), px(10), py(-19), px(23), py(4))
        ..cubicTo(px(12), py(-10), px(-10), py(-10), px(-20), py(5))
        ..close(),
      ink,
      1.5,
    );
}

void _paintMouth(Canvas canvas, double t, double open, double smile) {
  const skin = _Skin._tan;
  final centre = mix(0, 15, t);
  final width =
      mix(0.62, 1, ((smile + 1) / 2).clamp(0.0, 1.0).toDouble()) *
      (1 - 0.12 * open);
  double px(double v) => centre + v * width;
  final y = 70 - 3 * math.max<double>(0, smile);
  final chin = 91 + 13 * open;
  canvas.line(
    Path()
      ..moveTo(centre - 8, chin)
      ..cubicTo(
        centre - 3,
        chin + 2.5,
        centre + 3,
        chin + 2.5,
        centre + 8,
        chin,
      ),
    2.6,
    skin.deep,
  );
  if (open < 0.09) {
    final bend = 74 + 9 * smile;
    canvas.line(
      Path()
        ..moveTo(px(-28), y + 1)
        ..cubicTo(px(-14), bend, px(14), bend, px(28), y + 1),
      4.4,
    );
    if (smile > 0.4) {
      for (final side in const [-1.0, 1.0]) {
        canvas.line(
          Path()
            ..moveTo(px(28 * side), y + 1)
            ..cubicTo(
              px(30 * side),
              y + 1, //
              px(32 * side),
              y,
              px(33 * side),
              y - 2,
            ),
          3.2,
        );
      }
    }
    return;
  }
  final bottom = 74 + 23 * open;
  final corner = mix(y + 4, y + 20, open);
  final lips = Path()
    ..moveTo(px(-28), y)
    ..cubicTo(px(-12), y + 5, px(12), y + 5, px(28), y)
    ..cubicTo(px(26), corner, px(15), bottom, px(0), bottom)
    ..cubicTo(px(-15), bottom, px(-26), corner, px(-28), y)
    ..close();
  canvas
    ..fill(lips, const Color(0xFF5B1D1E))
    ..clipped(lips, () {
      canvas
        ..oval(centre, bottom + 2, 15, 8, const Color(0xFFD5605A))
        ..fill(
          Path()
            ..moveTo(px(-32), y - 6)
            ..lineTo(px(32), y - 6)
            ..lineTo(px(32), y + 7)
            ..cubicTo(px(16), y + 13, px(-16), y + 13, px(-32), y + 7)
            ..close(),
          const Color(0xFFFFFDF6),
        );
    })
    ..line(lips, 4);
}

// ───── 頭髮與眼鏡 ─────

final _slick = Morph(
  'M -70 8 C -80 -16 -88 -56 -82 -90 C -74 -126 -38 -148 0 -148 '
      'C 38 -148 74 -126 82 -90 C 88 -56 80 -16 70 8 C 62 -10 62 -66 50 -80 '
      'C 20 -90 -20 -90 -50 -80 C -56 -72 -59 -60 -60 -44 '
      'C -62 -26 -66 -8 -70 8 Z',
  'M -66 8 C -76 -16 -82 -56 -74 -88 C -66 -124 -30 -148 12 -146 '
      'C 54 -148 86 -124 86 -92 C 88 -70 82 -46 75 -30 C 73 -52 68 -70 58 -82 '
      'C 40 -76 8 -78 -14 -88 C -36 -84 -52 -70 -56 -48 '
      'C -56 -28 -60 -8 -66 8 Z',
);
final _slickSides = [
  Morph(
    'M -70 8 C -79 -12 -84 -34 -83 -54 C -74 -50 -66 -46 -60 -44 '
        'C -62 -26 -66 -8 -70 8 Z',
    'M -66 8 C -74 -12 -76 -34 -74 -54 C -66 -50 -60 -48 -56 -48 '
        'C -56 -28 -60 -8 -66 8 Z',
  ),
  Morph(
    'M 70 8 C 79 -12 84 -34 83 -54 C 74 -50 66 -46 60 -44 '
        'C 62 -26 66 -8 70 8 Z',
    'M 75 -30 C 78 -38 82 -46 84 -56 C 82 -54 78 -52 73 -50 '
        'C 74 -42 75 -36 75 -30 Z',
  ),
];
final _slickShine = [
  Morph(
    'M -72 -76 C -68 -108 -40 -130 -10 -134 C -32 -120 -48 -104 -54 -84 Z',
    'M -62 -72 C -56 -106 -20 -130 18 -130 C -10 -118 -34 -104 -44 -80 Z',
  ),
  Morph(
    'M -14 -94 C -12 -112 -6 -126 0 -136 C 6 -126 12 -112 14 -94 Z',
    'M -22 -96 C -6 -118 26 -128 52 -122 C 30 -116 14 -106 6 -88 Z',
  ),
  Morph(
    'M 54 -84 C 48 -104 32 -120 10 -134 C 40 -130 68 -108 72 -76 Z',
    'M 28 -88 C 36 -104 52 -114 70 -106 C 74 -98 78 -86 76 -76 Z',
  ),
];

void _paintSlickHair(Canvas canvas, double t, Color hair) {
  canvas.shape(_slick.at(t), hair, 5.5);
  for (final side in _slickSides) {
    canvas.fill(side.at(t), const Color(0xFF3B302E));
  }
  for (final shine in _slickShine) {
    canvas.fill(shine.at(t), const Color(0xFF4A4250));
  }
}

final _curls = Morph(
  'M -70 8 C -80 -4 -88 -22 -86 -38 C -100 -50 -100 -72 -87 -82 '
      'C -90 -104 -72 -122 -56 -118 C -48 -138 -18 -148 0 -138 '
      'C 18 -148 48 -138 56 -118 C 72 -122 90 -104 87 -82 '
      'C 100 -72 100 -50 86 -38 C 88 -22 80 -4 70 8 C 66 -8 65 -30 60 -48 '
      'C 52 -44 38 -46 30 -56 C 20 -46 8 -46 0 -56 C -8 -46 -20 -46 -30 -56 '
      'C -38 -46 -52 -44 -60 -48 C -65 -30 -66 -8 -70 8 Z',
  'M -66 8 C -76 -4 -82 -22 -80 -38 C -94 -50 -94 -72 -80 -82 '
      'C -84 -104 -64 -120 -46 -118 C -40 -140 -12 -148 4 -136 '
      'C 20 -150 48 -144 54 -126 C 76 -126 90 -108 84 -90 '
      'C 98 -78 96 -56 82 -48 C 82 -40 80 -34 75 -28 C 74 -38 71 -46 66 -52 '
      'C 58 -46 48 -48 42 -56 C 32 -46 16 -46 8 -56 C -4 -44 -22 -44 -30 -54 '
      'C -38 -46 -48 -44 -55 -46 C -60 -30 -60 -8 -66 8 Z',
);

/// 一撮捲髮的亮處：正面的位置、轉向一側的位置、大小、角度。
///
/// 正面左右對稱：頭轉過正中間時會換成鏡射的畫法，不對稱就會閃一下。
const _ringlets = [
  (Offset(-68, -74), Offset(-58, -78), 13.5, -50.0),
  (Offset(-44, -98), Offset(-34, -98), 15.0, -20.0),
  (Offset(-16, -116), Offset(-4, -112), 15.0, -65.0),
  (Offset(16, -116), Offset(28, -116), 15.0, 65.0),
  (Offset(44, -98), Offset(56, -98), 15.0, 20.0),
  (Offset(-30, -72), Offset(-22, -70), 13.0, -40.0),
  (Offset(0, -84), Offset(8, -80), 14.0, 0.0),
  (Offset(30, -72), Offset(38, -80), 13.0, 40.0),
  (Offset(68, -74), Offset(68, -72), 13.5, 50.0),
];

void _paintCurls(Canvas canvas, double t, Color hair) {
  canvas.shape(_curls.at(t), hair, 5.5);
  for (final (front, side, r, degrees) in _ringlets) {
    final at = Offset.lerp(front, side, t)!;
    canvas.placed(at.dx, at.dy, degrees: degrees, () {
      canvas.fill(
        Path()
          ..moveTo(-r, 3)
          ..cubicTo(-r, -r, r, -r, r, 3)
          ..cubicTo(r * 0.55, -r * 0.43, -r * 0.55, -r * 0.43, -r, 3)
          ..close(),
        const Color(0xFF7A5038),
      );
    });
  }
}

const _gold = Color(0xFFF2C35A);
final _lenses = [
  Morph(
    'M -62 -16 C -46 -22 -20 -21 -6 -15 C -3 8 -14 35 -34 36 '
        'C -54 36 -64 10 -62 -16 Z',
    'M -56 -16 C -40 -22 -12 -21 4 -15 C 8 6 -2 34 -22 36 '
        'C -46 37 -58 10 -56 -16 Z',
  ),
  Morph(
    'M 6 -15 C 20 -21 46 -22 62 -16 C 64 10 54 36 34 36 '
        'C 14 35 3 8 6 -15 Z',
    'M 24 -15 C 38 -21 58 -21 72 -15 C 74 10 66 33 50 34 '
        'C 32 34 23 8 24 -15 Z',
  ),
];
final _sunglassBridge = Morph(
  'M -6 -11 C -2 -16 2 -16 6 -11 M -8 -18 L 8 -18',
  'M 4 -11 C 10 -16 18 -16 24 -11 M 2 -18 L 26 -18',
);
final _sunglassArms = Morph(
  'M -62 -12 L -76 -6 M 62 -12 L 76 -6',
  'M -56 -12 L -72 -6 M 70 -12 L 74 -11',
);
final _glare = svgPath(
  'M -18 -12 L -6 -13 L -20 14 L -25 4 Z M 2 -14 L 7 -14 L -12 22 L -16 18 Z',
);
final _lensPaint = Paint()
  ..shader = const LinearGradient(
    begin: Alignment.topCenter,
    end: Alignment.bottomCenter,
    colors: [Color(0xFF1B1F3B), Color(0xFF8C3B6B), Color(0xFFF59A5B)],
    stops: [0, 0.55, 1],
  ).createShader(const Rect.fromLTRB(-64, -20, 74, 37));

void _paintSunglasses(Canvas canvas, double t, double up, bool mirrored) {
  canvas.placed(0, -88 * up, scaleY: 1 - 0.18 * up, () {
    canvas.line(_sunglassArms.at(t), 5, _gold);
    for (final lens in _lenses) {
      final path = lens.at(t);
      canvas
        ..drawPath(path, _lensPaint)
        ..line(path, 4.5, _gold);
    }
    canvas.line(_sunglassBridge.at(t), 4, _gold);
    for (final (x, narrow) in [
      (mix(-34, -24, t), 1.0),
      (mix(34, 50, t), mix(1, 0.85, t)),
    ]) {
      canvas.placed(
        x,
        0,
        scaleX: mirrored ? -narrow : narrow, // 反光永遠同一個方向，轉頭時不會跳
        () => canvas.fill(_glare, const Color(0x73FFFFFF)),
      );
    }
  });
}

final _roundFrame = Morph(
  'M -3 0 C -1 -5 1 -5 3 0 M -59 -2 L -74 -6 M 59 -2 L 74 -6',
  'M 5 0 C 10 -6 17 -6 22 0 M -53 -2 L -70 -6 M 68 -2 L 71 -3',
);

void _paintRoundGlasses(Canvas canvas, double t) {
  for (final (x, rx) in [
    (mix(-31, -24, t), mix(27.5, 29, t)),
    (mix(31, 45, t), mix(27.5, 23, t)),
  ]) {
    canvas.shape(
      Path()..addOval(
        Rect.fromCenter(center: Offset(x, 3), width: rx * 2, height: 54),
      ),
      const Color(0x0FFFFFFF),
      5,
    );
  }
  canvas.line(_roundFrame.at(t), 5);
}

// ───── 身體（不會動） ─────

final _neck = svgPath(
  'M -44 60 C -42 100 -46 122 -70 136 L 0 210 L 76 136 C 54 124 46 108 46 80 Z',
);
final _neckShade = svgPath(
  'M -44 72 C -26 104 0 122 22 121 C 34 119 42 112 46 100 '
  'C 47 112 52 122 60 128 C 40 160 6 168 -30 150 C -42 142 -48 134 -52 128 '
  'C -44 114 -44 92 -44 72 Z',
);
final _tee = svgPath(
  'M -74 132 C -44 182 46 184 80 132 L 130 170 L 130 520 L -130 520 '
  'L -130 170 Z',
);
final _collarBand = svgPath(
  'M -74 132 C -44 182 46 184 80 132 L 90 140 C 54 200 -50 198 -84 139 Z',
);
final _teeShade = svgPath(
  'M -60 200 C -46 300 -62 400 -48 520 L -130 520 L -130 190 Z',
);
final _teeFolds = svgPath(
  'M 20 230 C 40 280 26 340 44 400 M -10 330 C 2 370 -6 400 0 450',
);
final _shirt = [
  svgPath(
    'M -78 124 C -124 144 -178 150 -206 186 C -232 226 -244 340 -250 520 '
    'L -62 520 C -78 400 -62 270 -100 176 Z',
  ),
  svgPath(
    'M 84 124 C 128 144 184 150 212 186 C 236 226 248 340 254 520 '
    'L 76 520 C 90 400 76 270 108 176 Z',
  ),
];
final _shirtShade = [
  svgPath(
    'M -206 186 C -232 226 -244 340 -250 520 L -168 520 '
    'C -184 400 -186 290 -170 212 C -180 196 -192 190 -206 186 Z',
  ),
  svgPath(
    'M -100 176 C -62 270 -78 400 -62 520 L -88 520 '
    'C -100 400 -90 290 -118 200 Z',
  ),
  svgPath(
    'M 108 176 C 76 270 90 400 76 520 L 104 520 C 112 400 104 290 124 206 Z',
  ),
  svgPath(
    'M 190 270 C 200 350 192 430 200 520 L 218 520 C 214 430 218 350 190 270 Z',
  ),
];
final _shoulderLight = svgPath(
  'M 120 150 C 152 156 186 164 204 190 C 216 210 222 240 226 270 '
  'C 206 220 176 184 120 172 Z',
);
final _collars = [
  svgPath(
    'M -76 118 C -100 124 -118 134 -126 150 L -112 226 L -82 188 L -54 206 '
    'C -66 176 -76 146 -76 118 Z',
  ),
  svgPath(
    'M 82 118 C 106 124 124 134 132 150 L 120 226 L 88 188 L 60 206 '
    'C 72 176 82 146 82 118 Z',
  ),
];
final _lapels = [
  svgPath(
    'M -72 120 C -100 126 -120 138 -126 156 L -100 222 L -120 236 L '
    '-34 380 C -46 280 -66 200 -72 120 Z',
  ),
  svgPath(
    'M 72 120 C 100 126 120 138 126 156 L 100 222 L 120 236 L 34 '
    '380 C 46 280 66 200 72 120 Z',
  ),
];
final _vNeck = svgPath('M -74 132 L 4 262 L 80 132 C 46 150 -44 150 -74 132 Z');
final _vNeckEdge = svgPath('M -74 132 L 4 262 L 80 132');
final _collarbones = svgPath(
  'M -46 176 C -34 172 -22 174 -12 182 M 52 176 C 40 172 28 174 18 182',
);
final _necklace = svgPath('M -40 168 C -20 214 30 214 48 168');
final _headphoneBand = svgPath(
  'M -96 150 C -86 224 -30 236 6 236 C 46 236 92 222 100 150 L 82 144 '
  'C 76 196 40 210 6 210 C -30 210 -72 198 -78 144 Z',
);

/// 襯衫上的花：位置與角度。
const _flowers = [
  (-150.0, 250.0, 20.0),
  (-128.0, 340.0, -25.0),
  (-200.0, 340.0, 30.0),
  (158.0, 240.0, -20.0),
  (140.0, 340.0, 25.0),
  (212.0, 350.0, -15.0),
  (-150.0, 430.0, 10.0),
  (168.0, 430.0, -10.0),
];

void paintBody(Canvas canvas, CompanionCharacter who) {
  final skin = _Skin.of(who);
  final (shirt, shade, light, tee, teeShade) = switch (who) {
    CompanionCharacter.shades => const (
      Color(0xFFC8372D),
      Color(0xFF8E211F),
      Color(0xFFEE6A4B),
      Color(0xFF24202A),
      Color(0xFF121016),
    ),
    CompanionCharacter.curls => const (
      Color(0xFFD99A2B),
      Color(0xFFA66C17),
      Color(0xFFF3BE58),
      Color(0xFFFBF6EA),
      Color(0xFFD8CDBB),
    ),
    CompanionCharacter.chic => const (
      Color(0xFFEDE0CB),
      Color(0xFFC4B092),
      Color(0xFFFFF8EA),
      Color(0xFF24202A),
      Color(0xFF121016),
    ),
    CompanionCharacter.sweet => const (
      Color(0xFFF39AA6),
      Color(0xFFC96A7C),
      Color(0xFFFFC2C4),
      Color(0xFFFFFBF2),
      Color(0xFFE2D6C6),
    ),
  };
  if (who.isWoman) canvas.scale(0.86, 1); // 肩膀窄一點
  canvas
    ..shape(_neck, skin.base, 5.5)
    ..fill(_neckShade, skin.shade)
    ..shape(_tee, tee, 5);
  if (who != CompanionCharacter.chic) canvas.shape(_collarBand, teeShade, 3);
  canvas
    ..fill(_teeShade, teeShade)
    ..line(_teeFolds, 5, teeShade);
  if (who == CompanionCharacter.chic) {
    // V 領與鎖骨
    canvas
      ..fill(_vNeck, skin.base)
      ..line(_vNeckEdge, 5)
      ..fill(_neckShade, skin.shade)
      ..line(_collarbones, 3, skin.shade);
  }
  for (final half in _shirt) {
    canvas.shape(half, shirt, 6);
  }
  for (final fold in _shirtShade) {
    canvas.fill(fold, shade);
  }
  final collars = who == CompanionCharacter.chic ? _lapels : _collars;
  canvas
    ..fill(_shoulderLight, light)
    ..shape(collars[0], shirt, 5.5)
    ..shape(collars[1], light, 5.5);
  switch (who) {
    case CompanionCharacter.shades:
      canvas
        ..line(_necklace, 5, _gold)
        ..shape(
          Path()
            ..addOval(Rect.fromCircle(center: const Offset(6, 212), radius: 9)),
          _gold,
          3.5,
        );
      for (final (x, y, degrees) in _flowers) {
        canvas.placed(x, y, degrees: degrees, () {
          for (var i = 0; i < 5; i++) {
            canvas.placed(
              0,
              0,
              degrees: 72.0 * i,
              () => canvas.oval(0, -13, 7, 13, const Color(0xFFFFE1A6)),
            );
          }
          canvas.oval(0, 0, 5, 5, shade);
        });
      }
    case CompanionCharacter.chic:
      canvas
        ..line(_necklace, 3, _gold)
        ..oval(4, 203, 5, 5, _gold);
    case CompanionCharacter.sweet:
      for (final y in const [300.0, 370.0, 440.0]) {
        canvas.shape(
          Path()..addOval(Rect.fromCircle(center: Offset(98, y), radius: 8)),
          const Color(0xFFFFFBF2),
          3.5,
        );
      }
    case CompanionCharacter.curls:
      canvas.shape(_headphoneBand, const Color(0xFF2A2A33), 5);
      for (final (x, degrees) in const [(-92.0, 12.0), (96.0, -12.0)]) {
        canvas.placed(x, 175, degrees: degrees, () {
          canvas.shape(
            Path()..addRRect(
              RRect.fromRectAndRadius(
                Rect.fromCenter(center: Offset.zero, width: 40, height: 70),
                const Radius.circular(18),
              ),
            ),
            const Color(0xFFEFE7DA),
            5,
          );
        });
      }
  }
}
