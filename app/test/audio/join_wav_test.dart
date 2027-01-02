import 'dart:typed_data';

import 'package:buddy_tour/audio/join_wav.dart';
import 'package:flutter_test/flutter_test.dart';

import 'wav.dart';

void main() {
  const gap = Duration(milliseconds: 500);

  test('the second wav follows the first after a pause', () {
    final joined = joinWav(wav([1, 2, 3, 4]), wav([7, 8]), gap: gap)!;

    // 每秒 4 個取樣：0.5 秒是 2 個
    expect(samples(joined.bytes), [1, 2, 3, 4, 0, 0, 7, 8]);
    expect(joined.lead, const Duration(milliseconds: 1500));
  });

  test('the joined header describes the whole sound', () {
    final bytes = joinWav(wav([1, 2]), wav([3]), gap: gap)!.bytes;
    final header = ByteData.sublistView(bytes);

    expect(header.getUint32(4, Endian.little), bytes.length - 8);
    expect(header.getUint32(40, Endian.little), bytes.length - 44);
  });

  test('other chunks in front of the sound are skipped', () {
    final joined = joinWav(
      wav([1], extraChunk: true),
      wav([2], extraChunk: true),
      gap: Duration.zero,
    );

    expect(samples(joined!.bytes), [1, 2]);
  });

  test('sounds that do not fit together are not joined', () {
    expect(joinWav(wav([1]), wav([2], rate: 8), gap: gap), isNull);
  });

  test('what is not a complete wav is not joined', () {
    final good = wav([1, 2, 3]);
    for (final bad in [
      Uint8List(0),
      Uint8List.fromList('RIFF....WAVEdata'.codeUnits),
      Uint8List.sublistView(good, 0, 20),
      Uint8List.sublistView(good, 0, good.length - 3), // 抓到一半
      wav([]),
    ]) {
      expect(joinWav(bad, good, gap: gap), isNull);
      expect(joinWav(good, bad, gap: gap), isNull);
    }
  });

  test('a quiet moment follows the last word', () {
    final (:bytes, :end) = withTail(
      wav([1, 2, 3, 4]),
      const Duration(milliseconds: 1200),
    );

    expect(samples(bytes), [1, 2, 3, 4, 0, 0, 0, 0]);
    expect(end, const Duration(seconds: 1));
    expect(
      ByteData.sublistView(bytes).getUint32(40, Endian.little),
      bytes.length - 44,
    );
  });

  test('what is not a complete wav is played as it is', () {
    final odd = Uint8List.fromList('whatever'.codeUnits);
    final (:bytes, :end) = withTail(odd, const Duration(seconds: 1));

    expect(bytes, same(odd));
    expect(end, isNull);
  });
}
