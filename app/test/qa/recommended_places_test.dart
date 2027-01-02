import 'package:buddy_tour/host/host_connection.dart';
import 'package:buddy_tour/qa/qa_api.dart';
import 'package:buddy_tour/qa/recommended_places.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'fakes.dart';

AnswerPlace eatery(String name, {bool told = true}) =>
    AnswerPlace(name: name, url: 'https://x/$name', minutes: 5, told: told);

AnswerPoll recommends(String text, List<AnswerPlace> places) =>
    poll(text: text, places: places, invitesReply: true);

void main() {
  late SharedPreferences prefs;

  ProviderContainer openApp() {
    final container = ProviderContainer(
      overrides: [sharedPreferencesProvider.overrideWithValue(prefs)],
    );
    addTearDown(container.dispose);
    return container;
  }

  Future<void> phone([Map<String, Object> stored = const {}]) async {
    SharedPreferences.setMockInitialValues(stored);
    prefs = await SharedPreferences.getInstance();
  }

  test('is still there after the app was closed, until dismissed', () async {
    await phone();
    openApp()
        .read(recommendedPlacesProvider.notifier)
        .note(
          recommends('吃甲', [eatery('甲'), eatery('乙', told: false)]),
          driving: true,
        );

    final again = openApp();
    final kept = again.read(recommendedPlacesProvider)!;
    expect(kept.texts, ['吃甲']);
    expect(
      [for (final p in kept.places) (p.name, p.minutes, p.told)],
      [('甲', 5, true), ('乙', 5, false)],
    );
    expect(kept.driving, isTrue);

    again.read(recommendedPlacesProvider.notifier).dismiss();
    expect(openApp().read(recommendedPlacesProvider), isNull);
  });

  test('asking on about the same ones adds to it', () async {
    await phone();
    final container = openApp();
    final controller = container.read(recommendedPlacesProvider.notifier);
    controller.note(
      recommends('吃甲', [eatery('甲'), eatery('乙', told: false)]),
      driving: false,
    );
    for (var i = 1; i <= 6; i++) {
      controller.note(
        poll(text: '乙$i', places: [eatery('甲', told: false), eatery('乙')]),
        driving: true,
      );
    }

    final kept = container.read(recommendedPlacesProvider)!;
    expect(kept.texts, ['吃甲', '乙3', '乙4', '乙5', '乙6']);
    expect([for (final p in kept.places) p.told], [true, true]);
    expect(kept.driving, isFalse); // 分鐘數是當時走路的
  });

  test('a new recommendation takes its place', () async {
    await phone();
    final container = openApp();
    final controller = container.read(recommendedPlacesProvider.notifier);
    controller.note(recommends('吃甲', [eatery('甲')]), driving: false);
    controller.note(recommends('再說一次甲', [eatery('甲')]), driving: false);

    expect(container.read(recommendedPlacesProvider)!.texts, ['再說一次甲']);
  });

  test('something unreadable on the phone is ignored', () async {
    for (final broken in ['{', '{"texts": 1}', '[]']) {
      await phone({RecommendedPlacesController.key: broken});
      expect(openApp().read(recommendedPlacesProvider), isNull);
    }
  });
}
