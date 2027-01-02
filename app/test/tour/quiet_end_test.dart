import 'package:buddy_tour/tour/resume_point.dart';
import 'package:flutter_test/flutter_test.dart';

import '../audio/wav.dart';
import 'fakes.dart';
import 'story_links_test.dart' show info;
import 'tour_controller_test.dart' show Harness, makeHarness;

/// 故事 1 秒，之後是補上的安靜。
Future<Harness> _inTheQuiet() async {
  final h = await makeHarness();
  h.location.first = nearFix();
  h.api.audio.addAll({
    'B': wav([2, 2, 2, 2]),
  });
  await h.tour.start();
  h.api.queue([
    info('B', unitStarts: [0.0, 0.5]),
  ]);
  await h.tick();
  expect(h.player.played, hasLength(1));
  h.player.positionNow = const Duration(milliseconds: 1300);
  return h;
}

void main() {
  test('ending the tour in the quiet after a story: it was heard', () async {
    final h = await _inTheQuiet();

    await h.tour.end();
    await h.settle();

    expect(h.api.played, ['B']);
  });

  test('taking the headphones off then and ending: it was heard', () async {
    final h = await _inTheQuiet();
    h.interruptions.loseHeadphones();
    await h.settle();

    await h.tour.end();
    await h.settle();

    expect(h.api.played, ['B']);
  });

  test('ending in the middle of a story: it was not heard', () async {
    final h = await _inTheQuiet();
    h.player.positionNow = const Duration(milliseconds: 600);

    await h.tour.end();
    await h.settle();

    expect(h.api.played, isEmpty);
  });

  test('a call in the quiet does not repeat the last sentence', () {
    final starts = withEnd([0, 5], const Duration(seconds: 9));

    expect(
      resumePoint(const Duration(milliseconds: 9100), starts),
      const Duration(milliseconds: 9450),
    );
    // 最後一個字講到一半：還是要聽完
    expect(
      resumePoint(const Duration(milliseconds: 8900), starts),
      const Duration(seconds: 5),
    );
    expect(
      resumePoint(const Duration(seconds: 7), starts),
      const Duration(seconds: 5),
    );
    expect(withEnd(const [], const Duration(seconds: 9)), isEmpty);
  });
}
