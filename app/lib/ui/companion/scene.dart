import 'dart:math' as math;

import 'package:flutter/widgets.dart';

import 'companion_mood.dart';
import 'pen.dart';

/// 人物旁邊畫哪一種建築：看景點名稱裡的字，分不出來就是老街屋。
enum PlaceKind {
  temple,
  station,
  park,
  house;

  static final _station = RegExp(r'車站|驛|站$');
  static final _temple = RegExp(r'[廟寺宮祠庵]');
  static final _park = RegExp(r'公園|花園|植物園|森林|步道|濕地|綠地|瀑布|[山湖潭溪]$');

  static PlaceKind of(String? name) {
    if (name == null) return house;
    if (_station.hasMatch(name)) return station;
    if (_temple.hasMatch(name)) return temple;
    return _park.hasMatch(name) ? park : house;
  }
}

/// 一種天色的配色。
class SceneColors {
  const SceneColors._({
    required this.sky,
    required this.text,
    required this.orb,
    required this.far,
    required this.farWindow,
    required this.wall,
    required this.dim,
    required this.ground,
  });

  final List<Color> sky; // 由上到下
  final Color text; // 寫在天空上的字
  final Color orb; // 太陽或月亮
  final Color far; // 遠處的房子
  final Color farWindow;
  final Color wall; // 景點那棟的牆
  final Color dim; // 還沒亮時的屋頂與窗
  final Color ground;

  static const _day = SceneColors._(
    sky: [Color(0xFF7CC4E4), Color(0xFFA9DCE8), Color(0xFFFFEBC2)],
    text: Color(0xFF14202F),
    orb: Color(0xFFFFF6D6),
    far: Color(0xFF6C9DBB),
    farWindow: Color(0xFFD4ECF3),
    wall: Color(0xFF33476B),
    dim: Color(0xFF7D9DB8),
    ground: Color(0xFFB9A98A),
  );
  static const _dusk = SceneColors._(
    sky: [Color(0xFF4B2A6B), Color(0xFFD4516B), Color(0xFFFFC277)],
    text: Color(0xFFFFFFFF),
    orb: Color(0xFFFFE6A8),
    far: Color(0xFF5B2B5E),
    farWindow: Color(0xFFFFD34E),
    wall: Color(0xFF3A1A3F),
    dim: Color(0xFF6B3A6E),
    ground: Color(0xFF8A5140),
  );
  static const _night = SceneColors._(
    sky: [Color(0xFF0F1533), Color(0xFF26306B), Color(0xFF5B4A86)],
    text: Color(0xFFFFFFFF),
    orb: Color(0xFFF3EFD9),
    far: Color(0xFF1C2450),
    farWindow: Color(0xFFE0B84A),
    wall: Color(0xFF161C42),
    dim: Color(0xFF3E4A8C),
    ground: Color(0xFF232A55),
  );

  static SceneColors at(Sky sky) => switch (sky) {
    Sky.day => _day,
    Sky.dusk => _dusk,
    Sky.night => _night,
  };
}

const _roof = Color(0xFFE8574A);
const _lamp = Color(0xFFFFD34E);
const _leaf = Color(0xFF4E8F5B);

/// 天空與街景。景點那棟在 [onLeft] 那一側，[lit] 是正在介紹它。
class ScenePainter extends CustomPainter {
  const ScenePainter({
    required this.sky,
    required this.kind,
    required this.lit,
    required this.onLeft,
    required this.clearTop,
  });

  final Sky sky;
  final PlaceKind kind;
  final bool lit;
  final bool onLeft;

  /// 上面留給文字的高度。
  final double clearTop;

  static const _groundHeight = 118.0;
  static const _tallest = 262.0; // 最高的房子

  @override
  void paint(Canvas canvas, Size size) {
    final colors = SceneColors.at(sky);
    final all = Offset.zero & size;
    canvas.drawRect(
      all,
      Paint()
        ..shader = LinearGradient(
          begin: Alignment.topCenter,
          end: Alignment.bottomCenter,
          colors: colors.sky,
          stops: const [0, 0.5, 1],
        ).createShader(all),
    );
    // 以 390 寬為準；原點在地面的最左邊，往上是負的
    final scale = size.width / 390;
    canvas
      ..save()
      ..clipRect(all);
    if (onLeft) {
      canvas
        ..translate(size.width, 0)
        ..scale(-1, 1);
    }
    // 畫面太矮時房子往下沉（底部被裁掉），不擋到文字
    final sunk = math.max<double>(
      0,
      clearTop + (_tallest + _groundHeight) * scale - size.height,
    );
    canvas
      ..translate(0, size.height + sunk - _groundHeight * scale)
      ..scale(scale)
      ..oval(60, -200, 56, 56, colors.orb);
    _paintTower(canvas, colors);
    canvas.placed(60, 0, () => _house(canvas, colors.far, colors.farWindow));
    canvas.drawRect(
      const Rect.fromLTRB(0, 0, 390, _groundHeight + 1),
      Paint()..color = colors.ground,
    );
    final light = lit ? _lamp : colors.dim;
    final roof = lit ? _roof : colors.dim;
    switch (kind) {
      case PlaceKind.temple:
        canvas.placed(214, 0, () => _temple(canvas, colors.wall, roof, light));
      case PlaceKind.station:
        canvas.placed(232, 0, () => _station(canvas, colors.wall, roof, light));
      case PlaceKind.park:
        final leaf = lit ? _leaf : colors.dim;
        canvas.placed(228, 0, () => _park(canvas, colors.wall, leaf, roof));
      case PlaceKind.house:
        canvas
          ..placed(
            340,
            0,
            () => _house(canvas, colors.wall, colors.dim, edge: 4),
          )
          ..placed(
            246,
            0,
            scaleX: 1.12,
            scaleY: 1.12,
            () => _house(canvas, lit ? _roof : colors.wall, light, edge: 4),
          );
    }
    canvas.restore();
  }

  void _paintTower(Canvas canvas, SceneColors colors) {
    canvas.drawRect(
      const Rect.fromLTRB(-12, -250, 64, 0),
      Paint()..color = colors.far,
    );
    for (var row = 0; row < 6; row++) {
      for (var column = 0; column < 3; column++) {
        if ((row * 3 + column) % 4 == 1) continue; // 有幾扇沒開燈
        canvas.drawRect(
          Rect.fromLTWH(-2 + column * 20, -232 + row * 38, 12, 20),
          Paint()..color = colors.farWindow,
        );
      }
    }
  }

  static final _houseWall = svgPath(
    'M 0 0 L 0 -170 L 20 -170 C 36 -200 56 -200 72 -170 L 92 -170 L 92 0 Z',
  );
  static final _arcade = svgPath(
    'M 16 0 L 16 -34 C 34 -53 58 -53 76 -34 L 76 0 Z',
  );

  /// 老街屋：山牆、兩排窗、騎樓。
  static void _house(
    Canvas canvas,
    Color wall,
    Color light, {
    double edge = 0,
  }) {
    canvas.fill(_houseWall, wall);
    if (edge > 0) canvas.line(_houseWall, edge);
    canvas.oval(46, -174, 8, 8, light);
    for (var row = 0; row < 2; row++) {
      for (var column = 0; column < 3; column++) {
        canvas.drawRect(
          Rect.fromLTWH(12 + column * 25, -144 + row * 50, 18, 30),
          Paint()..color = light,
        );
      }
    }
    canvas.fill(_arcade, light);
  }

  static final _templeWall = svgPath('M 20 0 L 20 -92 L 220 -92 L 220 0 Z');
  static final _lowerRoof = svgPath(
    'M -8 -84 C 24 -92 36 -112 44 -132 L 196 -132 C 204 -112 216 -92 248 -84 '
    'C 232 -80 214 -80 200 -84 L 40 -84 C 26 -80 8 -80 -8 -84 Z',
  );
  static final _upperWall = svgPath(
    'M 52 -128 L 188 -128 L 188 -150 L 52 -150 Z',
  );
  static final _upperRoof = svgPath(
    'M 30 -146 C 58 -152 66 -170 72 -190 C 100 -180 140 -180 168 -190 '
    'C 174 -170 182 -152 210 -146 C 196 -142 186 -142 178 -146 L 62 -146 '
    'C 54 -142 44 -142 30 -146 Z',
  );
  static final _swallowtails = svgPath(
    'M 72 -190 C 64 -202 55 -207 46 -204 C 55 -201 61 -194 62 -184 Z '
    'M 168 -190 C 176 -202 185 -207 194 -204 C 185 -201 179 -194 178 -184 Z',
  );
  static final _templeDoors = svgPath(
    'M 96 0 L 96 -62 L 144 -62 L 144 0 Z M 42 0 L 42 -54 L 76 -54 L 76 0 Z '
    'M 164 0 L 164 -54 L 198 -54 L 198 0 Z',
  );

  static void _temple(Canvas canvas, Color wall, Color roof, Color light) {
    canvas
      ..shape(_templeWall, wall, 5)
      ..shape(_lowerRoof, roof, 5)
      ..shape(_upperWall, wall, 5)
      ..shape(_upperRoof, roof, 5)
      ..shape(_swallowtails, light, 4)
      ..shape(
        Path()..addOval(
          Rect.fromCircle(center: const Offset(120, -196), radius: 9),
        ),
        light,
        4,
      )
      ..shape(_templeDoors, light, 4);
    for (final x in const [86.0, 154.0]) {
      canvas.shape(
        Path()..addOval(
          Rect.fromCenter(center: Offset(x, -66), width: 18, height: 24),
        ),
        roof,
        4,
      );
    }
  }

  static final _stationWall = svgPath('M 0 0 L 0 -92 L 190 -92 L 190 0 Z');
  static final _stationRoof = svgPath('M -14 -90 L 95 -172 L 204 -90 Z');
  static final _stationDoors = svgPath(
    'M 66 0 L 66 -62 L 92 -62 L 92 0 Z M 98 0 L 98 -62 L 124 -62 L 124 0 Z '
    'M 18 -26 L 18 -62 L 48 -62 L 48 -26 Z '
    'M 142 -26 L 142 -62 L 172 -62 L 172 -26 Z',
  );
  static final _clockHands = svgPath('M 95 -138 L 95 -124 L 105 -124');

  static void _station(Canvas canvas, Color wall, Color roof, Color light) {
    canvas
      ..shape(_stationWall, wall, 5)
      ..shape(_stationRoof, roof, 5)
      ..shape(
        Path()..addOval(
          Rect.fromCircle(center: const Offset(95, -124), radius: 20),
        ),
        light,
        4,
      )
      ..line(_clockHands, 4)
      ..shape(_stationDoors, light, 4);
  }

  static final _pavilionRoof = svgPath(
    'M 40 -84 C 70 -94 88 -112 98 -138 C 108 -112 126 -94 156 -84 Z',
  );
  static final _pavilionPosts = svgPath(
    'M 60 0 L 60 -82 M 136 0 L 136 -82 M 52 -26 L 144 -26',
  );

  /// 樹與涼亭。
  static void _park(Canvas canvas, Color trunk, Color leaf, Color roof) {
    void tree(double x, double height, double radius) {
      canvas
        ..line(
          Path()
            ..moveTo(x, 0)
            ..lineTo(x, -height),
          10,
          trunk,
        )
        ..shape(
          Path()..addOval(
            Rect.fromCircle(
              center: Offset(x, -height - radius * 0.6),
              radius: radius,
            ),
          ),
          leaf,
          5,
        );
    }

    tree(20, 70, 44);
    canvas
      ..line(_pavilionPosts, 9, trunk)
      ..shape(_pavilionRoof, roof, 5);
    tree(168, 90, 52);
  }

  @override
  bool shouldRepaint(ScenePainter old) =>
      old.sky != sky ||
      old.kind != kind ||
      old.lit != lit ||
      old.onLeft != onLeft ||
      old.clearTop != clearTop;
}
