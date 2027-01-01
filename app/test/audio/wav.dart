import 'dart:typed_data';

/// 測試用的 wav：單聲道、16 位元，預設每秒 4 個取樣。
Uint8List wav(List<int> samples, {int rate = 4, bool extraChunk = false}) {
  final builder = BytesBuilder();
  void text(String value) => builder.add(value.codeUnits);
  void int32(int value) => builder.add(
    Uint8List(4)..buffer.asByteData().setUint32(0, value, Endian.little),
  );
  void int16(int value) => builder.add(
    Uint8List(2)..buffer.asByteData().setInt16(0, value, Endian.little),
  );
  text('RIFF');
  int32(36 + samples.length * 2 + (extraChunk ? 12 : 0));
  text('WAVE');
  text('fmt ');
  int32(16);
  int16(1);
  int16(1);
  int32(rate);
  int32(rate * 2);
  int16(2);
  int16(16);
  if (extraChunk) {
    text('LIST');
    int32(3); // 奇數長度：後面補一個位元組
    builder.add([9, 9, 9, 0]);
  }
  text('data');
  int32(samples.length * 2);
  samples.forEach(int16);
  return builder.toBytes();
}

List<int> samples(Uint8List bytes) {
  final data = ByteData.sublistView(bytes, 44);
  return [
    for (var i = 0; i < data.lengthInBytes; i += 2)
      data.getInt16(i, Endian.little),
  ];
}
