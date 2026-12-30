import 'dart:math' as math;

import 'package:buddy_tour/ui/companion/companion_mood.dart';
import 'package:buddy_tour/ui/companion/scene.dart';
import 'package:flutter/painting.dart';
import 'package:flutter_test/flutter_test.dart';

double contrast(Color a, Color b) {
  final x = a.computeLuminance(), y = b.computeLuminance();
  return (math.max(x, y) + 0.05) / (math.min(x, y) + 0.05);
}

void main() {
  test('the name of a place decides which building is drawn', () {
    for (final (name, kind) in const [
      ('艋舺龍山寺', PlaceKind.temple),
      ('霞海城隍廟', PlaceKind.temple),
      ('行天宮', PlaceKind.temple),
      ('臺北車站', PlaceKind.station),
      ('龍山寺站', PlaceKind.station),
      ('大安森林公園', PlaceKind.park),
      ('陽明山', PlaceKind.park),
      ('日月潭', PlaceKind.park),
      ('西門紅樓', PlaceKind.house),
      ('中山堂', PlaceKind.house),
      ('剝皮寮', PlaceKind.house),
      (null, PlaceKind.house),
    ]) {
      expect(PlaceKind.of(name), kind, reason: '$name');
    }
  });

  test('the text on the sky is easy to read at any time of day', () {
    for (final sky in Sky.values) {
      final colors = SceneColors.at(sky);
      expect(contrast(colors.text, colors.sky[0]), greaterThan(7));
      // 字最多寫到天空的三分之一，中間那個顏色是最壞的情況（大字要 3:1）
      expect(contrast(colors.text, colors.sky[1]), greaterThan(3.5));
    }
  });
}
