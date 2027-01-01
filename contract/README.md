# App 與主機的 JSON 契約

這裡是主機**實際輸出**的回應範例。兩邊各有測試讀同一份：

- 主機：`host/tests/qa/test_qa_api.py（`test_the_responses_match_the_contract…`）` 呼叫真的端點，把結果（id 與秒數正規化後）和這些檔案比對。
- App：`app/test/qa/contract_test.dart` 用這些檔案當主機的回應，確認 `HttpQaApi` 解得開。
- 聲音清單 `voices.json`、換聲音 `voice-switch.json`：主機 `host/tests/test_voices_api.py`、App `app/test/voice/voice_api_test.dart`。
- Claude 次數 `claude.json`：主機 `host/tests/tour/test_tour_api.py`、App `app/test/usage/claude_api_test.dart`。
- 介紹輪詢 `tour-narrations.json`、準備連續失敗時（寫稿、合成或查景點）的 `tour-llm-error.json`：主機 `host/tests/tour/test_tour_api.py`、App `app/test/tour/tour_api_test.dart`。
- 發問 `qa-ask-request.json` 是 App **送出**的內容（發問時打斷了一段介紹）：App `app/test/qa/qa_api_test.dart` 比對送出的就是這份，主機 `host/tests/qa/test_qa_api.py` 確認收得下。
- 還沒聽的故事 `stories.json`：主機 `host/tests/tour/test_tour_api.py`、App `app/test/stories/story_api_test.dart`。
- 講這一帶的故事 `tour-area-narration.json`（`reach_m`：這麼遠以內都能播；講一個地方的是 null）：主機 `host/tests/tour/test_driving.py`、App `app/test/tour/tour_api_test.dart`。
- 位置回報 `tour-location.json` 是 App **送出**的內容（`speed_kmh`：開車時最近兩分鐘的平均時速，不知道就不送）：App `app/test/tour/tour_api_test.dart`、主機 `host/tests/tour/test_tour_api.py`。
- 播完回報 `tour-played.json` 是 App **送出**的內容：App `app/test/tour/tour_api_test.dart` 比對送出的就是這份，主機 `host/tests/tour/test_tour_api.py` 確認收得下。

改了欄位名稱或型別，主機測試會先紅；照新的輸出更新這裡的檔案後，App 測試才會跟著紅，提醒你改 Dart。
