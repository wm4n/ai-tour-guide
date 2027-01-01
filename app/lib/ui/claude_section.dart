// ignore: deprecated_member_use, 之後改用 material_ui（#72）
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../usage/claude_api.dart';
import '../usage/claude_controller.dart';
import 'panel_colors.dart';
import 'panel_widgets.dart';

/// 設定頁的 Claude 次數：還可以用幾次，以及兩個上限。
class ClaudeSection extends ConsumerWidget {
  const ClaudeSection({super.key});

  /// 大字：旅程中說這一趟，總共剩下的比較少時才說總共的。
  static String headline(ClaudeLimits limits) {
    if (limits.left == 0) return '用完了';
    return limits.tripUsed != null && limits.tripLeft <= limits.totalLeft
        ? '這一趟還可以用 ${limits.left} 次'
        : '總共還可以用 ${limits.totalLeft} 次';
  }

  static String? _hint(ClaudeLimits limits) {
    if (limits.left == 0) return '已經準備好的會播完，之後不再準備，也不能問。調高就可以繼續。';
    if (limits.totalLeft < limits.tripLeft) {
      return limits.tripUsed == null
          ? '一趟最多 ${limits.perTrip} 次，可能不夠走完。'
          : '總共剩下的比這一趟的少，可能不夠走完。';
    }
    return null;
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final state = ref.watch(claudeProvider);
    final controller = ref.read(claudeProvider.notifier);
    final limits = state.limits;
    final hint = limits == null ? null : _hint(limits);
    return PanelSection(
      title: 'Claude 次數',
      children: [
        if (limits == null)
          PanelNote(
            state.unavailable ?? '讀取中…',
            key: const Key('claude-unavailable'),
            warning: state.unavailable != null,
          )
        else ...[
          Semantics(
            liveRegion: true,
            child: SizedBox(
              height: 46, // 字放大、變長都不改高度，下面的按鈕才不會跑
              child: FittedBox(
                fit: BoxFit.scaleDown,
                alignment: Alignment.centerLeft,
                child: Text(
                  headline(limits),
                  key: const Key('claude-left'),
                  style: TextStyle(
                    fontSize: 32,
                    fontWeight: FontWeight.w900,
                    color: limits.left == 0
                        ? PanelColors.warning
                        : PanelColors.accent,
                  ),
                ),
              ),
            ),
          ),
          const SizedBox(height: 10),
          ExcludeSemantics(
            child: LinearProgressIndicator(
              value: limits.total == 0
                  ? 1
                  : (limits.totalUsed / limits.total).clamp(0, 1),
              minHeight: 12,
              borderRadius: BorderRadius.circular(6),
              backgroundColor: PanelColors.pill,
              color: limits.totalLeft == 0
                  ? PanelColors.warning
                  : PanelColors.accent,
            ),
          ),
          const SizedBox(height: 14),
          // 會變長變短的說明都放在按鈕下面：連按的時候按鈕不能跑掉
          _Stepper(
            id: 'total',
            label: '總共最多',
            value: limits.total,
            lower: ClaudeController.nextTotal(limits.total, up: false),
            higher: ClaudeController.nextTotal(limits.total, up: true),
            onLower: controller.lowerTotal,
            onRaise: controller.raiseTotal,
          ),
          const SizedBox(height: 10),
          _Stepper(
            id: 'trip',
            label: '每一趟最多',
            value: limits.perTrip,
            lower: ClaudeController.nextPerTrip(limits.perTrip, up: false),
            higher: ClaudeController.nextPerTrip(limits.perTrip, up: true),
            onLower: controller.lowerPerTrip,
            onRaise: controller.raisePerTrip,
          ),
          const SizedBox(height: 12),
          PanelNote(
            [
              '總共用了 ${limits.totalUsed} 次',
              if (limits.tripUsed != null) '這一趟 ${limits.tripUsed} 次',
            ].join('，'),
          ),
          if (hint != null)
            PanelNote(hint, key: const Key('claude-hint'), warning: true),
          if (state.goingOn)
            const PanelNote('調高了，接著準備。第一段要等幾分鐘。', key: Key('claude-going-on')),
          const PanelNote('準備一段介紹或回答一題，大約用 1 次。'),
        ],
        if (state.failure != null)
          PanelNote(
            state.failure!,
            key: const Key('claude-failure'),
            warning: true,
          ),
      ],
    );
  }
}

class _Stepper extends StatelessWidget {
  const _Stepper({
    required this.id,
    required this.label,
    required this.value,
    required this.lower,
    required this.higher,
    required this.onLower,
    required this.onRaise,
  });

  final String id;
  final String label;
  final int value;

  /// 按下去會變成多少；到底了是 null。
  final int? lower;
  final int? higher;
  final VoidCallback onLower;
  final VoidCallback onRaise;

  @override
  Widget build(BuildContext context) {
    Widget button(String way, IconData icon, int? next, VoidCallback onTap) =>
        IconButton(
          key: Key('claude-$id-$way'),
          tooltip: next == null
              ? '$label，不能再${way == 'up' ? '加' : '減'}'
              : '$label，改成 $next 次',
          icon: Icon(icon, size: 26),
          style: IconButton.styleFrom(
            fixedSize: const Size.square(48),
            backgroundColor: PanelColors.accent,
            foregroundColor: PanelColors.onAccent,
            disabledBackgroundColor: PanelColors.background,
            disabledForegroundColor: PanelColors.textSoft,
          ),
          onPressed: next == null ? null : onTap,
        );
    return DecoratedBox(
      decoration: const ShapeDecoration(
        shape: StadiumBorder(),
        color: PanelColors.pill,
      ),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(20, 6, 6, 6),
        child: Row(
          children: [
            Expanded(
              child: FittedBox(
                fit: BoxFit.scaleDown,
                alignment: Alignment.centerLeft,
                child: Text(
                  label,
                  style: const TextStyle(
                    fontSize: 17,
                    fontWeight: FontWeight.w600,
                    color: PanelColors.text,
                  ),
                ),
              ),
            ),
            button('down', Icons.remove, lower, onLower),
            SizedBox(
              width: 72,
              child: FittedBox(
                fit: BoxFit.scaleDown,
                child: Text(
                  '$value',
                  key: Key('claude-$id'),
                  semanticsLabel: '$value 次',
                  style: const TextStyle(
                    fontSize: 24,
                    fontWeight: FontWeight.w800,
                    color: PanelColors.text,
                  ),
                ),
              ),
            ),
            button('up', Icons.add, higher, onRaise),
          ],
        ),
      ),
    );
  }
}
