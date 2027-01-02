import 'dart:async';

// ignore: deprecated_member_use, 之後改用 material_ui（#72）
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../diagnostics/log_section.dart';
import '../host/host_client.dart';
import '../host/host_connection.dart';
import '../host/host_settings.dart';
import '../usage/claude_controller.dart';
import '../voice/voice_controller.dart';
import 'claude_section.dart';
import 'panel_colors.dart';
import 'panel_widgets.dart';
import 'voice_section.dart';

/// 主畫面右上角的齒輪打開的設定頁：誰陪你走、Claude 次數、家裡的主機、診斷紀錄。
///
/// 旅程 controller 是全域的，這頁開著時旅程照常進行。
class SettingsScreen extends ConsumerStatefulWidget {
  const SettingsScreen({super.key});

  @override
  ConsumerState<SettingsScreen> createState() => _SettingsScreenState();
}

class _SettingsScreenState extends ConsumerState<SettingsScreen> {
  @override
  void initState() {
    super.initState();
    // build 期間不能改 provider：等這一輪建完再讀
    Future.microtask(ref.read(voiceProvider.notifier).refresh);
    Future.microtask(ref.read(claudeProvider.notifier).opened);
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('設定')),
    body: const SafeArea(
      child: SingleChildScrollView(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            VoiceSection(),
            ClaudeSection(),
            _HostSection(),
            PanelSection(
              title: '資料來源',
              children: [
                PanelNote(
                  '你問附近有什麼好吃的時候，店家資料可能來自 Google Maps；'
                  '查的時候會把你當時的大概位置送到 Google。',
                ),
                PanelNote('附近的地標與地圖資料來自 OpenStreetMap 貢獻者。'),
              ],
            ),
            LogSection(),
          ],
        ),
      ),
    ),
  );
}

/// 家裡的主機：連上了沒有、位址與 token。
class _HostSection extends ConsumerStatefulWidget {
  const _HostSection();

  @override
  ConsumerState<_HostSection> createState() => _HostSectionState();
}

class _HostSectionState extends ConsumerState<_HostSection> {
  late final TextEditingController _url;
  late final TextEditingController _token;

  @override
  void initState() {
    super.initState();
    final current = ref.read(settingsProvider);
    _url = TextEditingController(text: current.url);
    _token = TextEditingController(text: current.token);
  }

  @override
  void dispose() {
    _url.dispose();
    _token.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    FocusScope.of(context).unfocus();
    await ref
        .read(settingsProvider.notifier)
        .save(HostSettings(url: _url.text.trim(), token: _token.text.trim()));
    if (!mounted) return;
    ScaffoldMessenger.of(
      context,
    ).showSnackBar(const SnackBar(content: Text('已儲存')));
    await ref.read(voiceProvider.notifier).refresh(); // 換了主機，聲音也跟著換
  }

  @override
  Widget build(BuildContext context) {
    final status = ref.watch(connectionProvider);
    return PanelSection(
      title: '家裡的主機',
      children: [
        Row(
          spacing: 10,
          children: [
            Icon(
              Icons.circle,
              size: 12,
              color: switch (status) {
                ConnectionStatus.connected => PanelColors.accent,
                ConnectionStatus.checking => PanelColors.textSoft,
                _ => PanelColors.warning,
              },
            ),
            Expanded(
              child: Text(
                status.label,
                key: const Key('host-status'),
                style: const TextStyle(
                  fontSize: 17,
                  fontWeight: FontWeight.w600,
                  color: PanelColors.text,
                ),
              ),
            ),
          ],
        ),
        const SizedBox(height: 14),
        TextField(
          key: const Key('setting-url'),
          controller: _url,
          keyboardType: TextInputType.url,
          autocorrect: false,
          decoration: const InputDecoration(
            labelText: '主機位址',
            hintText: 'http://100.x.y.z:8765',
          ),
        ),
        const SizedBox(height: 10),
        TextField(
          key: const Key('setting-token'),
          controller: _token,
          autocorrect: false,
          obscureText: true,
          decoration: const InputDecoration(labelText: 'Token（可留空）'),
        ),
        const SizedBox(height: 12),
        OutlinedButton(
          key: const Key('setting-save'),
          style: pillStyle(strong: true),
          onPressed: () => unawaited(_save()),
          child: const Text('儲存'),
        ),
      ],
    );
  }
}
