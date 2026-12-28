import 'dart:io';

// ignore: deprecated_member_use, 之後改用 material_ui（#72）
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:share_plus/share_plus.dart';

import 'app_log.dart';

/// 打開系統的分享選單。[origin] 是按鈕的位置（iPad 的分享選單從那裡彈出來）。
typedef ShareFiles = Future<void> Function(List<File> files, {Rect? origin});

final shareFilesProvider = Provider<ShareFiles>(
  (ref) => (files, {origin}) async {
    await SharePlus.instance.share(
      ShareParams(
        files: [
          for (final file in files) XFile(file.path, mimeType: 'text/plain'),
        ],
        sharePositionOrigin: origin,
      ),
    );
  },
);

/// 設定頁的診斷紀錄：分享與清除。
class LogSection extends ConsumerWidget {
  const LogSection({super.key});

  Future<void> _share(BuildContext context, WidgetRef ref) async {
    final messenger = ScaffoldMessenger.of(context);
    void say(String text) =>
        messenger.showSnackBar(SnackBar(content: Text(text)));
    final box = context.findRenderObject() as RenderBox?;
    final origin = box == null
        ? null
        : box.localToGlobal(Offset.zero) & box.size;
    final share = ref.read(shareFilesProvider);
    final files = await ref.read(appLogProvider).files();
    if (files.isEmpty) {
      say('還沒有任何紀錄');
      return;
    }
    try {
      await share(files, origin: origin);
    } on Exception catch (error) {
      debugPrint('分享診斷紀錄失敗：$error');
      say('分享失敗，再試一次');
    }
  }

  Future<void> _clear(BuildContext context, WidgetRef ref) async {
    final messenger = ScaffoldMessenger.of(context);
    final log = ref.read(appLogProvider);
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('清除診斷紀錄？'),
        content: const Text('清掉之後就查不到之前幾趟發生了什麼事。'),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(context).pop(false),
            child: const Text('取消'),
          ),
          FilledButton(
            key: const Key('log-clear-confirm'),
            onPressed: () => Navigator.of(context).pop(true),
            child: const Text('清除'),
          ),
        ],
      ),
    );
    if (confirmed != true) return;
    await log.clear();
    messenger.showSnackBar(const SnackBar(content: Text('已清除')));
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) => Padding(
    padding: const EdgeInsets.symmetric(horizontal: 16),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text('診斷紀錄', style: Theme.of(context).textTheme.titleMedium),
        const SizedBox(height: 8),
        const Text('記下連線、定位與播放的經過，用來查為什麼沒開口。內容有你走過的位置，只存在這支手機裡，分享時請留意對象。'),
        const SizedBox(height: 8),
        Row(
          mainAxisAlignment: MainAxisAlignment.end,
          children: [
            TextButton(
              key: const Key('log-clear'),
              onPressed: () => _clear(context, ref),
              child: const Text('清除'),
            ),
            const SizedBox(width: 8),
            OutlinedButton(
              key: const Key('log-share'),
              onPressed: () => _share(context, ref),
              child: const Text('分享'),
            ),
          ],
        ),
      ],
    ),
  );
}
