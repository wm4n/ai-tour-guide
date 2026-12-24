import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../tour/traveler_state.dart' show isoWithOffset;

/// 診斷紀錄：回家後查得出這一趟為什麼安靜。內容有走過的位置，只存在手機上，由使用者自己分享。
///
/// 記錄永遠不丟例外、也不用等：旅程不能因為紀錄寫不進去而受影響。
abstract class AppLog {
  void add(String event, [Map<String, Object?> data = const {}]);

  /// 目前的紀錄檔，舊的在前；還沒有任何紀錄時是空的。
  Future<List<File>> files();

  Future<void> clear();
}

/// 在 main() 以 [FileAppLog] 覆寫；沒有覆寫（測試、手機上開不了紀錄檔）就什麼都不記。
final appLogProvider = Provider<AppLog>((ref) => const NoAppLog());

class NoAppLog implements AppLog {
  const NoAppLog();

  @override
  void add(String event, [Map<String, Object?> data = const {}]) {}

  @override
  Future<List<File>> files() async => const [];

  @override
  Future<void> clear() async {}
}

/// 寫成 JSONL。一個檔滿 [maxBytes] 就換一個，只留前一個，所以最多占兩倍的 [maxBytes]。
class FileAppLog implements AppLog {
  FileAppLog(
    this.directory, {
    this.maxBytes = 2 * 1024 * 1024,
    List<String> Function()? secrets,
    DateTime Function()? clock,
  }) : _secrets = secrets ?? (() => const []),
       _clock = clock ?? DateTime.now;

  final Directory directory;
  final int maxBytes;

  /// 不可以出現在紀錄裡的字串（token、主機位址）；每筆寫入時才問，使用者可能剛改過設定。
  final List<String> Function() _secrets;
  final DateTime Function() _clock;
  Future<void> _tail = Future.value(); // 照順序一筆一筆寫

  File get _current => File('${directory.path}/buddy-log.jsonl');
  File get _previous => File('${directory.path}/buddy-log.1.jsonl');

  @override
  void add(String event, [Map<String, Object?> data = const {}]) {
    final String line;
    try {
      final secrets = _secrets().where((s) => s.isNotEmpty).toList();
      line = jsonEncode({
        'time': isoWithOffset(_clock()),
        'event': event,
        for (final MapEntry(:key, :value) in data.entries)
          key: _clean(value, secrets),
      });
    } catch (_) {
      return; // 這裡也不能 debugPrint：它本身會寫進紀錄
    }
    _run(() => _append(utf8.encode('$line\n')));
  }

  Future<void> _append(List<int> bytes) async {
    await directory.create(recursive: true);
    final file = _current;
    if (await file.exists() && await file.length() + bytes.length > maxBytes) {
      await file.rename(_previous.path); // 蓋掉更早的那一份
    }
    await file.writeAsBytes(bytes, mode: FileMode.append);
  }

  @override
  Future<List<File>> files() async {
    final found = <File>[];
    await _run(() async {
      for (final file in [_previous, _current]) {
        if (await file.exists()) found.add(file);
      }
    });
    return found;
  }

  @override
  Future<void> clear() => _run(() async {
    for (final file in [_previous, _current]) {
      if (await file.exists()) await file.delete();
    }
  });

  Future<void> _run(Future<void> Function() task) =>
      _tail = _tail.then((_) => task()).catchError((Object _) {});

  static Object? _clean(Object? value, List<String> secrets) => switch (value) {
    String() => redact(value, secrets),
    Map() => {
      for (final entry in value.entries)
        '${entry.key}': _clean(entry.value, secrets),
    },
    Iterable() => [for (final item in value) _clean(item, secrets)],
    _ => value,
  };
}

final _addresses = [
  // 網址的主機與埠：留下後面的路徑，看得出是哪個請求
  RegExp(r'''(?<=://)[^/\s,'")]+'''),
  RegExp(r"(?<=host lookup: ')[^']+"),
  RegExp(r'(?<=address = )[^,\s)]+'),
  RegExp(r'(?<=\bhost: )[^,\s)]+'),
  RegExp(r'\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b'),
  // 左邊界不能省：少了它，一長串 a.a.a. 會從每個字重新比對一次，卡住畫面
  RegExp(r'(?<![\w.-])[\w.-]+\.ts\.net\b', caseSensitive: false),
];

/// 拿掉 [secrets] 與任何看起來像主機位址的東西；例外訊息常帶著整個網址。
String redact(String text, List<String> secrets) {
  // 長的先換：主機名稱是整個網址的一部分
  final ordered = [...secrets]..sort((a, b) => b.length - a.length);
  for (final secret in ordered) {
    if (secret.isNotEmpty) text = text.replaceAll(secret, '<host>');
  }
  for (final pattern in _addresses) {
    text = text.replaceAll(pattern, '<host>');
  }
  return text;
}

/// 目前的連線設定裡不能進紀錄的字串。
List<String> hostSecrets({required String url, required String token}) {
  final trimmed = url.trim();
  final uri = Uri.tryParse(
    trimmed.contains('://') ? trimmed : 'http://$trimmed',
  );
  return [token.trim(), trimmed, uri?.host ?? ''];
}

/// 沒有人接住的錯誤與所有 [debugPrint] 都進紀錄；主控台的輸出照舊。
void captureErrors(AppLog log) {
  final present = FlutterError.onError;
  FlutterError.onError = (details) {
    log.add('flutter_error', {
      'error': details.exceptionAsString(),
      'stack': '${details.stack}',
    });
    present?.call(details);
  };
  PlatformDispatcher.instance.onError = (error, stack) {
    log.add('uncaught_error', {'error': '$error', 'stack': '$stack'});
    return false; // 照原本的方式印出來
  };
  final print = debugPrint;
  debugPrint = (message, {wrapWidth}) {
    if (message != null) log.add('debug', {'message': message});
    print(message, wrapWidth: wrapWidth);
  };
}
