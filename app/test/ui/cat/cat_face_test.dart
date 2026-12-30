import 'package:buddy_tour/ui/cat/cat_face.dart';
import 'package:buddy_tour/ui/cat/cat_mood.dart';
// ignore: deprecated_member_use, 之後改用 material_ui（#72）
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  Future<void> pumpCat(
    WidgetTester tester,
    CatMood mood, {
    double? angle,
    bool still = false,
  }) => tester.pumpWidget(
    MediaQuery(
      data: MediaQueryData(disableAnimations: still),
      child: Directionality(
        textDirection: TextDirection.ltr,
        child: SizedBox(
          width: 390,
          height: 640,
          child: CatFace(
            mood: mood,
            angle: angle,
            sky: Sky.day,
            layout: CatLayout.fit(const Size(390, 640), top: 0),
          ),
        ),
      ),
    ),
  );

  CatPose pose(WidgetTester tester) =>
      tester.state<CatFaceState>(find.byType(CatFace)).pose;

  testWidgets('looks towards the place it is talking about', (tester) async {
    await pumpCat(tester, CatMood.telling, angle: 90, still: true);
    expect(pose(tester).gaze.dx, greaterThan(20));

    await pumpCat(tester, CatMood.telling, angle: -90, still: true);
    expect(pose(tester).gaze.dx, lessThan(-20));

    await pumpCat(tester, CatMood.telling, angle: 0, still: true);
    expect(pose(tester).gaze.dx, 0);

    await pumpCat(tester, CatMood.telling, still: true); // 還不知道方向
    expect(pose(tester).gaze.dx, 0);
  });

  testWidgets('moves its mouth while talking', (tester) async {
    await pumpCat(tester, CatMood.telling);
    final mouths = <double>{};
    for (var i = 0; i < 20; i++) {
      await tester.pump(const Duration(milliseconds: 100));
      mouths.add(pose(tester).mouth);
    }
    expect(mouths.length, greaterThan(4));

    await pumpCat(tester, CatMood.resting);
    await tester.pumpAndSettle(); // 不說話就停下來，不一直耗電
    expect(pose(tester).mouth, 0);
  });

  testWidgets('keeps still when the user asked for less motion', (
    tester,
  ) async {
    for (final mood in CatMood.values) {
      await pumpCat(tester, mood, still: true);
      await tester.pumpAndSettle();
      expect(tester.hasRunningAnimations, isFalse, reason: '$mood');
    }
  });

  testWidgets('every mood has its own face', (tester) async {
    final faces = <CatPose>{};
    for (final mood in CatMood.values) {
      await pumpCat(tester, mood, still: true);
      faces.add(pose(tester));
    }
    expect(faces.length, CatMood.values.length);
  });

  test('the face shrinks on a short screen and the nose stays inside', () {
    for (final size in const [Size(390, 640), Size(375, 420), Size(440, 720)]) {
      final layout = CatLayout.fit(size, top: 59);
      expect(layout.nose.left, greaterThan(0), reason: '$size');
      expect(
        layout.nose.bottom,
        lessThanOrEqualTo(size.height),
        reason: '$size',
      );
      expect(layout.bottom, lessThanOrEqualTo(size.height + 0.01));
      expect(layout.scale, lessThanOrEqualTo(size.width / 390 + 0.001));
    }
  });
}
