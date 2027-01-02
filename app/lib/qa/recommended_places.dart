import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../host/host_connection.dart';
import 'qa_api.dart';

/// 剛才推薦的店：畫面上那張卡片的內容。
class RecommendedPlaces {
  const RecommendedPlaces({
    required this.texts,
    required this.places,
    this.driving = false,
  });

  /// 說過的話：推薦的那一段，之後接著問同一批店的回答接在後面。
  final List<String> texts;
  final List<AnswerPlace> places;
  final bool driving;

  Map<String, dynamic> toJson() => {
    'texts': texts,
    'places': [for (final place in places) place.toJson()],
    'driving': driving,
  };

  static RecommendedPlaces fromJson(Map<String, dynamic> json) =>
      RecommendedPlaces(
        texts: (json['texts'] as List).cast<String>().toList(),
        places: [
          for (final place in json['places'] as List)
            AnswerPlace.fromJson(place as Map<String, dynamic>),
        ],
        driving: json['driving'] as bool,
      );
}

final recommendedPlacesProvider =
    NotifierProvider<RecommendedPlacesController, RecommendedPlaces?>(
      RecommendedPlacesController.new,
    );

/// 存在手機上：走到一半 App 被系統關掉，再打開還查得到是哪幾家。留到下一次推薦或他關掉。
class RecommendedPlacesController extends Notifier<RecommendedPlaces?> {
  static const key = 'places.recommended';
  static const _maxTexts = 5;

  @override
  RecommendedPlaces? build() {
    final saved = ref.read(sharedPreferencesProvider).get(key);
    if (saved is! String) return null;
    try {
      return RecommendedPlaces.fromJson(
        jsonDecode(saved) as Map<String, dynamic>,
      );
    } catch (error) {
      debugPrint('讀不出上次推薦的店：$error');
      return null;
    }
  }

  /// 這一題的回答用到了店家，或剛推薦完在問他想去哪一家。
  void note(AnswerPoll answer, {required bool driving}) {
    // 推薦的是上網查到的，沒有店家頁面可以列：不要留著上一批，他會以為說的是那幾家
    if (answer.places.isEmpty) return dismiss();
    final last = state;
    // 接著問同一批店（「第二家幾點開」）：推薦的那段話留著，回答接在後面
    final goesOn =
        !answer.invitesReply &&
        last != null &&
        setEquals(
          {for (final place in last.places) place.url},
          {for (final place in answer.places) place.url},
        );
    if (!goesOn) {
      _set(
        RecommendedPlaces(
          texts: [answer.text],
          places: answer.places,
          driving: driving,
        ),
      );
      return;
    }
    final asked = [...last.texts.skip(1), answer.text];
    _set(
      RecommendedPlaces(
        texts: [
          last.texts.first,
          ...asked.skip(
            asked.length < _maxTexts ? 0 : asked.length - _maxTexts + 1,
          ),
        ],
        places: [
          for (final place in last.places)
            place.told ||
                    !answer.places.any((p) => p.url == place.url && p.told)
                ? place
                : place.asTold(),
        ],
        driving: last.driving,
      ),
    );
  }

  void dismiss() {
    state = null;
    ref.read(sharedPreferencesProvider).remove(key);
  }

  void _set(RecommendedPlaces places) {
    state = places;
    ref
        .read(sharedPreferencesProvider)
        .setString(key, jsonEncode(places.toJson()));
  }
}
