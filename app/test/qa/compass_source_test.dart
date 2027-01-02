import 'package:buddy_tour/qa/compass_source.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('held in front of him, the phone tells which way he faces', () {
    expect(facingFrom(top: 350, camera: 20, accuracy: 10), 350);
  });

  test('flat, upright or hanging down it does not', () {
    expect(facingFrom(top: 90, camera: 270, accuracy: 10), isNull);
    expect(facingFrom(top: 90, camera: null, accuracy: 10), isNull);
  });

  test('an unreliable or missing reading is not used', () {
    expect(facingFrom(top: 90, camera: 90, accuracy: 60), isNull);
    expect(facingFrom(top: 90, camera: 90), isNull);
    expect(facingFrom(top: -1, camera: 0, accuracy: 10), isNull);
  });
}
