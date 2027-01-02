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
  final pause = a.silence(gap);
  return (
    bytes: a.withSound(a.data.length + pause + b.data.length, [
      (0, a.data),
      (a.data.length + pause, b.data),
    ]),
    lead: a.lasting(a.data.length + pause),
  );
}

/// 後面補一段安靜：說完最後一個字就停，聽起來像斷掉。`end` 是原本的聲音在哪裡結束；
/// 不是完整的 wav 時照原樣，`end` 是 null。
({Uint8List bytes, Duration? end}) withTail(Uint8List bytes, Duration tail) {
  final wav = _Wav.parse(bytes);
  if (wav == null) return (bytes: bytes, end: null);
  final length = wav.data.length;
  return (
    bytes: wav.withSound(length + wav.silence(tail), [(0, wav.data)]),
    end: wav.lasting(length),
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

  /// 這麼久的安靜是幾個位元組。
  int silence(Duration time) =>
      time.inMicroseconds * rate ~/ Duration.microsecondsPerSecond * frameBytes;

  /// [length] 個位元組的聲音有多長。
  Duration lasting(int length) => Duration(
    microseconds: length ~/ frameBytes * Duration.microsecondsPerSecond ~/ rate,
  );

  /// 同一個格式、[length] 個位元組的 wav；[parts] 以外的地方是安靜的。
  Uint8List withSound(int length, List<(int, Uint8List)> parts) {
    final bytes = Uint8List(_headerBytes + length)
      ..setAll(0, 'RIFF'.codeUnits)
      ..setAll(8, 'WAVEfmt '.codeUnits)
      ..setAll(20, format)
      ..setAll(36, 'data'.codeUnits);
    for (final (at, sound) in parts) {
      bytes.setAll(_headerBytes + at, sound);
    }
    ByteData.sublistView(bytes)
      ..setUint32(4, bytes.length - 8, Endian.little)
      ..setUint32(16, _formatBytes, Endian.little)
      ..setUint32(40, length, Endian.little);
    return bytes;
  }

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
