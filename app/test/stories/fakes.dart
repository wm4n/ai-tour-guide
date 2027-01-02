import 'dart:async';
import 'dart:typed_data';

import 'package:buddy_tour/stories/story_api.dart';

Story story(
  String place, {
  DateTime? readyAt,
  double audioSeconds = 80,
  List<double> unitStarts = const [0.0, 1.5, 3.5],
}) => Story(
  id: '$place-1',
  place: place,
  name: '景點$place',
  audioSeconds: audioSeconds,
  readyAt: readyAt ?? DateTime(2026, 10, 19, 15, 30),
  unitStarts: unitStarts,
);

class FakeStoryApi implements StoryApi {
  var stories = <Story>[];
  Object? listError;
  Object? downloadError;
  Object? skipError;
  var lists = 0;

  /// 第一次讀清單卡在這裡，回來的是當時的內容。
  Completer<void>? listGate;
  final downloads = <String>[];
  final skipped = <String>[];

  /// 這幾段給指定的錄音；沒列的給 id 的字。
  final audio = <String, Uint8List>{};

  /// 這些 id 的下載卡在這裡。
  final gates = <String, Completer<void>>{};

  @override
  Future<List<Story>> list(s) async {
    lists++;
    if (listError != null) throw listError!;
    final now = [...stories];
    final gate = listGate;
    if (gate != null && !gate.isCompleted) await gate.future;
    return now;
  }

  @override
  Future<Uint8List> download(s, String id) async {
    downloads.add(id);
    await gates[id]?.future;
    if (downloadError != null) throw downloadError!;
    if (audio[id] case final bytes?) return bytes;
    return Uint8List.fromList(id.codeUnits);
  }

  @override
  Future<void> skip(s, String id) async {
    if (skipError != null) throw skipError!;
    skipped.add(id);
  }
}
