import 'dart:async';
import 'dart:math' as math;

// ignore: deprecated_member_use, 之後改用 material_ui（#72）
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../diagnostics/app_log.dart';
import '../host/host_client.dart';
import '../host/host_connection.dart';
import '../qa/qa_controller.dart';
import '../qa/recommended_places.dart';
import '../qa/speech_recognizer.dart';
import '../stories/stories_controller.dart';
import '../tour/geo.dart';
import '../tour/tour_api.dart';
import '../tour/tour_controller.dart';
import '../tour/traveler_state.dart';
import '../usage/claude_controller.dart';
import '../voice/voice_controller.dart';
import 'companion/character.dart';
import 'companion/companion_mood.dart';
import 'companion/companion_view.dart';
import 'companion/scene.dart';
import 'panel_colors.dart';
import 'panel_widgets.dart';
import 'places_card.dart';
import 'settings_screen.dart';
import 'stories_screen.dart';

class HomeScreen extends ConsumerStatefulWidget {
  const HomeScreen({super.key});

  static String stoppedLabel(String reason) => switch (reason) {
    'quota' => 'Claude 額度用完了，先安靜陪你走',
    'llm_budget' => '這一趟的 Claude 次數用完了，先安靜陪你走。到設定調高就接著講',
    'llm_total' => 'Claude 的總次數用完了，先安靜陪你走。到設定調高就接著講',
    'llm_error' => '準備介紹一直失敗，主機會自己再試',
    _ => '主機暫時停止準備介紹（$reason）',
  };

  @override
  ConsumerState<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends ConsumerState<HomeScreen>
    with WidgetsBindingObserver {
  @override
  void initState() {
    super.initState();
    final binding = WidgetsBinding.instance..addObserver(this);
    // 一打開就在前景的話不會再收到 resumed
    if (binding.lifecycleState == AppLifecycleState.resumed) _resumeTrip();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  /// 使用者打開了 App：上一趟是被系統關掉的就接著走。
  void _resumeTrip() => unawaited(ref.read(tourProvider.notifier).resumeTrip());

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    ref.read(appLogProvider).add('lifecycle', {'state': state.name});
    // 使用者可能剛到「設定」把定位改成「永遠」：回到前景時重讀，畫面的提醒才跟得上
    if (state == AppLifecycleState.resumed) {
      _resumeTrip();
      unawaited(ref.read(tourProvider.notifier).refreshLocationAccess());
      unawaited(ref.read(storiesProvider.notifier).refresh());
      unawaited(ref.read(claudeProvider.notifier).refresh());
    } else {
      // 剛調完次數就把手機收起來：背景裡的計時不可靠，馬上送
      unawaited(ref.read(claudeProvider.notifier).flush());
    }
  }

  @override
  Widget build(BuildContext context) {
    // 連上主機（含 App 啟動後第一次）就跟上主機的目前聲音，手機裡沒有它的短句就補下載
    ref.listen(connectionProvider, (previous, next) {
      if (next == ConnectionStatus.connected &&
          previous != ConnectionStatus.connected) {
        unawaited(ref.read(voiceProvider.notifier).refresh());
        unawaited(ref.read(tourProvider.notifier).sendPendingEnd());
        unawaited(ref.read(storiesProvider.notifier).refresh());
        unawaited(ref.read(claudeProvider.notifier).refresh());
      }
    });
    ref.listen(tourProvider.select((tour) => tour.active), (_, active) {
      if (active) return;
      unawaited(ref.read(storiesProvider.notifier).refresh());
      unawaited(ref.read(claudeProvider.notifier).refresh());
    });
    final status = ref.watch(connectionProvider);
    final tour = ref.watch(tourProvider);
    final qa = ref.watch(qaProvider);
    final stories = ref.watch(storiesProvider);
    final story = stories.current;
    final sky = skyAt(ref.watch(clockProvider)());
    final character = CompanionCharacter.named(
      ref.watch(voiceProvider.select((voices) => voices.current?.character)),
    );
    final top = MediaQuery.paddingOf(context).top;

    return AnnotatedRegion<SystemUiOverlayStyle>(
      value: sky == Sky.day
          ? SystemUiOverlayStyle.dark
          : SystemUiOverlayStyle.light,
      child: Scaffold(
        backgroundColor: PanelColors.background,
        body: LayoutBuilder(
          builder: (context, screen) {
            final text = _Headline.height * (screen.maxWidth / 390);
            return Column(
              children: [
                Expanded(
                  child: LayoutBuilder(
                    builder: (context, stage) {
                      final chin = CompanionLayout.fit(
                        stage.biggest,
                        clearTop: top + text,
                        onLeft: false,
                      ).head.bottom;
                      return Stack(
                        children: [
                          Positioned.fill(
                            child: CompanionView(
                              character: character,
                              mood: companionMood(status, tour, qa, stories),
                              place: story?.name ?? tour.nowPlaying,
                              angle: story == null ? tour.placeAngle : null,
                              sky: sky,
                              clearTop: top + text,
                            ),
                          ),
                          Positioned(
                            top: top,
                            left: 20,
                            right: 8,
                            height: text,
                            child: _Headline(
                              status: status,
                              color: SceneColors.at(sky).text,
                            ),
                          ),
                          // 旅程中的提醒蓋在人物的衣服上：出現、消失時人物不會跳
                          if (tour.active)
                            Positioned(
                              left: 0,
                              right: 0,
                              bottom: 0,
                              child: ConstrainedBox(
                                // 店家卡片是他要看的，可以蓋到臉，但不蓋大字
                                constraints: BoxConstraints(
                                  maxHeight: stage.maxHeight - top - text,
                                ),
                                child: Column(
                                  mainAxisSize: MainAxisSize.min,
                                  children: [
                                    ConstrainedBox(
                                      constraints: BoxConstraints(
                                        maxHeight: math.min(
                                          screen.maxHeight * 0.2,
                                          stage.maxHeight - chin - 6, // 不蓋到臉
                                        ),
                                      ),
                                      child: ColoredBox(
                                        color: PanelColors.background,
                                        child: SingleChildScrollView(
                                          child: _Notes(status: status),
                                        ),
                                      ),
                                    ),
                                    const Flexible(
                                      child: Padding(
                                        padding: EdgeInsets.symmetric(
                                          horizontal: 12,
                                        ),
                                        child: PlacesCard(),
                                      ),
                                    ),
                                  ],
                                ),
                              ),
                            ),
                        ],
                      );
                    },
                  ),
                ),
                _Panel(status: status, height: screen.maxHeight),
              ],
            );
          },
        ),
      ),
    );
  }
}

/// 下面的深色區：出發前的選項、大按鈕、小按鈕。
class _Panel extends ConsumerWidget {
  const _Panel({required this.status, required this.height});

  final ConnectionStatus status;

  /// 整個畫面的高度。
  final double height;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final tour = ref.watch(tourProvider);
    final claude = ref.watch(claudeProvider);
    return SafeArea(
      top: false,
      minimum: const EdgeInsets.only(bottom: 16),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(20, 14, 20, 0),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (!tour.active)
              ConstrainedBox(
                constraints: BoxConstraints(maxHeight: height * 0.36),
                child: SingleChildScrollView(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      _Notes(status: status),
                      if (status != ConnectionStatus.connected ||
                          tour.error != null ||
                          claude.failure != null ||
                          _callsNote(claude) != null)
                        const SizedBox(height: 12),
                      if (ref.watch(recommendedPlacesProvider) != null) ...[
                        const PlacesCard(),
                        const SizedBox(height: 12),
                      ],
                      if (tour.summary != null) ...[
                        TourSummaryCard(summary: tour.summary!),
                        const SizedBox(height: 12),
                      ],
                      const TravelerPicker(),
                      const SizedBox(height: 12),
                    ],
                  ),
                ),
              ),
            if (tour.active) ...[
              const AskButton(),
              const SizedBox(height: 12),
              const _TourControls(),
            ] else
              _StartButton(enabled: status == ConnectionStatus.connected),
          ],
        ),
      ),
    );
  }
}

/// 大按鈕上的字：放大字級也不超出按鈕。
class _BigLabel extends StatelessWidget {
  const _BigLabel(this.text, {this.icon});

  static const double height = 84;

  final String text;
  final IconData? icon;

  @override
  Widget build(BuildContext context) => FittedBox(
    fit: BoxFit.scaleDown,
    child: Padding(
      padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 8),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          if (icon != null) ...[
            Icon(icon, size: 32, color: PanelColors.onAccent),
            const SizedBox(width: 10),
          ],
          Text(
            text,
            style: const TextStyle(
              fontSize: 30,
              fontWeight: FontWeight.w800,
              color: PanelColors.onAccent,
            ),
          ),
        ],
      ),
    ),
  );
}

class _StartButton extends ConsumerWidget {
  const _StartButton({required this.enabled});

  final bool enabled;

  @override
  Widget build(BuildContext context, WidgetRef ref) => TextButton(
    key: const Key('tour-toggle'),
    style: TextButton.styleFrom(
      padding: EdgeInsets.zero,
      fixedSize: const Size.fromHeight(_BigLabel.height),
      backgroundColor: PanelColors.accent,
      disabledBackgroundColor: PanelColors.accent.withValues(alpha: 0.45),
      foregroundColor: PanelColors.onAccent,
      shape: const StadiumBorder(),
    ),
    onPressed: enabled ? ref.read(tourProvider.notifier).start : null,
    child: const _BigLabel('出發'),
  );
}

/// 天空上的大字：正在介紹什麼、聽到什麼問題，或為什麼安靜；右上角是設定。
class _Headline extends ConsumerWidget {
  const _Headline({required this.status, required this.color});

  /// 390 寬的手機上留給它的高度，人物從這下面開始。
  static const double height = 124;

  final ConnectionStatus status;
  final Color color;

  /// 大字，以及底下的小字。
  static (String, String?) _text(
    ConnectionStatus status,
    TourState tour,
    QaState qa,
    StoriesState stories,
  ) {
    final story = stories.current;
    if (!tour.active) {
      if (story != null) return _story(stories);
      final label = status.label;
      return switch (status) {
        ConnectionStatus.connected => ('今天去哪走走？', label),
        ConnectionStatus.checking => (label, null),
        _ => ('先連上主機', null), // 原因寫在提醒裡
      };
    }
    if (qa.phase == QaPhase.listening) return ('放開就送出', null);
    // 答案也會跟著停，要先說為什麼沒聲音
    if (tour.headphonesLost) return ('耳機斷線，已暫停', null);
    if (tour.audioInterrupted) return ('聲音被來電或其他 App 打斷，等結束後接著講', null);
    if (qa.phase != QaPhase.idle && qa.question != null) {
      return (qa.question!, null);
    }
    if (qa.awaitingReply) return ('想去哪一家？', '按住說話，幫你看營業時間');
    if (story != null) return _story(stories);
    if (tour.paused) return ('主動介紹已暫停', null);
    final place = tour.nowPlaying;
    if (place == null) return ('陪你走', '有好內容再開口');
    final angle = tour.placeAngle;
    return (place, angle == null ? null : '在你${sideName(angle)}');
  }

  static (String, String?) _story(StoriesState stories) =>
      (stories.current!.name, stories.paused ? '故事已暫停' : '補聽中');

  /// 短的一眼看得到，長的不要佔太多行。
  static double _size(String text) => switch (text.length) {
    <= 5 => 52,
    <= 7 => 38,
    <= 16 => 30,
    _ => 23,
  };

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final (title, detail) = _text(
      status,
      ref.watch(tourProvider),
      ref.watch(qaProvider),
      ref.watch(storiesProvider),
    );
    final waiting = ref.watch(waitingStoriesProvider).length;
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Expanded(
          // 已經是大字：再放大就會折行，反而要整塊縮小才放得下
          child: MediaQuery.withClampedTextScaling(
            maxScaleFactor: 1.1,
            child: MergeSemantics(
              // 高度固定：名稱很長時整塊縮小，不蓋到人物
              child: LayoutBuilder(
                builder: (context, area) => FittedBox(
                  fit: BoxFit.scaleDown,
                  alignment: Alignment.topLeft,
                  child: SizedBox(
                    key: const Key('tour-status'),
                    width: area.maxWidth,
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          title,
                          maxLines: 3,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            fontSize: _size(title),
                            height: 1.2,
                            fontWeight: FontWeight.w900,
                            color: color,
                          ),
                        ),
                        if (detail != null)
                          Text(
                            detail,
                            style: TextStyle(
                              fontSize: 21,
                              fontWeight: FontWeight.w600,
                              color: color,
                            ),
                          ),
                      ],
                    ),
                  ),
                ),
              ),
            ),
          ),
        ),
        // 上下排：大字的寬度不變
        Column(
          children: [
            IconButton(
              key: const Key('open-settings'),
              icon: const Icon(Icons.settings),
              iconSize: 28,
              color: color,
              tooltip: '設定',
              onPressed: () => Navigator.of(context).push(
                MaterialPageRoute<void>(builder: (_) => const SettingsScreen()),
              ),
            ),
            IconButton(
              key: const Key('open-stories'),
              icon: Badge(
                isLabelVisible: waiting > 0,
                label: ExcludeSemantics(child: Text('$waiting')), // 提示已經念了
                backgroundColor: PanelColors.accent,
                textColor: PanelColors.onAccent,
                child: const Icon(Icons.headphones),
              ),
              iconSize: 28,
              color: color,
              tooltip: waiting > 0 ? '還沒聽的故事，$waiting 段' : '還沒聽的故事',
              onPressed: () => Navigator.of(context).push(
                MaterialPageRoute<void>(builder: (_) => const StoriesScreen()),
              ),
            ),
          ],
        ),
      ],
    );
  }
}

/// 出發前先說 Claude 次數不夠，不要走了才發現；夠走一趟就是 null。
String? _callsNote(ClaudeState claude) {
  final limits = claude.limits;
  if (limits == null || limits.totalLeft >= limits.perTrip) return null;
  return limits.totalLeft == 0
      ? 'Claude 次數用完了，到設定調高才有新故事'
      : 'Claude 只剩 ${limits.totalLeft} 次，可能不夠走完一趟';
}

/// 需要使用者知道的提醒與問題；沒有就不佔位置。
class _Notes extends ConsumerWidget {
  const _Notes({required this.status});

  final ConnectionStatus status;

  static String _modeLabel(RecognitionMode mode) => switch (mode) {
    RecognitionMode.onDevice => '本機辨識',
    RecognitionMode.online => '線上辨識（語音會送到 Apple）',
  };

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final tour = ref.watch(tourProvider);
    final claude = ref.watch(claudeProvider);
    final qa = ref.watch(qaProvider);
    final asking = qa.phase != QaPhase.idle;
    final checking = status == ConnectionStatus.checking;
    const error = PanelColors.warning;
    Widget note(String text, {String? id, Color? color}) => Padding(
      padding: const EdgeInsets.fromLTRB(20, 10, 20, 0),
      child: Text(
        text,
        key: id == null ? null : Key(id),
        textAlign: TextAlign.center,
        style: TextStyle(fontSize: 15, color: color ?? PanelColors.text),
      ),
    );
    return Column(
      children: [
        // 剛發生的排最前面：位置有限，後面的要捲動才看得到
        if (tour.active && qa.quotaExhausted)
          note('Claude 額度用完了，這題先不回答', id: 'qa-quota', color: error),
        if (tour.active && qa.error != null)
          note(qa.error!, id: 'qa-error', color: error),
        if (tour.error != null)
          note(tour.error!, id: 'tour-error', color: error),
        if (claude.failure != null)
          note(claude.failure!, id: 'claude-failure-note', color: error),
        if (status != ConnectionStatus.connected && !(checking && !tour.active))
          note(status.label),
        if (!tour.active && status == ConnectionStatus.connected)
          if (_callsNote(claude) case final calls?)
            note(calls, id: 'claude-calls-note', color: error),
        if (tour.active && !tour.locationAccess.keepsWorkingWhenLocked)
          note(
            '定位目前只允許「使用 App 期間」：手機鎖定螢幕時可能收不到位置。'
            '請到「設定 → Buddy Tour → 位置」改成「永遠」。',
            id: 'location-hint',
            color: error,
          ),
        if (tour.locationPoor)
          note(
            '定位還不夠準，準了就接著介紹。'
            '一直這樣的話，請到「設定 → Buddy Tour → 位置」打開「精確位置」。',
            id: 'location-poor',
            color: error,
          ),
        if (tour.stoppedReason != null)
          note(
            HomeScreen.stoppedLabel(tour.stoppedReason!),
            id: 'stopped-reason',
            color: error,
          ),
        if (tour.active) ...[
          if (tour.resumed)
            note('剛才 App 被關掉了，已經接著同一趟。不走了就按「結束」。', id: 'tour-resumed'),
          if (tour.voiceChanging) note('這段播完就換，下一段準備中…', id: 'voice-changing'),
          if (asking && qa.mode != null) note(_modeLabel(qa.mode!)),
          if (qa.phase == QaPhase.asking && qa.searchingWeb)
            note('正在上網查…', id: 'qa-searching'),
        ],
      ],
    );
  }
}

/// 一排按鈕平分寬度；字太大就縮到放得下。
Widget _pillLabel(String text, {IconData? icon}) => FittedBox(
  fit: BoxFit.scaleDown,
  child: Row(
    mainAxisSize: MainAxisSize.min,
    children: [
      if (icon != null) ...[Icon(icon, size: 20), const SizedBox(width: 5)],
      Text(text),
    ],
  ),
);

class _TourControls extends ConsumerWidget {
  const _TourControls();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final tour = ref.watch(tourProvider);
    final idle = ref.watch(qaProvider.select((qa) => qa.phase == QaPhase.idle));
    final controller = ref.read(tourProvider.notifier);
    final stories = ref.watch(storiesProvider);
    // 播故事的時候，這顆鍵管的是故事（和耳機鍵一樣）
    final story = stories.current != null;
    final quiet =
        tour.audioInterrupted || (story ? stories.paused : tour.paused);
    final player = ref.read(storiesProvider.notifier);
    return Row(
      spacing: 8,
      children: [
        Expanded(
          child: OutlinedButton(
            key: const Key('tour-pause'),
            style: pillStyle(),
            onPressed: switch ((story, quiet)) {
              (true, true) => player.resume,
              (true, false) => player.pause,
              (false, true) => controller.resume,
              (false, false) => controller.pause,
            },
            child: _pillLabel(
              '${quiet ? '繼續' : '暫停'}${story ? '故事' : '介紹'}',
              icon: quiet ? Icons.play_arrow : Icons.pause,
            ),
          ),
        ),
        Expanded(
          child: OutlinedButton(
            key: const Key('photo-button'),
            style: pillStyle(),
            onPressed: idle ? ref.read(qaProvider.notifier).askWithPhoto : null,
            child: _pillLabel('拍照問', icon: Icons.photo_camera),
          ),
        ),
        Expanded(
          child: OutlinedButton(
            key: const Key('tour-toggle'),
            style: pillStyle(),
            onPressed: controller.end,
            child: _pillLabel('結束'),
          ),
        ),
      ],
    );
  }
}

class TravelerPicker extends ConsumerWidget {
  const TravelerPicker({super.key});

  static const _modes = {TravelMode.walking: '走路', TravelMode.driving: '開車'};
  static const _companions = {
    Companions.solo: '一個人',
    Companions.couple: '情侶',
    Companions.family: '家人',
    Companions.friends: '朋友',
  };

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final traveler = ref.watch(travelerProvider);
    final notifier = ref.read(travelerProvider.notifier);
    // 回呼裡要讀點選當下的最新狀態：連續快速點選時，build 時的 traveler 已經過期
    TravelerState current() => ref.read(travelerProvider);
    Widget pill(
      String label, {
      Key? key,
      required bool selected,
      required TravelerState Function(TravelerState) change,
    }) => MergeSemantics(
      child: Semantics(
        selected: selected,
        child: OutlinedButton(
          key: key,
          style: pillStyle(selected: selected),
          onPressed: () => notifier.save(change(current())),
          child: _pillLabel(label),
        ),
      ),
    );
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      spacing: 8,
      children: [
        Row(
          key: const Key('traveler-mode'),
          spacing: 8,
          children: [
            for (final entry in _modes.entries)
              Expanded(
                child: pill(
                  entry.value,
                  selected: traveler.mode == entry.key,
                  change: (value) => value.copyWith(mode: entry.key),
                ),
              ),
          ],
        ),
        Row(
          key: const Key('traveler-companions'),
          spacing: 8,
          children: [
            for (final entry in _companions.entries)
              Expanded(
                child: pill(
                  entry.value,
                  selected: traveler.companions == entry.key,
                  change: (value) => value.copyWith(companions: entry.key),
                ),
              ),
          ],
        ),
        pill(
          '有小朋友同行',
          key: const Key('traveler-children'),
          selected: traveler.withChildren,
          change: (value) => value.copyWith(withChildren: !value.withChildren),
        ),
      ],
    );
  }
}

/// 一趟結束後顯示的用量摘要（設計文件第 11、13 節）。
class TourSummaryCard extends StatelessWidget {
  const TourSummaryCard({super.key, required this.summary});

  final TourSummary summary;

  static const _windowNames = {'five_hour': '5 小時', 'seven_day': '7 天'};

  static String _percent(double value) => '${(value * 100).round()}%';

  static String _change(double value) {
    final points = (value * 100).round();
    return points >= 0 ? '+$points%' : '$points%';
  }

  @override
  Widget build(BuildContext context) {
    final minutes = (summary.durationSeconds / 60).round();
    return Card(
      key: const Key('tour-summary'),
      margin: EdgeInsets.zero,
      elevation: 0,
      color: PanelColors.pill,
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: DefaultTextStyle.merge(
          style: const TextStyle(color: PanelColors.text),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              const Text(
                '這一趟',
                style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
              ),
              const SizedBox(height: 8),
              Text('${summary.narrations} 段介紹，走了約 $minutes 分鐘'),
              Text('呼叫 Claude ${summary.calls} 次'),
              for (final entry in summary.utilization.entries)
                Text(
                  '${_windowNames[entry.key] ?? entry.key}額度 '
                  '${_percent(entry.value.last)}'
                  '（本趟 ${_change(entry.value.change)}）',
                ),
              if (summary.hitLimit)
                const Text(
                  '這趟撞到額度上限了',
                  style: TextStyle(color: PanelColors.warning),
                ),
            ],
          ),
        ),
      ),
    );
  }
}

/// 按住說話發問（設計文件第 8 節）：按下開始聽，放開就送出並等答案；答案以語音播出。
///
/// 用 [Listener] 而不是長按手勢：一按下就要開麥克風，不等長按的判定時間。
class AskButton extends ConsumerWidget {
  const AskButton({super.key});

  static String _label(QaPhase phase) => switch (phase) {
    QaPhase.idle => '按住說話',
    QaPhase.listening => '聽你說…',
    QaPhase.photographing => '拍照中…',
    QaPhase.asking => '想一想…',
    QaPhase.answering => '回答中…',
  };

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final phase = ref.watch(qaProvider.select((qa) => qa.phase));
    final controller = ref.read(qaProvider.notifier);
    return Semantics(
      button: true,
      child: Listener(
        key: const Key('ask-button'),
        behavior: HitTestBehavior.opaque,
        onPointerDown: (_) => controller.press(),
        onPointerUp: (_) => controller.release(),
        // 手指被系統奪走（例如被當成捲動）：不要把講到一半的話送出去
        onPointerCancel: (_) {
          if (!context.mounted) return; // 按住時旅程結束，按鈕已經不在了
          // 只有「按住中」才丟掉錄音；答案播放中碰一下又被取消，不該停掉答案
          if (ref.read(qaProvider).phase == QaPhase.listening) {
            controller.cancel();
          }
        },
        child: DecoratedBox(
          decoration: ShapeDecoration(
            shape: const StadiumBorder(),
            color: phase == QaPhase.listening
                ? PanelColors.listening
                : PanelColors.accent,
          ),
          child: SizedBox(
            height: _BigLabel.height,
            width: double.infinity,
            child: Center(
              child: _BigLabel(
                _label(phase),
                icon: switch (phase) {
                  QaPhase.idle || QaPhase.listening => Icons.mic,
                  _ => null,
                },
              ),
            ),
          ),
        ),
      ),
    );
  }
}
