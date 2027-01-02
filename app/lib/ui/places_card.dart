import 'dart:async';

// ignore: deprecated_member_use, 之後改用 material_ui（#72）
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:url_launcher/url_launcher.dart';

import '../qa/qa_api.dart';
import '../qa/recommended_places.dart';
import 'panel_colors.dart';

/// 打開網頁或對應的 App；回傳有沒有打開。
final openLinkProvider = Provider<Future<bool> Function(Uri)>(
  (ref) =>
      (link) => launchUrl(link, mode: LaunchMode.externalApplication),
);

/// 剛才推薦的店：說了什麼、每家店一行，點了開 Google 地圖。沒有推薦過就不佔位置。
class PlacesCard extends ConsumerWidget {
  const PlacesCard({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final recommended = ref.watch(recommendedPlacesProvider);
    if (recommended == null) return const SizedBox.shrink();
    return Container(
      key: const Key('places-card'),
      padding: const EdgeInsets.fromLTRB(16, 4, 4, 14),
      decoration: BoxDecoration(
        color: PanelColors.pill,
        borderRadius: BorderRadius.circular(20),
      ),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(
                child: Semantics(
                  header: true,
                  child: Text(
                    '剛才推薦的店',
                    // 標題讓一點位置給店家：字放到最大時整張卡片才放得下
                    textScaler: MediaQuery.textScalerOf(
                      context,
                    ).clamp(maxScaleFactor: 1.5),
                    style: const TextStyle(
                      fontSize: 18,
                      fontWeight: FontWeight.w800,
                      color: PanelColors.text,
                    ),
                  ),
                ),
              ),
              IconButton(
                key: const Key('places-dismiss'),
                icon: const Icon(Icons.close),
                color: PanelColors.text,
                tooltip: '關掉',
                onPressed: ref.read(recommendedPlacesProvider.notifier).dismiss,
              ),
            ],
          ),
          // Google 規定的標示：字、顏色都不能改，不能折行，12 到 16 大；不必捲動就看得到
          Padding(
            padding: const EdgeInsets.only(bottom: 6),
            child: Text(
              'Google Maps',
              key: const Key('google-maps'),
              softWrap: false,
              maxLines: 1,
              textScaler: MediaQuery.textScalerOf(
                context,
              ).clamp(minScaleFactor: 12 / 14, maxScaleFactor: 16 / 14),
              style: const TextStyle(
                fontSize: 14,
                letterSpacing: 0,
                color: Colors.white,
              ),
            ),
          ),
          Flexible(
            child: SingleChildScrollView(
              padding: const EdgeInsets.only(right: 12),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  for (final place in recommended.places)
                    _PlaceRow(place, driving: recommended.driving),
                  const SizedBox(height: 8),
                  for (final text in recommended.texts)
                    Padding(
                      padding: const EdgeInsets.only(bottom: 10),
                      child: Text(
                        text,
                        style: const TextStyle(
                          fontSize: 16,
                          height: 1.5,
                          color: PanelColors.textSoft,
                        ),
                      ),
                    ),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _PlaceRow extends ConsumerWidget {
  const _PlaceRow(this.place, {required this.driving});

  final AnswerPlace place;
  final bool driving;

  Future<void> _open(BuildContext context, WidgetRef ref) async {
    var opened = false;
    try {
      opened = await ref.read(openLinkProvider)(Uri.parse(place.url));
    } catch (error) {
      debugPrint('打不開店家頁面：$error');
    }
    if (opened || !context.mounted) return;
    ScaffoldMessenger.of(
      context,
    ).showSnackBar(const SnackBar(content: Text('打不開 Google 地圖，等一下再試')));
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final detail = [
      if (place.minutes != null)
        '${driving ? '開車' : '走路'}約 ${place.minutes} 分鐘',
      if (!place.told) '也查到',
    ].join('・');
    return Semantics(
      link: true,
      child: InkWell(
        onTap: () => unawaited(_open(context, ref)),
        child: ConstrainedBox(
          constraints: const BoxConstraints(minHeight: 48),
          child: Padding(
            padding: const EdgeInsets.symmetric(vertical: 6),
            child: Row(
              spacing: 8,
              children: [
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        place.name,
                        style: TextStyle(
                          fontSize: 17,
                          fontWeight: FontWeight.w700,
                          color: place.told
                              ? PanelColors.accent
                              : PanelColors.textSoft,
                        ),
                      ),
                      if (detail.isNotEmpty)
                        Text(
                          detail,
                          style: const TextStyle(
                            fontSize: 15,
                            color: PanelColors.textSoft,
                          ),
                        ),
                    ],
                  ),
                ),
                const Icon(
                  Icons.open_in_new,
                  size: 20,
                  color: PanelColors.textSoft,
                  semanticLabel: '開啟 Google 地圖',
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
