import 'dart:async';

import 'package:buddy_tour/host/host_settings.dart';
import 'package:buddy_tour/usage/claude_api.dart';

/// 假主機：記住收到的調整，並照著改。
class FakeClaudeApi implements ClaudeApi {
  ClaudeLimits limits = const ClaudeLimits(
    perTrip: 40,
    total: 200,
    totalUsed: 100,
  );
  Object? readError;
  Object? changeError;

  /// 調整卡在這裡。
  Completer<void>? changeGate;

  /// 讀取卡在這裡；回應的是送出當下的數字。
  Completer<void>? readGate;
  var reads = 0;
  final changes = <(int? perTrip, int? total)>[];

  @override
  Future<ClaudeLimits> read(HostSettings settings) async {
    reads++;
    final answer = limits;
    await readGate?.future;
    if (readError != null) throw readError!;
    return answer;
  }

  @override
  Future<ClaudeLimits> change(
    HostSettings settings, {
    int? perTrip,
    int? total,
  }) async {
    changes.add((perTrip, total));
    await changeGate?.future;
    if (changeError != null) throw changeError!;
    return limits = limits.copyWith(perTrip: perTrip, total: total);
  }
}
