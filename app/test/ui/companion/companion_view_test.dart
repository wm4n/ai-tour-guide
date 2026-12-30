import 'dart:typed_data';
import 'dart:ui' as ui;

import 'package:buddy_tour/ui/companion/character.dart';
import 'package:buddy_tour/ui/companion/companion_mood.dart';
import 'package:buddy_tour/ui/companion/companion_view.dart';
import 'package:buddy_tour/ui/companion/scene.dart';
// ignore: deprecated_member_use, 之後改用 material_ui（#72）
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  Future<void> pumpView(
    WidgetTester tester,
    CompanionMood mood, {
    CompanionCharacter character = CompanionCharacter.shades,
    double? angle,
    bool still = false,
    bool reduceMotion = false,
    bool covered = false,
  }) => tester.pumpWidget(
    MediaQuery(
      data: MediaQueryData(
        disableAnimations: still,
        reduceMotion: reduceMotion,
      ),
      child: Directionality(
        textDirection: TextDirection.ltr,
        child: TickerMode(
          enabled: !covered,
          child: Center(
            child: SizedBox(
              width: 390,
              height: 640,
              child: CompanionView(
                character: character,
                mood: mood,
                place: '龍山寺',
                angle: angle,
                sky: Sky.day,
                clearTop: 180,
              ),
            ),
          ),
        ),
      ),
    ),
  );

  CompanionViewState view(WidgetTester tester) =>
      tester.state<CompanionViewState>(find.byType(CompanionView));
  CompanionPose pose(WidgetTester tester) => view(tester).pose;

  /// 接下來一秒（120 Hz）排了幾個畫面：每一個都要耗電，就算長得一樣。
  Future<int> framesInASecond(WidgetTester tester) async {
    var frames = 0;
    for (var i = 0; i < 120; i++) {
      await tester.binding.delayed(const Duration(microseconds: 8333));
      if (!tester.binding.hasScheduledFrame) continue;
      frames++;
      await tester.pump();
    }
    return frames;
  }

  testWidgets('turns towards the place it is talking about', (tester) async {
    await pumpView(tester, CompanionMood.telling, still: true);
    expect(pose(tester).turn, 1); // 還不知道方向：看向畫面右邊的街景

    await pumpView(tester, CompanionMood.telling, angle: -90, still: true);
    expect(view(tester).onLeft, isTrue);
    expect(pose(tester).turn, -1);

    await pumpView(tester, CompanionMood.telling, angle: 90, still: true);
    expect(view(tester).onLeft, isFalse);
    expect(pose(tester).turn, 1);
  });

  testWidgets('does not flip back and forth for a place straight ahead', (
    tester,
  ) async {
    await pumpView(tester, CompanionMood.telling, angle: -90, still: true);
    for (final angle in [-10.0, 10.0, -5.0, 25.0, 175.0, -175.0]) {
      await pumpView(tester, CompanionMood.telling, angle: angle, still: true);
      expect(view(tester).onLeft, isTrue, reason: '$angle');
    }
    await pumpView(tester, CompanionMood.telling, angle: 40, still: true);
    expect(view(tester).onLeft, isFalse);
  });

  testWidgets('looks at you while you talk with it', (tester) async {
    for (final mood in [CompanionMood.listening, CompanionMood.answering]) {
      await pumpView(tester, mood, angle: 90, still: true);
      expect(pose(tester).turn, 0, reason: '$mood');
      expect(pose(tester).glassesUp, 1, reason: '$mood');
    }
  });

  /// 畫出來的樣子（像素）。
  Future<Uint8List> pixels(
    WidgetTester tester,
    void Function(Canvas canvas) draw,
  ) async => (await tester.runAsync(() async {
    final recorder = ui.PictureRecorder();
    draw(Canvas(recorder)..translate(150, 170));
    final image = await recorder.endRecording().toImage(300, 460);
    return (await image.toByteData())!.buffer.asUint8List();
  }))!;

  int changed(Uint8List a, Uint8List b) {
    var count = 0;
    for (var i = 0; i < a.length; i += 4) {
      if ([0, 1, 2].any((c) => (a[i + c] - b[i + c]).abs() > 40)) count++;
    }
    return count;
  }

  testWidgets('no head reaches into the text above it', (tester) async {
    for (final character in CompanionCharacter.values) {
      for (final turn in [-1.0, 0.0, 1.0]) {
        final head = await pixels(
          tester,
          (canvas) => paintHead(canvas, character, CompanionPose(turn: turn)),
        );
        final first = head.indexWhere((byte) => byte > 128) ~/ (300 * 4);
        expect(first - 170, greaterThanOrEqualTo(-151), reason: '$character');
      }
    }
  });

  testWidgets('nothing flips over when the head passes the middle', (
    tester,
  ) async {
    for (final character in CompanionCharacter.values) {
      for (final up in [0.0, 1.0]) {
        final [left, right] = [
          for (final turn in [-0.001, 0.001])
            await pixels(
              tester,
              (canvas) => paintHead(
                canvas,
                character,
                CompanionPose(turn: turn, glassesUp: up),
              ),
            ),
        ];
        expect(changed(left, right), lessThan(400), reason: '$character $up');
      }
    }
  });

  testWidgets('the street follows the side, the place and the story', (
    tester,
  ) async {
    ScenePainter scene() => tester
        .widgetList<CustomPaint>(find.byType(CustomPaint))
        .map((paint) => paint.painter)
        .whereType<ScenePainter>()
        .single;
    await pumpView(tester, CompanionMood.telling, angle: -90, still: true);
    expect((scene().onLeft, scene().lit), (true, true));
    expect(scene().kind, PlaceKind.temple);
    await pumpView(tester, CompanionMood.answering, angle: 90, still: true);
    expect((scene().onLeft, scene().lit), (false, false));
  });

  testWidgets('another character or side redraws the head and the body', (
    tester,
  ) async {
    List<CustomPainter> painters() => [
      for (final paint in tester.widgetList<CustomPaint>(
        find.byType(CustomPaint),
      )) ...[?paint.painter, ?paint.foregroundPainter],
    ];
    await pumpView(tester, CompanionMood.ready, still: true);
    final before = painters();
    await pumpView(tester, CompanionMood.ready, still: true);
    for (final (i, painter) in painters().indexed) {
      expect(painter.shouldRepaint(before[i]), isFalse, reason: '$painter');
    }
    await pumpView(tester, CompanionMood.ready, angle: -90, still: true);
    for (final (i, painter) in painters().indexed) {
      expect(painter.shouldRepaint(before[i]), isTrue, reason: '$painter');
    }
    final leftSide = painters();
    await pumpView(
      tester,
      CompanionMood.ready,
      character: CompanionCharacter.curls,
      still: true,
    );
    expect(
      [
        for (final (i, painter) in painters().indexed)
          painter.shouldRepaint(leftSide[i]),
      ],
      [false, true, true], // 街景不變，身體與頭要換
    );
  });

  testWidgets('draws every character in every mood, turned either way', (
    tester,
  ) async {
    for (final character in CompanionCharacter.values) {
      for (final mood in CompanionMood.values) {
        for (final angle in [-90.0, 90.0]) {
          await pumpView(tester, mood, character: character, angle: angle);
          await tester.pump(const Duration(milliseconds: 300)); // 轉到一半
          expect(tester.takeException(), isNull, reason: '$character $mood');
        }
      }
    }
  });

  testWidgets('moves its mouth while talking', (tester) async {
    await pumpView(tester, CompanionMood.telling);
    final mouths = <double>{};
    for (var i = 0; i < 20; i++) {
      await tester.pump(const Duration(milliseconds: 100));
      mouths.add(pose(tester).mouth);
    }
    expect(mouths.length, greaterThan(4));

    await pumpView(tester, CompanionMood.resting);
    await tester.pump(const Duration(seconds: 3)); // 不說話就停下來，不一直耗電
    expect(pose(tester).mouth, 0);
    expect(await framesInASecond(tester), 0);
    expect(view(tester).moving, isFalse); // 計時器也停了，不是空轉
  });

  testWidgets('keeps nodding for as long as you talk', (tester) async {
    await pumpView(tester, CompanionMood.listening);
    await tester.pump(const Duration(seconds: 6));
    var deepest = 0.0;
    for (var i = 0; i < 30; i++) {
      await tester.pump(const Duration(milliseconds: 100));
      if (pose(tester).nod > deepest) deepest = pose(tester).nod;
    }
    expect(deepest, greaterThan(1.5));
  });

  testWidgets('keeps still when the user asked for less motion', (
    tester,
  ) async {
    for (final mood in CompanionMood.values) {
      await pumpView(tester, mood, still: true);
      expect(await framesInASecond(tester), 0, reason: '$mood');
    }
  });

  testWidgets('the iPhone setting for less motion counts too', (tester) async {
    await pumpView(tester, CompanionMood.telling, reduceMotion: true);
    expect(await framesInASecond(tester), 0); // iOS 只會設 reduceMotion
  });

  testWidgets('draws at most twelve times a second', (tester) async {
    await pumpView(tester, CompanionMood.telling);
    expect(await framesInASecond(tester), inInclusiveRange(5, 13));
  });

  testWidgets('rests while another page covers it', (tester) async {
    await pumpView(tester, CompanionMood.telling);
    await pumpView(tester, CompanionMood.telling, covered: true);
    expect(await framesInASecond(tester), 0);

    await pumpView(tester, CompanionMood.telling);
    expect(await framesInASecond(tester), greaterThan(4));
  });

  testWidgets('rests while the app is in the background', (tester) async {
    final binding = tester.binding;
    await pumpView(tester, CompanionMood.telling);
    binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    binding.handleAppLifecycleStateChanged(AppLifecycleState.hidden);
    binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    final before = pose(tester);
    await tester.pump(const Duration(seconds: 1));
    expect(pose(tester), before);

    binding.handleAppLifecycleStateChanged(AppLifecycleState.hidden);
    binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    expect(await framesInASecond(tester), greaterThan(4));
  });

  testWidgets('every mood has its own face', (tester) async {
    final faces = <CompanionPose>{};
    for (final mood in CompanionMood.values) {
      await pumpView(tester, mood, still: true);
      faces.add(pose(tester));
    }
    expect(faces.length, CompanionMood.values.length);
  });

  test('the head stays below the text and above the panel on any phone', () {
    for (final (size, clearTop) in const [
      (Size(393, 650), 183.0),
      (Size(375, 487), 144.0),
      (Size(375, 355), 144.0), // iPhone SE、出發前的選項
      (Size(440, 760), 190.0),
    ]) {
      for (final onLeft in [false, true]) {
        final layout = CompanionLayout.fit(
          size,
          clearTop: clearTop,
          onLeft: onLeft,
        );
        final head = layout.head;
        expect(head.top, greaterThanOrEqualTo(clearTop - 0.01));
        expect(head.bottom, lessThan(size.height), reason: '$size');
        expect(head.left, greaterThan(0), reason: '$size');
        expect(head.right, lessThan(size.width), reason: '$size');
        expect(head.center.dx < size.width / 2, !onLeft);
      }
    }
  });

  test(
    'a voice without a character, or an unknown one, still shows a person',
    () {
      expect(CompanionCharacter.named('curls'), CompanionCharacter.curls);
      expect(CompanionCharacter.named('chic'), CompanionCharacter.chic);
      expect(CompanionCharacter.named('sweet'), CompanionCharacter.sweet);
      for (final name in [null, '', 'someone-new']) {
        expect(CompanionCharacter.named(name), CompanionCharacter.shades);
      }
    },
  );
}
