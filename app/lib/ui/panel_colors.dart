import 'package:flutter/widgets.dart';

/// 主畫面下方深色區的顏色，其他頁面也用同一組；[accent] 也是整個 App 的主色。
abstract final class PanelColors {
  static const background = Color(0xFF15100F);
  static const pill = Color(0xFF3A302E);
  static const text = Color(0xFFFFF8EC);
  static const textSoft = Color(0xBFFFF8EC); // 說明文字
  static const accent = Color(0xFFFFD34E);
  static const onAccent = Color(0xFF17110F);
  static const listening = Color(0xFFF08C6A);
  static const warning = Color(0xFFFFB59E);
}
