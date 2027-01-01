// ignore: deprecated_member_use, 之後改用 material_ui（#72）
import 'package:flutter/material.dart';

import 'panel_colors.dart';

/// 膠囊按鈕；[selected] 是選中的選項，[strong] 是這一區最主要的動作。
ButtonStyle pillStyle({
  bool selected = false,
  bool strong = false,
  double padding = 6,
}) => OutlinedButton.styleFrom(
  minimumSize: const Size(0, 52),
  padding: EdgeInsets.symmetric(horizontal: padding),
  side: BorderSide.none,
  shape: const StadiumBorder(),
  backgroundColor: strong
      ? PanelColors.accent
      : selected
      ? PanelColors.text
      : PanelColors.pill,
  foregroundColor: strong
      ? PanelColors.onAccent
      : selected
      ? PanelColors.background
      : PanelColors.text,
  disabledBackgroundColor: PanelColors.pill.withValues(alpha: 0.5),
  disabledForegroundColor: PanelColors.text.withValues(alpha: 0.4),
  textStyle: const TextStyle(fontSize: 17, fontWeight: FontWeight.w600),
);

/// 設定頁的一區：粗標題加內容。
class PanelSection extends StatelessWidget {
  const PanelSection({super.key, required this.title, required this.children});

  final String title;
  final List<Widget> children;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.fromLTRB(20, 8, 20, 32),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Semantics(
          header: true,
          child: Text(
            title,
            style: const TextStyle(
              fontSize: 24,
              fontWeight: FontWeight.w900,
              color: PanelColors.text,
            ),
          ),
        ),
        const SizedBox(height: 14),
        ...children,
      ],
    ),
  );
}

/// 一段說明；[warning] 是需要使用者處理的。
class PanelNote extends StatelessWidget {
  const PanelNote(this.text, {super.key, this.warning = false});

  final String text;
  final bool warning;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(bottom: 12),
    child: Text(
      text,
      style: TextStyle(
        fontSize: 15,
        height: 1.4,
        color: warning ? PanelColors.warning : PanelColors.textSoft,
      ),
    ),
  );
}
