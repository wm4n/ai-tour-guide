import 'dart:async';

// ignore: deprecated_member_use, 之後改用 material_ui（#72）
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../diagnostics/app_log.dart';
import '../host/host_client.dart';
import '../host/host_connection.dart';
import '../qa/qa_controller.dart';
import '../qa/speech_recognizer.dart';
import '../tour/geo.dart';
import '../tour/tour_api.dart';
import '../tour/tour_controller.dart';
import '../tour/traveler_state.dart';
import '../voice/voice_controller.dart';
import 'cat/cat_face.dart';
import 'cat/cat_mood.dart';
import 'settings_screen.dart';

class HomeScreen extends ConsumerStatefulWidget {
  const HomeScreen({super.key});

  static String statusLabel(ConnectionStatus status) => switch (status) {
    ConnectionStatus.connected => '主機已連線',
    ConnectionStatus.unreachable => '主機未連線',
    ConnectionStatus.unauthorized => '主機未連線：token 不正確',
    ConnectionStatus.notConfigured => '尚未設定主機位址',
    ConnectionStatus.checking => '檢查主機中…',
  };

  static String stoppedLabel(String reason) => switch (reason) {
    'quota' => 'Claude 額度用完了，先安靜陪你走',
    'llm_budget' => '這一趟的 Claude 呼叫次數用完了，先安靜陪你走；下一趟會重新計算',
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
      }
    });
    final status = ref.watch(connectionProvider);
    final tour = ref.watch(tourProvider);
    final qa = ref.watch(qaProvider);
    final sky = skyAt(ref.watch(clockProvider)());
    final top = MediaQuery.paddingOf(context).top;
    // 出發前嘴巴不會張開，選項可以往上貼近一點
    final overlap = tour.active ? 0.0 : 36.0;

    return AnnotatedRegion<SystemUiOverlayStyle>(
      value: sky == Sky.night
          ? SystemUiOverlayStyle.light
          : SystemUiOverlayStyle.dark,
      child: Scaffold(
        backgroundColor: CatColors.white,
        body: LayoutBuilder(
          builder: (context, screen) => Column(
            children: [
              Expanded(
                child: LayoutBuilder(
                  builder: (context, area) {
                    final layout = CatLayout.fit(
                      area.biggest,
                      top: top,
                      overlap: overlap,
                    );
                    return Stack(
                      clipBehavior: Clip.none,
                      children: [
                        Positioned.fill(
                          child: CatFace(
                            mood: catMood(status, tour, qa),
                            angle: tour.placeAngle,
                            sky: sky,
                            layout: layout,
                          ),
                        ),
                        Positioned(
                          top: top,
                          left: 0,
                          right: 0,
                          child: _BetweenEars(
                            color: CatColors.onSky(sky),
                            connected: status == ConnectionStatus.connected,
                          ),
                        ),
                        Positioned.fromRect(
                          rect: layout.nose,
                          child: tour.active
                              ? AskButton(label: layout.noseLabel.size)
                              : _StartButton(
                                  label: layout.noseLabel.size,
                                  enabled: status == ConnectionStatus.connected,
                                ),
                        ),
                      ],
                    );
                  },
                ),
              ),
              ConstrainedBox(
                constraints: BoxConstraints(maxHeight: screen.maxHeight / 2),
                child: SingleChildScrollView(
                  child: SafeArea(
                    top: false,
                    minimum: const EdgeInsets.only(bottom: 16),
                    child: Padding(
                      padding: const EdgeInsets.fromLTRB(20, 8, 20, 0),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          if (tour.active) const _TourStatus(),
                          _Notes(status: status),
                          if (tour.active)
                            const _TourControls()
                          else ...[
                            if (tour.summary != null) ...[
                              TourSummaryCard(summary: tour.summary!),
                              const SizedBox(height: 12),
                            ],
                            const TravelerPicker(),
                          ],
                        ],
                      ),
                    ),
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

/// 兩耳之間：設定，以及主機連上了沒。
class _BetweenEars extends StatelessWidget {
  const _BetweenEars({required this.color, required this.connected});

  final Color color;
  final bool connected;

  @override
  Widget build(BuildContext context) => Column(
    children: [
      IconButton(
        key: const Key('open-settings'),
        icon: const Icon(Icons.settings),
        color: color,
        tooltip: '設定',
        onPressed: () => Navigator.of(
          context,
        ).push(MaterialPageRoute<void>(builder: (_) => const SettingsScreen())),
      ),
      if (connected)
        MediaQuery.withClampedTextScaling(
          maxScaleFactor: 1.2, // 兩耳之間只有這麼寬
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(Icons.check_circle, size: 16, color: color),
              const SizedBox(width: 4),
              Text(
                HomeScreen.statusLabel(ConnectionStatus.connected),
                style: TextStyle(
                  fontSize: 14,
                  fontWeight: FontWeight.w600,
                  color: color,
                ),
              ),
            ],
          ),
        ),
    ],
  );
}

/// 鼻子上的字：放大字級也不超出鼻子。
class _NoseLabel extends StatelessWidget {
  const _NoseLabel(this.text, {required this.size, this.faded = false});

  final String text;
  final Size size;
  final bool faded;

  @override
  Widget build(BuildContext context) => Align(
    alignment: const Alignment(0, -0.3), // 鼻子下面是尖的，字放在偏上的寬處
    child: SizedBox.fromSize(
      size: size,
      child: FittedBox(
        fit: BoxFit.scaleDown,
        child: Text(
          text,
          style: TextStyle(
            fontSize: 28,
            fontWeight: FontWeight.w700,
            color: CatColors.dark.withValues(alpha: faded ? 0.45 : 1),
          ),
        ),
      ),
    ),
  );
}

class _StartButton extends ConsumerWidget {
  const _StartButton({required this.label, required this.enabled});

  final Size label;
  final bool enabled;

  @override
  Widget build(BuildContext context, WidgetRef ref) => TextButton(
    key: const Key('tour-toggle'),
    style: TextButton.styleFrom(
      padding: EdgeInsets.zero,
      foregroundColor: CatColors.dark,
      shape: const OvalBorder(),
    ),
    onPressed: enabled ? ref.read(tourProvider.notifier).start : null,
    child: _NoseLabel('出發', size: label, faded: !enabled),
  );
}

/// 下巴上的大字：正在介紹什麼、聽到什麼問題，或為什麼安靜。
class _TourStatus extends ConsumerWidget {
  const _TourStatus();

  static String _text(TourState tour, QaState qa) {
    if (qa.phase == QaPhase.listening) return '放開就送出';
    // 答案也會跟著停，要先說為什麼沒聲音
    if (tour.headphonesLost) return '耳機斷線，已暫停';
    if (tour.audioInterrupted) return '聲音被來電或其他 App 打斷，等結束後接著講';
    if (qa.phase != QaPhase.idle && qa.question != null) return qa.question!;
    if (tour.paused) return '主動介紹已暫停';
    final place = tour.nowPlaying;
    if (place == null) return '陪你走，有好內容再開口';
    final angle = tour.placeAngle;
    return angle == null ? place : '${sideName(angle)}，$place';
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final text = _text(ref.watch(tourProvider), ref.watch(qaProvider));
    return Padding(
      padding: const EdgeInsets.only(bottom: 12),
      child: Text(
        text,
        key: const Key('tour-status'),
        textAlign: TextAlign.center,
        maxLines: 3,
        overflow: TextOverflow.ellipsis,
        style: TextStyle(
          fontSize: text.length <= 9 ? 32 : 22, // 短的一眼看得到，長的不要佔太多行
          height: 1.3,
          fontWeight: FontWeight.w700,
          color: CatColors.dark,
        ),
      ),
    );
  }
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
    final qa = ref.watch(qaProvider);
    final asking = qa.phase != QaPhase.idle;
    final error = Theme.of(context).colorScheme.error;
    Widget note(String text, {String? id, Color? color}) => Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: Text(
        text,
        key: id == null ? null : Key(id),
        textAlign: TextAlign.center,
        style: TextStyle(fontSize: 15, color: color ?? CatColors.dark),
      ),
    );
    return Column(
      children: [
        if (status != ConnectionStatus.connected)
          note(HomeScreen.statusLabel(status)),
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
          if (qa.quotaExhausted)
            note('Claude 額度用完了，這題先不回答', id: 'qa-quota', color: error),
          if (qa.error != null) note(qa.error!, id: 'qa-error', color: error),
        ],
        if (tour.error != null)
          note(tour.error!, id: 'tour-error', color: error),
      ],
    );
  }
}

ButtonStyle _pillStyle({bool selected = false}) => OutlinedButton.styleFrom(
  minimumSize: const Size(0, 52),
  padding: const EdgeInsets.symmetric(horizontal: 6),
  side: BorderSide.none,
  shape: const StadiumBorder(),
  backgroundColor: selected ? CatColors.dark : CatColors.pill,
  foregroundColor: selected ? CatColors.white : CatColors.dark,
  disabledBackgroundColor: CatColors.pill.withValues(alpha: 0.5),
  textStyle: const TextStyle(fontSize: 17, fontWeight: FontWeight.w600),
);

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
    final quiet = tour.paused || tour.audioInterrupted;
    return Row(
      spacing: 8,
      children: [
        Expanded(
          child: OutlinedButton(
            key: const Key('tour-pause'),
            style: _pillStyle(),
            onPressed: quiet ? controller.resume : controller.pause,
            child: _pillLabel(
              quiet ? '繼續介紹' : '暫停介紹',
              icon: quiet ? Icons.play_arrow : Icons.pause,
            ),
          ),
        ),
        Expanded(
          child: OutlinedButton(
            key: const Key('photo-button'),
            style: _pillStyle(),
            onPressed: idle ? ref.read(qaProvider.notifier).askWithPhoto : null,
            child: _pillLabel('拍照問', icon: Icons.photo_camera),
          ),
        ),
        Expanded(
          child: OutlinedButton(
            key: const Key('tour-toggle'),
            style: _pillStyle(),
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
          style: _pillStyle(selected: selected),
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
      color: CatColors.pill,
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text('這一趟', style: Theme.of(context).textTheme.titleMedium),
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
              Text(
                '這趟撞到額度上限了',
                style: TextStyle(color: Theme.of(context).colorScheme.error),
              ),
          ],
        ),
      ),
    );
  }
}

/// 鼻子＝按住說話發問（設計文件第 8 節）：按下開始聽，放開就送出並等答案；答案以語音播出。
///
/// 用 [Listener] 而不是長按手勢：一按下就要開麥克風，不等長按的判定時間。
class AskButton extends ConsumerWidget {
  const AskButton({super.key, required this.label});

  /// 字可以用的範圍。
  final Size label;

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
        child: _NoseLabel(_label(phase), size: label),
      ),
    );
  }
}
