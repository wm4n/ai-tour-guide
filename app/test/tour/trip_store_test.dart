import 'package:buddy_tour/tour/trip_store.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

Future<TripStore> storeWith(Map<String, Object> values) async {
  SharedPreferences.setMockInitialValues(values);
  return TripStore(await SharedPreferences.getInstance());
}

void main() {
  final aliveAt = DateTime(2026, 12, 25, 15);
  final heardAt = DateTime(2026, 12, 25, 14, 30);

  test('gives back what was saved', () async {
    final store = await storeWith({});
    store.save(
      OpenTrip(
        aliveAt: aliveAt,
        paused: true,
        awaitingHeadphones: true,
        speaker: true,
        heard: {'A b': heardAt},
      ),
    );

    final trip = store.load()!;
    expect(trip.aliveAt, aliveAt);
    expect((trip.paused, trip.speaker), (true, true));
    expect(trip.awaitingHeadphones, isTrue);
    expect(trip.heard, {'A b': heardAt});
    store.clear();
    expect(store.load(), isNull);
  });

  test('one damaged value does not take the others with it', () async {
    final store = await storeWith({
      TripStore.aliveAtKey: aliveAt.millisecondsSinceEpoch,
      TripStore.pausedKey: 'yes',
      TripStore.speakerKey: 3,
      TripStore.heardKey: 'A',
      TripStore.endPendingKey: 'soon',
    });

    final trip = store.load()!;
    expect(trip.aliveAt, aliveAt);
    expect((trip.paused, trip.speaker, trip.heard.length), (false, false, 0));
    expect(store.endPendingSince, isNull);
  });

  test(
    'a narration without a time was heard when we were last alive',
    () async {
      final store = await storeWith({
        TripStore.aliveAtKey: aliveAt.millisecondsSinceEpoch,
        TripStore.heardKey: ['wiki:A', '9000000000000000000 wiki:B'],
      });

      expect(store.load()!.heard, {'wiki:A': aliveAt, 'wiki:B': aliveAt});
    },
  );

  test('a time that cannot exist counts as none', () async {
    final store = await storeWith({
      TripStore.aliveAtKey: 9000000000000000000,
      TripStore.endPendingKey: 9000000000000000000,
    });

    expect(store.load(), isNull);
    expect(store.endPendingSince, isNull);
  });
}
