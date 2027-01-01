import 'package:flutter/widgets.dart';

import 'character.dart';
import 'companion_mood.dart';
import 'scene.dart';

/// 一位旅伴的半身像，不會動；設定頁選聲音用。
class CompanionPortrait extends StatelessWidget {
  const CompanionPortrait({
    super.key,
    required this.character,
    required this.sky,
    this.talking = false,
  });

  final CompanionCharacter character;
  final Sky sky;
  final bool talking;

  @override
  Widget build(BuildContext context) => RepaintBoundary(
    child: CustomPaint(
      painter: _PortraitPainter(character, sky, talking: talking),
      size: Size.infinite,
    ),
  );
}

class _PortraitPainter extends CustomPainter {
  const _PortraitPainter(this.character, this.sky, {required this.talking});

  static const _top = -178.0; // 頭髮頂端再留一點天空
  static const _bottom = 196.0; // 露出肩膀

  final CompanionCharacter character;
  final Sky sky;
  final bool talking;

  @override
  void paint(Canvas canvas, Size size) {
    final area = Offset.zero & size;
    final scale = size.height / (_bottom - _top);
    canvas
      ..save()
      ..clipRect(area)
      ..drawRect(
        area,
        Paint()
          ..shader = LinearGradient(
            begin: Alignment.topCenter,
            end: Alignment.bottomCenter,
            colors: SceneColors.at(sky).sky,
            stops: const [0, 0.5, 1],
          ).createShader(area),
      )
      ..translate(size.width / 2, -_top * scale)
      ..scale(scale);
    paintBody(canvas, character);
    paintHead(
      canvas,
      character,
      CompanionPose(brow: 2, mouth: talking ? 0.7 : 0),
    );
    canvas.restore();
  }

  @override
  bool shouldRepaint(_PortraitPainter old) =>
      old.character != character || old.sky != sky || old.talking != talking;
}
