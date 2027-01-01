import 'dart:typed_data';

/// 把兩段 wav 接成一段，中間停 [gap]；`lead` 是第二段從哪裡開始。
///
/// 接成一段再播，暫停、被問題打斷、耳機鍵與鎖定畫面都和平常一樣。格式不同、或哪一段不是完整的
/// wav 時回傳 null。
({Uint8List bytes, Duration lead})? joinWav(
  Uint8List first,
  Uint8List second, {
  required Duration gap,
}) {
  final a = _Wav.parse(first);
  final b = _Wav.parse(second);
  if (a == null || b == null || !a.sameFormat(b)) return null;
  final pause = gap.inMicroseconds * a.rate ~/ Duration.microsecondsPerSecond;
  final lead = a.data.length + pause * a.frameBytes;
  final length = lead + b.data.length;
  final bytes = Uint8List(_headerBytes + length)
    ..setAll(0, 'RIFF'.codeUnits)
    ..setAll(8, 'WAVEfmt '.codeUnits)
    ..setAll(20, a.format)
    ..setAll(36, 'data'.codeUnits)
    ..setAll(_headerBytes, a.data)
    ..setAll(_headerBytes + lead, b.data);
  ByteData.sublistView(bytes)
    ..setUint32(4, bytes.length - 8, Endian.little)
    ..setUint32(16, _formatBytes, Endian.little)
    ..setUint32(40, length, Endian.little);
  return (
    bytes: bytes,
    lead: Duration(
      microseconds:
          lead ~/ a.frameBytes * Duration.microsecondsPerSecond ~/ a.rate,
    ),
  );
}

const _headerBytes = 44;
const _formatBytes = 16;

class _Wav {
  const _Wav(this.format, this.data);

  /// `fmt ` 區塊的前 16 個位元組：編碼、聲道數、取樣率、每秒位元組、每格位元組、位元數。
  final Uint8List format;
  final Uint8List data;

  int get rate => ByteData.sublistView(format).getUint32(4, Endian.little);
  int get frameBytes =>
      ByteData.sublistView(format).getUint16(12, Endian.little);

  bool sameFormat(_Wav other) {
    for (var i = 0; i < _formatBytes; i++) {
      if (format[i] != other.format[i]) return false;
    }
    return true;
  }

  static _Wav? parse(Uint8List bytes) {
    String tag(int at) => String.fromCharCodes(bytes, at, at + 4);
    if (bytes.length < _headerBytes || tag(0) != 'RIFF' || tag(8) != 'WAVE') {
      return null;
    }
    final view = ByteData.sublistView(bytes);
    Uint8List? format;
    for (var at = 12; at + 8 <= bytes.length;) {
      final size = view.getUint32(at + 4, Endian.little);
      final start = at + 8;
      if (start + size > bytes.length) return null;
      final chunk = Uint8List.sublistView(bytes, start, start + size);
      switch (tag(at)) {
        case 'fmt ' when size >= _formatBytes:
          format = Uint8List.sublistView(chunk, 0, _formatBytes);
        case 'data':
          if (format == null || size == 0) return null;
          final wav = _Wav(format, chunk);
          return wav.rate > 0 && wav.frameBytes > 0 ? wav : null;
      }
      at = start + size + size % 2; // 奇數長度的區塊後面補一個位元組
    }
    return null;
  }
}
