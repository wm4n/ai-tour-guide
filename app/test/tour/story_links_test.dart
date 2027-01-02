import 'dart:async';

import 'package:buddy_tour/tour/playback_policy.dart';
import 'package:buddy_tour/tour/tour_api.dart';
import 'package:flutter_test/flutter_test.dart';

import '../audio/wav.dart';
import 'fakes.dart';
import 'tour_controller_test.dart' show Harness, makeHarness, relaunch;

/// B 的銜接句接在 A 之後；每秒 4 個取樣，銜接句 1 秒、停頓 0.75 秒。
const _lead = Duration(milliseconds: 1750);

NarrationInfo info(
  String id, {
  int seq = 1,
  List<String> after = const [],
  List<double> unitStarts = const [],
  double north = 0,
  String? voice,
  String? version = 'v1',
}) => NarrationInfo(
  seq: seq,
  id: id,
  name: '景點$id',
  lat: placeLat + north / 111195,
  lon: placeLon,
  audioSeconds: 1,
  unitStarts: unitStarts,
  voice: voice,
  scriptVersion: version,
  links: [
    for (final id in after)
      NarrationLink(after: id, version: 'v1', audioSeconds: 1),
  ],
);

void main() {
  Future<Harness> atThePlace({Duration? linkWait}) async {
    final h = await makeHarness(linkWait: linkWait);
    h.location.first = nearFix();
    h.api.audio.addAll({
      'A': wav([1, 1]),
      'B': wav([2, 2, 2, 2]),
      'B<A': wav([5, 5, 5, 5]),
      'B<C': wav([6, 6, 6, 6]),
      'C': wav([3]),
    });
    await h.tour.start();
    return h;
  }

  Future<void> hear(
    Harness h,
    String id, {
    int seq = 1,
    String? version = 'v1',
  }) async {
    h.api.queue([info(id, seq: seq, version: version)]);
    await h.tick();
    h.player.finish();
    await h.settle();
  }

  /// 最後播的那一份，不含尾端的安靜（1.2 秒，4 個取樣）。
  List<int> lastPlayed(Harness h) {
    final all = samples(h.player.bytes.last);
    expect(all.sublist(all.length - 4), [0, 0, 0, 0]);
    return all.sublist(0, all.length - 4);
  }

  const withLink = [5, 5, 5, 5, 0, 0, 0, 2, 2, 2, 2];
  const story = [2, 2, 2, 2];

  test('right after the story it follows, the link is said first', () async {
    final h = await atThePlace();
    await hear(h, 'A');

    h.api.queue([
      info('B', seq: 2, after: ['A']),
    ]);
    await h.tick();
    await h.tick(after: const Duration(minutes: 4));

    expect(h.player.played, hasLength(2));
    expect(lastPlayed(h), withLink);
    expect(h.log.of('play_start').last['after'], 'A');
  });

  test('without having heard that story, there is no link', () async {
    final h = await atThePlace();
    h.api.queue([
      info('B', after: ['A']),
    ]);
    await h.tick();

    expect(lastPlayed(h), story);
    expect(h.log.of('play_start').last.containsKey('after'), isFalse);
  });

  for (final version in ['v2', null]) {
    test('a story told from another angle ($version) is not what the link is '
        'about', () async {
      final h = await atThePlace(linkWait: const Duration(hours: 1));
      h.api.linkGate = Completer<void>(); // 用不到，也就不必等它
      await hear(h, 'A', version: version);
      await h.tick(after: const Duration(minutes: 4));
      h.api.queue([
        info('B', seq: 2, after: ['A']),
      ]);
      await h.tick();

      expect(lastPlayed(h), story);
    });
  }

  test('a story dropped halfway for a new voice was not heard', () async {
    final h = await atThePlace();
    h.api.queue([info('A', voice: 'old')], voice: 'old');
    await h.tick();
    h.tour.beginQuestion();
    await h.settle();
    h.tour.useVoice('new', reported: const []);
    h.tour.endQuestion();
    await h.settle();
    expect(h.api.played, ['A']); // 主機當它講過了，不再重講

    h.api.queue([
      info('B', seq: 2, after: ['A'], voice: 'new'),
    ], voice: 'new');
    await h.tick();
    await h.tick(after: const Duration(minutes: 4));

    expect(lastPlayed(h), story);
  });

  test('a story that was cut off was not heard', () async {
    final h = await atThePlace();
    h.api.queue([info('A')]);
    await h.tick();
    h.player.abandon();
    await h.settle();

    h.api.queue([
      info('B', seq: 2, after: ['A']),
    ]);
    await h.tick();
    await h.tick(after: const Duration(minutes: 4));

    expect(lastPlayed(h), story);
  });

  for (final (minutes, expected) in [(29, withLink), (31, story)]) {
    test('$minutes minutes later', () async {
      final h = await atThePlace();
      await hear(h, 'A');
      await h.tick(after: Duration(minutes: minutes));
      h.api.queue([
        info('B', seq: 2, after: ['A']),
      ]);
      await h.tick();

      expect(lastPlayed(h), expected);
    });
  }

  test('of several, the one heard last is followed', () async {
    final h = await atThePlace();
    await hear(h, 'C');
    await h.tick(after: const Duration(minutes: 4));
    await hear(h, 'A', seq: 2);

    h.api.queue([
      info('B', seq: 3, after: ['C', 'A']),
    ]);
    await h.tick();
    await h.tick(after: const Duration(minutes: 4));

    expect(lastPlayed(h), withLink);
  });

  test('a new trip starts without anything heard', () async {
    final h = await atThePlace();
    await hear(h, 'A');
    await h.tour.end();
    await h.tour.start();
    h.api.queue([
      info('B', after: ['A']),
    ]);
    await h.tick();

    expect(lastPlayed(h), story);
  });

  test('a link that cannot be fetched does not hold up the story', () async {
    final h = await atThePlace();
    h.api.linkError = TourApiException('gone', statusCode: 404);
    await hear(h, 'A');
    h.api.queue([
      info('B', seq: 2, after: ['A']),
    ]);
    await h.tick();
    await h.tick(after: const Duration(minutes: 4));

    expect(lastPlayed(h), story);
  });

  test('a link that is slow is not waited for any longer', () async {
    final h = await atThePlace(linkWait: const Duration(milliseconds: 1));
    h.api.linkGate = Completer<void>();
    await hear(h, 'A');
    await h.tick(after: const Duration(minutes: 4));
    h.api.queue([
      info('B', seq: 2, after: ['A']),
    ]);
    await h.tick();
    await Future<void>.delayed(const Duration(milliseconds: 20));

    expect(lastPlayed(h), story); // 人已經在旁邊了：先講故事
  });

  test('a story whose predecessor was not heard does not wait', () async {
    final h = await atThePlace(linkWait: const Duration(hours: 1));
    h.api.linkGate = Completer<void>();
    h.api.queue([
      info('B', after: ['A']),
    ]);
    await h.tick();

    expect(lastPlayed(h), story);
  });

  test('a link that is not a proper wav is left out', () async {
    final h = await atThePlace();
    h.api.audio['B<A'] = wav([5], rate: 8);
    await hear(h, 'A');
    h.api.queue([
      info('B', seq: 2, after: ['A']),
    ]);
    await h.tick();
    await h.tick(after: const Duration(minutes: 4));

    expect(lastPlayed(h), story);
  });

  test(
    'the story republished with the same link is not fetched again',
    () async {
      final h = await atThePlace();
      await hear(h, 'A');
      h.api.queue([
        info('B', seq: 2, after: ['A']),
      ]);
      await h.tick();
      h.api.queue([
        info('B', seq: 3, after: ['A']),
      ]);
      await h.tick();
      expect(h.api.downloads, ['A', 'B', 'B<A']);

      h.api.queue([info('B', seq: 4)]); // 重寫過，沒有銜接句了
      await h.tick();
      await h.tick(after: const Duration(minutes: 4));
      expect(h.api.downloads, ['A', 'B', 'B<A', 'B']);
      expect(lastPlayed(h), story);
    },
  );

  group('a question after the last word', () {
    Future<Harness> heardAll(Duration position) async {
      final h = await atThePlace();
      h.api.queue([
        info('B', unitStarts: [0.0, 0.5]),
      ]); // 1 秒，之後是安靜
      await h.tick();
      h.player.positionNow = position;
      h.tour.beginQuestion();
      await h.settle();
      return h;
    }

    test('counts as having heard the story, and nothing is repeated', () async {
      final h = await heardAll(const Duration(milliseconds: 1300));

      expect(h.api.played, ['B']);
      expect(h.tour.interruptedNarration, isNull);
      expect(h.player.events, contains('stop(keep focus)')); // 答案還要播
      h.tour.endQuestion();
      await h.settle();
      expect(h.player.played, hasLength(1));
      expect(h.state.nowPlaying, isNull);
    });

    test('just before it, the sentence is said again', () async {
      final h = await heardAll(const Duration(milliseconds: 900));

      expect(h.api.played, isEmpty);
      h.tour.endQuestion();
      await h.settle();
      expect(h.player.starts.last, const Duration(milliseconds: 500));
    });
  });

  group('a question', () {
    Future<Harness> askedAt(Duration position) async {
      final h = await atThePlace();
      await hear(h, 'A');
      h.api.queue([
        info('B', seq: 2, after: ['A'], unitStarts: [0.0, 0.5]),
      ]);
      await h.tick();
      await h.tick(after: const Duration(minutes: 4));
      h.player.positionNow = position;
      h.tour.beginQuestion();
      await h.settle();
      return h;
    }

    test('during the story goes back to the sentence, and the host hears '
        'where that is in the story itself', () async {
      final h = await askedAt(_lead + const Duration(milliseconds: 800));

      expect(h.tour.interruptedNarration, (
        id: 'B',
        at: const Duration(milliseconds: 500),
        after: 'A',
      ));
      h.tour.endQuestion();
      await h.settle();
      expect(h.player.starts.last, _lead + const Duration(milliseconds: 500));
      expect(lastPlayed(h), withLink);
      expect(h.player.unitStartsGiven.last, [0.0, 1.75, 2.25, 2.75]);
    });

    test('during the link starts over with the link', () async {
      final h = await askedAt(const Duration(milliseconds: 600));

      expect(h.tour.interruptedNarration, (
        id: 'B',
        at: Duration.zero,
        after: 'A',
      ));
      h.tour.endQuestion();
      await h.settle();
      expect(h.player.starts.last, Duration.zero);
    });
  });

  group('openings', () {
    const near = NarrationLink.near, far = NarrationLink.far;
    const gap = [0, 0, 0];

    Future<Harness> ready() async {
      final h = await atThePlace();
      h.api.audio.addAll({
        'B<$near': wav([7]),
        'B<$far': wav([8]),
        'D': wav([4]),
        'D<$near': wav([9]),
        'D<$far': wav([10]),
      });
      return h;
    }

    Future<void> play(Harness h, NarrationInfo info) async {
      h.api.queue([info]);
      await h.tick();
      await h.tick(after: const Duration(minutes: 4));
    }

    test('the first story of the trip says where this is, the next one '
        'only that it is nearby', () async {
      final h = await ready();
      await play(h, info('B', after: [near, far]));
      expect(lastPlayed(h), [8, ...gap, ...story]);
      expect(h.log.of('play_start').last['after'], far);
      h.player.finish();
      await h.settle();

      await play(h, info('D', seq: 2, after: [near, far]));
      expect(lastPlayed(h), [9, ...gap, 4]);
    });

    test(
      'far from where it last said so, it says where this is again',
      () async {
        final h = await ready();
        await play(h, info('B', after: [near, far]));
        h.player.finish();
        await h.settle();

        h.location.controller.add(farFix(-6000));
        await h.settle();
        await play(h, info('D', seq: 2, after: [near, far], north: 6000));
        expect(lastPlayed(h), [10, ...gap, 4]);
      },
    );

    test('a link to what he just heard goes first', () async {
      final h = await ready();
      await hear(h, 'A');
      await play(h, info('B', seq: 2, after: [near, far, 'A']));

      expect(lastPlayed(h), withLink);
    });

    test('the one that is there is used when the other is missing', () async {
      final h = await ready();
      await play(h, info('B', after: [near]));

      expect(lastPlayed(h), [7, ...gap, ...story]);
    });

    test(
      'the one it needs now is fetched first and not waited for too long',
      () async {
        final h = await atThePlace(linkWait: const Duration(milliseconds: 1));
        h.api.linkGate = Completer<void>();
        h.api.queue([
          info('B', after: [near, far]),
        ]);
        await h.tick();
        await Future<void>.delayed(const Duration(milliseconds: 20));

        expect(h.api.downloads, ['B', 'B<$far']);
        expect(lastPlayed(h), story);
      },
    );

    test('the host hears which opening a question came after', () async {
      final h = await ready();
      await play(h, info('B', after: [near, far]));
      h.player.positionNow = const Duration(milliseconds: 1300);
      h.tour.beginQuestion();
      await h.settle();

      expect(h.tour.interruptedNarration?.after, far);
    });

    test('a new trip says where it is again', () async {
      final h = await ready();
      await play(h, info('B', after: [near, far]));
      h.player.finish();
      await h.settle();
      await h.tour.end();
      await h.tour.start();
      await play(h, info('D', after: [near, far]));

      expect(lastPlayed(h), [10, ...gap, 4]);
    });
  });

  test('after the app was closed the story simply starts', () async {
    final killed = await atThePlace();
    await hear(killed, 'A');
    final h = await relaunch(killed);
    h.location.first = nearFix();
    h.api.audio.addAll(killed.api.audio);
    await h.tour.start();
    h.api.queue([
      info('B', after: ['A']),
    ]);
    await h.tick();
    await h.tick(after: const Duration(minutes: 4));

    expect(lastPlayed(h), story);
  });
}
