# 使用者偏好

## 開發流程（2026-10-19）

- brainstorming 完成的項目 → 開 GitHub issue（父單）追蹤 → `/grill-me` 拷問到沒有問題、把結論補回 issue 與設計文件 → `/to-tickets` 拆開發子單並設定 GitHub 原生 dependency → `/implement` 依相依順序逐張開發。
- 不再使用 OpenSpec（`opsx:*`）；`openspec/` 只保留 v1 歷史。
- `grill-me`、`to-tickets`、`implement`、`setup-matt-pocock-skills` 設為只能由使用者以 `/指令` 啟動，agent 不能自行呼叫。

## 協作模式（2026-12-25）

- 使用者是投資者，也是目前唯一的使用者：只看最後成果，不逐題回答設計問題。產品、開發、驗收、合併都由 agent 負責，subagent 是工作夥伴。
- 目前目標：使用者自己能穩定在戶外使用。先不做給別人用或收費的版本。
- 用 GitHub issue＋milestone 管版本（沿用 Summer 的格式），開發走 Matt Pocock 的流程；**不搬** Summer 的自動化（poller、bot）。
- `/grill-me` 等指令只有使用者能啟動，所以拷問、拆票、實作由 agent 自己做對應的步驟，不等使用者下指令（取代上面 2026-10-19 的作法）。

## 產品偏好（v2）

- 語音要有人味、像朋友聊天；機器音、念稿感是失敗。
- 語音合成用 M6 上安裝的 VoiceStudio（2026-12-25 告知；2026-12-27 聽過樣本後同意用 OmniVoice，#68）。KittenTTS 2 只當退路。
- 男聲選項用 M1（2026-12-29 聽過 OmniVoice 版的兩段介紹與六句短句，評「效果相當好」）；M2 仍可選，沒有另外評。
- 旅行習慣是「走到哪看到哪」，不依賴事先排好的行程。
- 成本：LLM 只用 Claude Pro 訂閱，用完就停；其他服務必須在免費額度內並設硬上限。
- 想實測 Claude Pro 額度上限，不設每趟用量上限，但要記錄用量。

## Repo

- 本 repo 是公開的：不提交金鑰、主機位址、參考聲音檔與其逐字稿，也不在文件中寫出參考聲音來源人物的姓名。
