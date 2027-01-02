import 'package:buddy_tour/qa/qa_api.dart';
import 'package:buddy_tour/qa/qa_controller.dart';
import 'package:buddy_tour/qa/recommended_places.dart';
import 'package:buddy_tour/tour/tour_controller.dart';
import 'package:flutter_test/flutter_test.dart';

import '../tour/fakes.dart';
import 'fakes.dart';
import 'qa_controller_test.dart' show QaHarness, makeQaHarness, info;

/// 推薦完店家，問了他對哪一家有興趣。
void main() {
  const wait = Duration(milliseconds: 60);

  Future<QaHarness> recommended({bool finish = true}) async {
    final h = await makeQaHarness(replyWait: wait);
    h.tourApi.queue([info('a')]);
    h.location.controller.add(nearFix());
    await h.settle();
    h.qaApi.answers = [
      poll(
        status: AnswerStatus.done,
        segments: 1,
        text: '先去巷口麵店。你對哪一家有興趣？',
        places: const [AnswerPlace(name: '巷口麵店', url: 'https://x/1')],
        invitesReply: true,
      ),
    ];
    await h.ask();
    if (finish) await h.finishSegment();
    return h;
  }

  Future<void> waited(QaHarness h) async {
    await Future<void>.delayed(wait * 2);
    await h.settle();
  }

  Future<void> tick(QaHarness h) async {
    await h.tour.tick();
    await h.settle();
  }

  test('the card is there while the answer is still being told', () async {
    final h = await recommended(finish: false);

    expect(h.state.phase, QaPhase.answering);
    expect(h.container.read(recommendedPlacesProvider)!.texts, [
      '先去巷口麵店。你對哪一家有興趣？',
    ]);
  });

  test('stories stay quiet for a while and then go on', () async {
    final h = await recommended();
    await tick(h);
    expect(h.state.phase, QaPhase.idle);
    expect(h.state.awaitingReply, isTrue);
    expect(h.narrationPlayer.played, isEmpty);

    await waited(h);
    await tick(h);
    expect(h.state.awaitingReply, isFalse);
    expect(h.narrationPlayer.played, isNotEmpty);
  });

  test('pressing to talk just asks, and nothing plays in between', () async {
    final h = await recommended();
    await h.qa.press();
    await waited(h); // 原本的等待到了時間也不能放開
    await tick(h);

    expect(h.state.phase, QaPhase.listening);
    expect(h.narrationPlayer.played, isEmpty);

    h.qaApi.answers = [poll(status: AnswerStatus.done, segments: 1)];
    await h.qa.release();
    await h.settle();
    await h.finishSegment();
    await tick(h);
    expect(h.state.awaitingReply, isFalse);
    expect(h.narrationPlayer.played, isNotEmpty); // 占用只有一份，問完就放開
  });

  test('ending the tour ends the wait', () async {
    final h = await recommended();
    await h.tour.end();
    await h.settle();

    expect(h.state.awaitingReply, isFalse);
    await h.tour.start();
    h.tourApi.queue([info('b')]);
    h.location.controller.add(nearFix());
    await h.settle();
    await tick(h);
    expect(h.narrationPlayer.played, isNotEmpty);
  });

  test('losing the headphones ends the wait', () async {
    final h = await recommended();
    h.interruptions.loseHeadphones();
    await h.settle();
    expect(h.state.awaitingReply, isFalse);
    expect(h.narrationPlayer.played, isEmpty);

    h.tour.resume();
    await tick(h);
    expect(h.narrationPlayer.played, isNotEmpty);
  });

  test('pressing continue ends the wait', () async {
    final h = await recommended();
    h.tour.pause();
    await h.settle();
    expect(h.state.awaitingReply, isTrue);

    h.tour.resume();
    await tick(h);
    expect(h.state.awaitingReply, isFalse);
    expect(h.narrationPlayer.played, isNotEmpty);
  });

  test('shops found elsewhere do not leave the old card up', () async {
    final h = await recommended();
    h.qaApi.answers = [
      poll(
        status: AnswerStatus.done,
        segments: 1,
        text: '推薦甲店和乙店。你對哪一家有興趣？',
        invitesReply: true,
      ),
    ];
    await h.ask();
    await h.finishSegment();

    expect(h.container.read(recommendedPlacesProvider), isNull);
    expect(h.state.awaitingReply, isTrue);
  });

  test('a phone call ends the wait', () async {
    final h = await recommended();
    h.interruptions.begin();
    await h.settle();
    expect(h.container.read(tourProvider).audioInterrupted, isTrue);
    expect(h.state.awaitingReply, isFalse);
  });

  test('an ordinary answer is not followed by a wait', () async {
    final h = await makeQaHarness(replyWait: wait);
    h.qaApi.answers = [poll(status: AnswerStatus.done, segments: 1)];
    await h.ask();
    await h.finishSegment();

    expect(h.state.phase, QaPhase.idle);
    expect(h.state.awaitingReply, isFalse);
    expect(h.container.read(recommendedPlacesProvider), isNull);
  });
}
