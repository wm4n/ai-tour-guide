// ignore: deprecated_member_use, 之後改用 material_ui（#72）
import 'package:flutter/material.dart';

import 'panel_colors.dart';

/// 整個 App 的樣子：深色底、黃色主色、圓角的欄位。對話框、提示條與輸入框都跟著這裡。
final ThemeData buddyTheme = () {
  final colors =
      ColorScheme.fromSeed(
        seedColor: PanelColors.accent,
        brightness: Brightness.dark,
      ).copyWith(
        primary: PanelColors.accent,
        onPrimary: PanelColors.onAccent,
        surface: PanelColors.background,
        onSurface: PanelColors.text,
        onSurfaceVariant: PanelColors.textSoft,
        surfaceContainerHigh: PanelColors.pill, // 對話框
        error: PanelColors.warning,
      );
  // 不用 Outline：填色的欄位上，浮起來的標籤會卡在邊上
  UnderlineInputBorder border(BorderSide side) => UnderlineInputBorder(
    borderRadius: BorderRadius.circular(16),
    borderSide: side,
  );
  return ThemeData(
    colorScheme: colors,
    scaffoldBackgroundColor: PanelColors.background,
    appBarTheme: const AppBarTheme(
      backgroundColor: PanelColors.background,
      foregroundColor: PanelColors.text,
      scrolledUnderElevation: 0,
      titleTextStyle: TextStyle(
        fontSize: 20,
        fontWeight: FontWeight.w800,
        color: PanelColors.text,
      ),
    ),
    snackBarTheme: const SnackBarThemeData(
      backgroundColor: PanelColors.text,
      contentTextStyle: TextStyle(color: PanelColors.onAccent, fontSize: 15),
    ),
    inputDecorationTheme: InputDecorationTheme(
      filled: true,
      fillColor: PanelColors.pill,
      border: border(BorderSide.none),
      enabledBorder: border(BorderSide.none),
      focusedBorder: border(
        const BorderSide(color: PanelColors.accent, width: 2),
      ),
    ),
  );
}();
