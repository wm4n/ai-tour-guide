// ignore: deprecated_member_use, 之後改用 material_ui（#72）
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../qa/qa_controller.dart';
import '../tour/tour_controller.dart';
import '../voice/voice_controller.dart';
import 'companion/character.dart';
import 'companion/companion_mood.dart';
import 'companion/companion_portrait.dart';
import 'panel_colors.dart';
import 'panel_widgets.dart';

/// 誰陪你走：主機上的每個聲音是一位人物，點了就換。連不上主機時只顯示目前這位。
class VoiceSection extends ConsumerWidget {
  const VoiceSection({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final voices = ref.watch(voiceProvider);
    final controller = ref.read(voiceProvider.notifier);
    final sky = skyAt(ref.watch(clockProvider)());
    final catalog = voices.catalog;
    final current = voices.current;
    // 發問中再試聽，兩段聲音會疊在一起
    final canPreview = ref.watch(
      qaProvider.select((qa) => qa.phase == QaPhase.idle),
    );
    return PanelSection(
      title: '誰陪你走',
      children: [
        if (voices.loading && catalog == null)
          const Padding(
            padding: EdgeInsets.only(bottom: 12),
            child: LinearProgressIndicator(),
          )
        else if (catalog == null)
          PanelNote(
            current == null ? '連不上主機，還不知道現在是誰陪你走' : '連不上主機，只顯示現在陪你走的這位',
            key: const Key('voices-offline'),
          )
        else if (catalog.currentVoice == null)
          PanelNote(
            '目前的聲音（${catalog.current}）不在清單上：主機上它的 voice.toml 不見了或寫壞了',
            key: const Key('voice-current-missing'),
            warning: true,
          )
        else if (!catalog.currentVoice!.phrasesReady)
          const PanelNote(
            '目前的聲音還沒有準備好固定短句：連不上主機時可能聽不到提示，請在主機上產生',
            key: Key('voice-current-not-ready'),
            warning: true,
          ),
        if (voices.error != null)
          PanelNote(
            voices.error!,
            key: const Key('voice-error'),
            warning: true,
          ),
        if (catalog != null)
          _Cards([
            for (final voice in catalog.voices)
              _VoiceCard(
                name: voice.name,
                displayName: voice.displayName,
                description: voice.description,
                character: CompanionCharacter.named(voice.character),
                sky: sky,
                current: voice.name == catalog.current,
                ready: voice.phrasesReady,
                previewable: true,
                previewing: voices.previewing == voice.name,
                switching: voices.switching == voice.name,
                onPreview: voice.phrasesReady && canPreview
                    ? () => controller.preview(voice.name)
                    : null,
                // 切換中還可以再點別的（包括原本的聲音），以最後一次為準
                onSelect:
                    voice.phrasesReady &&
                        (voice.name != catalog.current ||
                            voices.switching != null)
                    ? () => controller.select(voice)
                    : null,
              ),
          ])
        else if (!voices.loading && current != null)
          _Cards([
            _VoiceCard(
              name: current.name,
              displayName: current.displayName,
              character: CompanionCharacter.named(current.character),
              sky: sky,
              current: true,
            ),
          ]),
      ],
    );
  }
}

/// 一排兩張；字放大時一排一張。
class _Cards extends StatelessWidget {
  const _Cards(this.cards);

  final List<Widget> cards;

  @override
  Widget build(BuildContext context) {
    final columns = MediaQuery.textScalerOf(context).scale(10) > 13 ? 1 : 2;
    return Column(
      spacing: 12,
      children: [
        for (var i = 0; i < cards.length; i += columns)
          IntrinsicHeight(
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              spacing: 12,
              children: [
                for (var j = i; j < i + columns; j++)
                  Expanded(
                    child: j < cards.length ? cards[j] : const SizedBox(),
                  ),
              ],
            ),
          ),
      ],
    );
  }
}

class _VoiceCard extends StatelessWidget {
  const _VoiceCard({
    required this.name,
    required this.displayName,
    required this.character,
    required this.sky,
    required this.current,
    this.description = '',
    this.ready = true,
    this.previewable = false,
    this.previewing = false,
    this.switching = false,
    this.onPreview,
    this.onSelect,
  });

  final String name;
  final String displayName;
  final String description;
  final CompanionCharacter character;
  final Sky sky;
  final bool current;

  /// 固定短句都準備好了，可以選。
  final bool ready;

  /// 離線時沒有試聽按鈕；有按鈕但 [onPreview] 是 null 時顯示為不能按。
  final bool previewable;
  final bool previewing;
  final bool switching;
  final VoidCallback? onPreview;
  final VoidCallback? onSelect;

  @override
  Widget build(BuildContext context) {
    final details = [
      if (description.isNotEmpty) description,
      if (!ready) '短句尚未準備',
    ].join('・');
    return Stack(
      fit: StackFit.passthrough,
      children: [
        MergeSemantics(
          child: Semantics(
            selected: current,
            button: true,
            enabled: ready,
            child: Material(
              color: PanelColors.pill,
              clipBehavior: Clip.antiAlias,
              shape: RoundedRectangleBorder(
                borderRadius: BorderRadius.circular(22),
                side: current
                    ? const BorderSide(color: PanelColors.accent, width: 4)
                    : BorderSide.none,
              ),
              child: InkWell(
                key: Key('voice-$name'),
                onTap: onSelect,
                child: Opacity(
                  opacity: ready ? 1 : 0.45,
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      SizedBox(
                        height: 156,
                        child: CompanionPortrait(
                          character: character,
                          sky: sky,
                          talking: previewing,
                        ),
                      ),
                      Padding(
                        padding: const EdgeInsets.fromLTRB(14, 10, 14, 14),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Padding(
                              // 右邊留給試聽的按鈕
                              padding: EdgeInsets.only(
                                right: previewable ? 44 : 0,
                              ),
                              child: Text(
                                displayName,
                                style: const TextStyle(
                                  fontSize: 19,
                                  fontWeight: FontWeight.w800,
                                  color: PanelColors.text,
                                ),
                              ),
                            ),
                            if (details.isNotEmpty)
                              Padding(
                                padding: const EdgeInsets.only(top: 4),
                                child: Text(
                                  details,
                                  style: const TextStyle(
                                    fontSize: 14,
                                    color: PanelColors.textSoft,
                                  ),
                                ),
                              ),
                          ],
                        ),
                      ),
                    ],
                  ),
                ),
              ),
            ),
          ),
        ),
        if (switching || current)
          Positioned(
            top: 12,
            left: 12,
            child: IgnorePointer(
              child: switching
                  ? const SizedBox.square(
                      dimension: 26,
                      child: CircularProgressIndicator(
                        strokeWidth: 4,
                        color: PanelColors.background,
                        semanticsLabel: '切換中',
                      ),
                    )
                  : const ExcludeSemantics(
                      child: DecoratedBox(
                        decoration: ShapeDecoration(
                          shape: CircleBorder(),
                          color: PanelColors.background,
                        ),
                        child: Icon(
                          Icons.check_circle,
                          size: 28,
                          color: PanelColors.accent,
                        ),
                      ),
                    ),
            ),
          ),
        if (previewable)
          Positioned(
            top: 130, // 一半壓在人物上
            right: 8,
            child: IconButton(
              key: Key('voice-preview-$name'),
              tooltip: '試聽$displayName',
              icon: Icon(previewing ? Icons.volume_up : Icons.play_arrow),
              style: IconButton.styleFrom(
                fixedSize: const Size.square(48),
                backgroundColor: PanelColors.text, // 黃色留給選中的那位
                foregroundColor: PanelColors.onAccent,
                disabledBackgroundColor: PanelColors.background,
                disabledForegroundColor: PanelColors.textSoft,
              ),
              onPressed: onPreview,
            ),
          ),
      ],
    );
  }
}
