part of 'character.dart';

// 兩位女生的臉、眉、唇與頭髮；眼睛、鼻子、身體和另外兩位共用。

final _womanFace = Morph(
  'M -68 -70 C -73 -34 -73 0 -69 25 C -66 50 -57 70 -43 88 '
      'C -30 103 -15 111 0 111 C 15 111 30 103 43 88 C 57 70 66 50 69 25 '
      'C 69 14 70 2 70 -10 C 71 -22 71 -36 69 -52 C 69 -90 48 -112 0 -112 '
      'C -48 -112 -70 -90 -68 -70 Z',
  'M -64 -70 C -70 -34 -70 0 -66 24 C -63 50 -55 69 -40 86 '
      'C -24 103 -4 111 14 111 C 28 111 39 103 49 88 C 60 71 68 48 71 24 '
      'C 72 10 67 2 67 -8 C 68 -22 74 -30 72 -48 C 70 -84 58 -110 0 -112 '
      'C -46 -112 -60 -96 -64 -70 Z',
);
final _roundFace = Morph(
  'M -69 -70 C -75 -34 -76 0 -73 26 C -70 52 -61 72 -46 88 C -31 '
      '102 -15 109 0 109 C 15 109 31 102 46 88 C 61 72 70 52 73 26 C '
      '74 14 75 2 74 -10 C 74 -22 73 -36 70 -52 C 70 -90 48 -112 0 '
      '-112 C -48 -112 -71 -90 -69 -70 Z',
  'M -65 -70 C -72 -34 -74 0 -71 26 C -68 52 -59 71 -43 87 C -26 '
      '102 -4 109 13 109 C 28 109 41 102 51 88 C 63 71 71 50 74 26 C '
      '76 12 71 2 70 -8 C 71 -22 76 -30 73 -48 C 71 -84 58 -110 0 '
      '-112 C -46 -112 -61 -96 -65 -70 Z',
);

/// 平一點的眉毛，看起來溫和。
final _womanBrows = [
  Morph(
    'M -54 -24 C -42 -33 -26 -35 -11 -31 L -11 -25 C -26 -28 -42 -26 -53 -19 Z',
    'M -50 -25 C -38 -35 -20 -36 -4 -31 L -5 -25 C -20 -29 -38 -27 -49 -20 Z',
  ),
  Morph(
    'M 11 -31 C 26 -35 42 -33 54 -24 L 53 -19 C 42 -26 26 -28 11 -25 Z',
    'M 29 -31 C 38 -36 53 -36 64 -26 L 63 -21 C 53 -28 41 -29 30 -25 Z',
  ),
];

/// 中分長捲髮：落在肩膀前面的兩側，以及頭頂。
final _longBack = [
  Morph(
    'M -50 -110 C -80 -104 -98 -50 -98 20 C -94 70 -112 100 -108 '
        '150 C -105 195 -116 218 -106 262 C -84 270 -62 258 -48 238 C '
        '-58 210 -40 180 -46 150 C -52 118 -34 104 -36 84 C -44 50 -50 '
        '20 -50 -20 Z',
    'M -46 -110 C -78 -104 -102 -50 -105 20 C -102 70 -118 100 -112 '
        '150 C -108 195 -116 218 -106 262 C -82 270 -58 258 -42 238 C '
        '-52 210 -34 180 -40 150 C -46 118 -24 104 -26 84 C -38 50 -46 '
        '20 -46 -20 Z',
  ),
  Morph(
    'M 50 -110 C 80 -104 98 -50 98 20 C 94 70 112 100 108 150 C 105 '
        '195 116 218 106 262 C 84 270 62 258 48 238 C 58 210 40 180 46 '
        '150 C 52 118 34 104 36 84 C 44 50 50 20 50 -20 Z',
    'M 56 -110 C 84 -100 94 -46 93 20 C 91 66 106 98 104 146 C 102 '
        '190 116 216 104 256 C 84 264 64 254 52 234 C 62 208 42 178 46 '
        '148 C 42 118 30 104 36 84 C 50 50 60 20 60 -20 Z',
  ),
];
final _partedLine = Morph(
  'M 70 66 C 74 20 71 -20 60 -48 C 48 -76 20 -90 0 -112 C -20 -90 '
      '-48 -76 -60 -48 C -71 -20 -74 20 -70 66',
  'M 78 40 C 82 6 82 -26 76 -50 C 66 -76 42 -92 22 -112 C -2 -90 '
      '-36 -76 -50 -48 C -63 -20 -70 20 -66 66',
);
final _partedCap = Morph(
  'M -70 66 C -88 10 -97 -50 -85 -92 C -72 -130 -38 -150 0 -146 C '
      '38 -150 72 -130 85 -92 C 97 -50 88 10 70 66 C 74 20 71 -20 60 '
      '-48 C 48 -76 20 -90 0 -112 C -20 -90 -48 -76 -60 -48 C -71 -20 '
      '-74 20 -70 66 Z',
  'M -66 66 C -86 10 -96 -50 -81 -92 C -66 -130 -28 -150 14 -146 '
      'C 52 -150 86 -128 90 -92 C 95 -56 90 -6 78 40 C 82 6 82 -26 76 '
      '-50 C 66 -76 42 -92 22 -112 C -2 -90 -36 -76 -50 -48 C -63 -20 '
      '-70 20 -66 66 Z',
);
final _partedShine = [
  Morph(
    'M -74 -60 C -70 -96 -46 -122 -14 -132 C -36 -114 -54 -90 -60 '
        '-58 Z',
    'M -68 -60 C -64 -98 -36 -124 4 -132 C -20 -114 -42 -90 -50 -58 '
        'Z',
  ),
  Morph(
    'M 74 -60 C 70 -96 46 -122 14 -132 C 36 -114 54 -90 60 -58 Z',
    'M 82 -62 C 80 -96 62 -120 36 -132 C 52 -114 66 -90 72 -60 Z',
  ),
];

/// 及肩、髮尾外翹。
final _shoulderBack = [
  Morph(
    'M -50 -110 C -80 -104 -99 -50 -101 20 C -100 60 -100 92 -104 '
        '122 C -106 142 -114 154 -126 160 C -104 174 -68 170 -48 148 C '
        '-42 126 -34 106 -36 86 C -46 50 -50 20 -50 -20 Z',
    'M -46 -110 C -78 -104 -104 -50 -108 20 C -108 60 -106 92 -110 '
        '122 C -112 142 -120 154 -130 160 C -104 174 -64 170 -40 146 C '
        '-36 126 -24 106 -26 86 C -38 50 -46 20 -46 -20 Z',
  ),
  Morph(
    'M 50 -110 C 80 -104 99 -50 101 20 C 100 60 100 92 104 122 C '
        '106 142 114 154 126 160 C 104 174 68 170 48 148 C 42 126 34 '
        '106 36 86 C 46 50 50 20 50 -20 Z',
    'M 56 -110 C 84 -100 94 -46 95 20 C 94 58 94 88 98 116 C 100 '
        '136 108 148 120 154 C 98 168 66 164 46 144 C 42 124 36 106 38 '
        '86 C 50 50 60 20 60 -20 Z',
  ),
];
final _softLine = Morph(
  'M 71 66 C 75 20 71 -30 60 -60 C 44 -84 22 -92 0 -92 C -22 -92 '
      '-44 -84 -60 -60 C -71 -30 -75 20 -71 66',
  'M 79 40 C 83 6 82 -34 76 -62 C 60 -84 40 -92 20 -92 C -4 -92 '
      '-34 -84 -50 -60 C -63 -30 -71 20 -67 66',
);
final _softCap = Morph(
  'M -71 66 C -90 10 -98 -50 -86 -92 C -74 -130 -38 -146 0 -146 C '
      '38 -146 74 -130 86 -92 C 98 -50 90 10 71 66 C 75 20 71 -30 60 '
      '-60 C 44 -84 22 -92 0 -92 C -22 -92 -44 -84 -60 -60 C -71 -30 '
      '-75 20 -71 66 Z',
  'M -67 66 C -88 10 -96 -50 -82 -92 C -68 -130 -28 -146 12 -146 '
      'C 52 -146 87 -128 91 -92 C 96 -56 91 -6 79 40 C 83 6 82 -34 76 '
      '-62 C 60 -84 40 -92 20 -92 C -4 -92 -34 -84 -50 -60 C -63 -30 '
      '-71 20 -67 66 Z',
);
final _softShine = Morph(
  'M -72 -84 C -56 -112 -28 -126 0 -126 C 28 -126 56 -112 72 -84 '
      'C 52 -102 26 -110 0 -110 C -26 -110 -52 -102 -72 -84 Z',
  'M -66 -84 C -48 -112 -16 -126 14 -126 C 44 -126 68 -112 78 -84 '
      'C 62 -102 40 -110 14 -110 C -14 -110 -44 -102 -66 -84 Z',
);

// 髮絲的亮線與暗線（右半邊；左半邊左右對調）。
final _longGloss = svgPath(
  'M 88 -10 C 86 50 98 90 94 146 C 92 176 100 200 96 226',
);
final _longFolds = svgPath(
  'M 76 40 C 72 90 82 120 76 160 C 72 190 82 210 78 236 M 62 96 C '
  '70 124 58 150 62 180 C 66 204 64 220 60 234',
);
final _shortGloss = svgPath('M 90 -20 C 90 40 88 80 94 124');
final _shortFolds = svgPath(
  'M 76 50 C 74 90 76 120 90 148 M 60 100 C 60 124 64 138 72 150',
);

/// 空氣瀏海的一撮：髮根、髮尾、寬度；中間透出額頭。
const _wisps = [
  (-46.0, -60.0, 20.0),
  (-29.0, -38.0, 19.0),
  (-11.0, -15.0, 18.0),
  (11.0, 15.0, 18.0),
  (29.0, 38.0, 19.0),
  (46.0, 60.0, 20.0),
];

void _paintHairBehind(
  Canvas canvas,
  CompanionCharacter who,
  double t,
  Color hair,
) {
  final chic = who == CompanionCharacter.chic;
  final locks = [
    for (final lock in chic ? _longBack : _shoulderBack) lock.at(t),
  ];
  // 先描完全部的邊再一起填色：重疊的地方不會有線
  final hairs = [(chic ? _partedCap : _softCap).at(t), ...locks];
  for (final part in hairs) {
    canvas.line(part, 9);
  }
  for (final part in hairs) {
    canvas.fill(part, hair);
  }
  final gloss = chic ? const Color(0xFF6B4436) : const Color(0xFFA87052);
  for (final (i, lock) in locks.indexed) {
    final side = i == 0 ? -1.0 : 1.0;
    canvas.clipped(lock, () {
      canvas.placed(0, 0, scaleX: side, () {
        canvas
          ..line(chic ? _longGloss : _shortGloss, 6, gloss)
          ..line(chic ? _longFolds : _shortFolds, 3, ink);
      });
    });
  }
}

void _paintHairFront(
  Canvas canvas,
  CompanionCharacter who,
  double t,
  Color hair,
) {
  if (who == CompanionCharacter.chic) {
    canvas
      ..fill(_partedCap.at(t), hair)
      ..line(_partedLine.at(t), 4.5);
    for (final shine in _partedShine) {
      canvas.fill(shine.at(t), const Color(0xFF6B4436));
    }
    for (final x in [mix(-78, -74, t), mix(78, 82, t)]) {
      canvas
        ..line(
          Path()
            ..moveTo(x, 50)
            ..lineTo(x, 84),
          8,
        )
        ..line(
          Path()
            ..moveTo(x, 50)
            ..lineTo(x, 84),
          4,
          _gold,
        )
        ..shape(
          Path()..addOval(Rect.fromCircle(center: Offset(x, 90), radius: 7)),
          const Color(0xFFFFFDF6),
          3,
        );
    }
  } else {
    for (final (root, tip, width) in _wisps) {
      final x = mix(root, 16 + root * 0.95, t),
          end = mix(tip, 16 + tip * 0.9, t);
      canvas.fill(
        Path()
          ..moveTo(x - width / 2, -100)
          ..cubicTo(x - width / 2, -76, end - 6, -58, end, -40)
          ..cubicTo(end + 5, -58, x + width / 2, -76, x + width / 2, -100)
          ..close(),
        hair,
      );
    }
    canvas
      ..fill(_softCap.at(t), hair)
      ..line(_softLine.at(t), 4.5)
      ..fill(_softShine.at(t), const Color(0xFFA87052));
  }
}

const _lip = Color(0xFFD9566A);

void _paintLips(Canvas canvas, double t, double open, double smile) {
  final centre = mix(0, 15, t);
  final width =
      mix(0.66, 1.02, ((smile + 1) / 2).clamp(0.0, 1.0).toDouble()) *
      (1 - 0.12 * open);
  double px(double v) => centre + v * width;
  final y = 70 - 3 * math.max<double>(0, smile);
  if (open < 0.09) {
    final bend = 73 + 8 * smile;
    Path crescent(double other) => Path()
      ..moveTo(px(-27), y + 1)
      ..cubicTo(px(-14), bend, px(14), bend, px(27), y + 1)
      ..cubicTo(px(14), other, px(-14), other, px(-27), y + 1)
      ..close();
    canvas
      ..fill(crescent(bend - 7), _lip)
      ..fill(crescent(bend + 9), const Color(0xFFEE8A92))
      ..line(
        Path()
          ..moveTo(px(-28), y + 1)
          ..cubicTo(px(-14), bend, px(14), bend, px(28), y + 1),
        3.4,
      );
    return;
  }
  final bottom = 75 + 22 * open;
  final corner = mix(y + 4, y + 18, open);
  final lips = Path()
    ..moveTo(px(-28), y)
    ..cubicTo(px(-12), y + 5, px(12), y + 5, px(28), y)
    ..cubicTo(px(26), corner, px(15), bottom, px(0), bottom)
    ..cubicTo(px(-15), bottom, px(-26), corner, px(-28), y)
    ..close();
  canvas
    ..line(lips, 11)
    ..line(lips, 6, _lip)
    ..fill(lips, const Color(0xFF5B1D1E))
    ..clipped(lips, () {
      canvas
        ..oval(centre, bottom + 2, 14, 7, const Color(0xFFD5605A))
        ..fill(
          Path()
            ..moveTo(px(-32), y - 6)
            ..lineTo(px(32), y - 6)
            ..lineTo(px(32), y + 6)
            ..cubicTo(px(16), y + 12, px(-16), y + 12, px(-32), y + 6)
            ..close(),
          const Color(0xFFFFFDF6),
        );
    });
}
