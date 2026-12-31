import 'dart:async';

// ignore: deprecated_member_use, 之後改用 material_ui（#72）
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../qa/qa_controller.dart';
import '../stories/stories_controller.dart';
import '../stories/story_api.dart';
import '../tour/tour_controller.dart';
import 'panel_colors.dart';

/// 路上準備好、沒來得及講的介紹：點了就播。離開這頁照樣繼續播。
class StoriesScreen extends ConsumerStatefulWidget {
  const StoriesScreen({super.key});

  /// 例如「12/30 下午準備，1 分 20 秒」。
  static String describe(Story story) {
    final at = story.readyAt;
    final part = switch (at.hour) {
      < 5 => '凌晨',
      < 11 => '早上',
      < 13 => '中午',
      < 18 => '下午',
      _ => '晚上',
    };
    final seconds = story.audioSeconds.round();
    final length = seconds < 60
        ? '$seconds 秒'
        : '${seconds ~/ 60} 分 ${seconds % 60} 秒';
    return '${at.month}/${at.day} $part準備，$length';
  }

  @override
  ConsumerState<StoriesScreen> createState() => _StoriesScreenState();
}

class _StoriesScreenState extends ConsumerState<StoriesScreen> {
  @override
  void initState() {
    super.initState();
    // build 期間不能改 provider：等這一輪建完再讀清單
    Future.microtask(ref.read(storiesProvider.notifier).refresh);
  }

  void _skip(Story story) {
    final controller = ref.read(storiesProvider.notifier)..skip(story);
    final messenger = ScaffoldMessenger.of(context)..clearSnackBars();
    final bar = messenger.showSnackBar(
      SnackBar(
        content: Text('不聽「${story.name}」了'),
        persist: false,
        action: SnackBarAction(
          label: '復原',
          onPressed: () => controller.undoSkip(story),
        ),
      ),
    );
    // 復原過的不會送出去
    unawaited(bar.closed.then((_) => controller.confirmSkip(story)));
  }

  @override
  Widget build(BuildContext context) {
    final state = ref.watch(storiesProvider);
    final controller = ref.read(storiesProvider.notifier);
    final touring = ref.watch(tourProvider.select((tour) => tour.active));
    ref.watch(tourProvider.select((tour) => tour.nowPlaying)); // 換一段講就重算
    final telling = ref.read(tourProvider.notifier).tellingPlace;
    final asking =
        ref.watch(qaProvider.select((qa) => qa.phase)) != QaPhase.idle;
    final current = state.current;
    final stories = [
      // 播到一半清單重讀過：正在播的還是要看得到
      if (current != null && !state.stories.any((s) => s.id == current.id))
        current,
      for (final story in state.stories)
        if (story.place != telling) story,
    ];
    return Scaffold(
      backgroundColor: PanelColors.background,
      appBar: AppBar(
        title: const Text('還沒聽的故事'),
        backgroundColor: PanelColors.background,
        foregroundColor: PanelColors.text,
      ),
      body: SafeArea(
        child: RefreshIndicator(
          onRefresh: controller.refresh,
          child: ListView(
            padding: const EdgeInsets.only(bottom: 24),
            children: [
              if (state.error != null)
                _Note(
                  state.error!,
                  key: const Key('stories-error'),
                  color: PanelColors.warning,
                  onRetry: controller.refresh,
                ),
              if (asking) const _Note('這題答完再聽'),
              if (stories.isNotEmpty)
                _Note(
                  touring
                      ? '路上準備好、沒來得及講的。聽完會接回原本的介紹。'
                      : '路上準備好、沒來得及講的。聽完一段會接著播下一段。',
                )
              else if (state.loading)
                const LinearProgressIndicator()
              else if (state.error == null)
                const _Note(
                  '都聽完了。之後路上沒來得及講的，會留在這裡。',
                  key: Key('stories-empty'),
                ),
              for (final story in stories)
                Dismissible(
                  key: Key('story-${story.id}'),
                  direction: DismissDirection.endToStart,
                  background: Container(
                    color: PanelColors.pill,
                    alignment: Alignment.centerRight,
                    padding: const EdgeInsets.only(right: 20),
                    child: const Text(
                      '不聽了',
                      style: TextStyle(color: PanelColors.text, fontSize: 17),
                    ),
                  ),
                  onDismissed: (_) => _skip(story),
                  child: _StoryTile(
                    story: story,
                    playing: current?.id == story.id,
                    paused: state.paused,
                    fetching: state.fetching == story.id,
                    onTap: asking
                        ? null
                        : () => unawaited(controller.toggle(story)),
                    onStop: () => unawaited(controller.stop()),
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }
}

class _StoryTile extends StatelessWidget {
  const _StoryTile({
    required this.story,
    required this.playing,
    required this.paused,
    required this.fetching,
    required this.onTap,
    required this.onStop,
  });

  final Story story;

  /// 就是現在這一段（可能暫停中）。
  final bool playing;
  final bool paused;
  final bool fetching;
  final VoidCallback? onTap;
  final VoidCallback onStop;

  @override
  Widget build(BuildContext context) {
    final color = playing ? PanelColors.accent : PanelColors.text;
    final sounding = playing && !paused;
    return ListTile(
      minTileHeight: 72,
      enabled: onTap != null,
      onTap: onTap,
      leading: SizedBox.square(
        dimension: 36,
        child: fetching
            ? const Padding(
                padding: EdgeInsets.all(5),
                child: CircularProgressIndicator(
                  strokeWidth: 3,
                  color: PanelColors.accent,
                  semanticsLabel: '下載中',
                ),
              )
            : Icon(
                sounding ? Icons.pause_circle : Icons.play_circle,
                size: 36,
                color: onTap == null ? color.withValues(alpha: 0.4) : color,
                semanticLabel: sounding ? '暫停' : '播放',
              ),
      ),
      title: Text(
        story.name,
        style: TextStyle(
          fontSize: 19,
          fontWeight: FontWeight.w700,
          color: color,
        ),
      ),
      subtitle: Text(
        StoriesScreen.describe(story),
        style: TextStyle(
          fontSize: 15,
          color: PanelColors.text.withValues(alpha: 0.75),
        ),
      ),
      trailing: playing
          ? IconButton(
              key: const Key('story-stop'),
              tooltip: '停止',
              icon: const Icon(Icons.close),
              color: PanelColors.text,
              onPressed: onStop,
            )
          : null,
    );
  }
}

class _Note extends StatelessWidget {
  const _Note(this.text, {super.key, this.color, this.onRetry});

  final String text;
  final Color? color;
  final VoidCallback? onRetry;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.fromLTRB(16, 8, 8, 8),
    child: Row(
      children: [
        Expanded(
          child: Text(
            text,
            style: TextStyle(fontSize: 15, color: color ?? PanelColors.text),
          ),
        ),
        if (onRetry != null)
          TextButton(
            onPressed: onRetry,
            style: TextButton.styleFrom(foregroundColor: PanelColors.accent),
            child: const Text('重試'),
          ),
      ],
    ),
  );
}
