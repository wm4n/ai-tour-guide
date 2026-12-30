import 'package:flutter/widgets.dart';

/// 畫人物與街景共用的小工具：路徑用 SVG 的寫法（只有絕對座標的 M、L、C、Z）。

const ink = Color(0xFF17110F);

final _token = RegExp(r'[MLCZ]|-?[\d.]+');

List<Object> _parse(String data) => [
  for (final match in _token.allMatches(data))
    double.tryParse(match[0]!) ?? match[0]!,
];

Path _build(List<Object> tokens, double Function(int index) at) {
  final path = Path();
  var i = 0;
  double next() => at(i++);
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
      default:
        throw FormatException('路徑只能用 M、L、C、Z', tokens.join(' '));
    }
  }
  return path;
}

Path svgPath(String data) {
  final tokens = _parse(data);
  return _build(tokens, (i) => tokens[i] as double);
}

double mix(double a, double b, double t) => a + (b - a) * t;

/// 同一條線的兩個版本：正面、轉向右邊。中間的角度把數字內插，所以兩邊的結構要一樣。
class Morph {
  Morph(String front, String side)
    : _front = _parse(front),
      _side = _parse(side) {
    assert(
      _front.length == _side.length &&
          Iterable<int>.generate(_front.length).every(
            (i) => _front[i] is double
                ? _side[i] is double
                : _front[i] == _side[i],
          ),
      '兩個版本的結構不同：$front',
    );
  }

  final List<Object> _front;
  final List<Object> _side;

  Path at(double t) =>
      _build(_front, (i) => mix(_front[i] as double, _side[i] as double, t));
}

extension Pen on Canvas {
  void fill(Path path, Color color) => drawPath(path, Paint()..color = color);

  void line(Path path, double width, [Color color = ink]) => drawPath(
    path,
    Paint()
      ..color = color
      ..style = PaintingStyle.stroke
      ..strokeWidth = width
      ..strokeCap = StrokeCap.round
      ..strokeJoin = StrokeJoin.round,
  );

  /// 塗色再描邊。
  void shape(Path path, Color color, double width, [Color edge = ink]) {
    fill(path, color);
    line(path, width, edge);
  }

  void oval(double x, double y, double rx, double ry, Color color) => drawOval(
    Rect.fromCenter(center: Offset(x, y), width: rx * 2, height: ry * 2),
    Paint()..color = color,
  );

  void clipped(Path path, void Function() draw) {
    save();
    clipPath(path);
    draw();
    restore();
  }

  void placed(
    double x,
    double y,
    void Function() draw, {
    double degrees = 0,
    double scaleX = 1,
    double scaleY = 1,
  }) {
    save();
    translate(x, y);
    if (degrees != 0) rotate(degrees * 3.141592653589793 / 180);
    if (scaleX != 1 || scaleY != 1) scale(scaleX, scaleY);
    draw();
    restore();
  }
}
