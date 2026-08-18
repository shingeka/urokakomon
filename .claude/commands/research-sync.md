---
description: 研究台帳（research/portfolio.yml）を新着メールから更新し、STATUS.md を再生成する
---

研究ポートフォリオを同期してください。

1. `research/portfolio.yml` を読む（`meta.updated` が前回の同期日）。
2. 各案件の `watch.gmail` のキーワードで、前回同期日以降の Gmail を検索する。
   投稿システムからの通知（Editorial Manager / msubmit など）と、共同研究者とのやりとりの両方を見る。
3. 変化があった案件だけ台帳を更新する。
   - `timeline` に `- date: YYYY-MM-DD` / `event:` を追記する（既存行は消さない・書き換えない）。
   - `status`、`next_action.what`、`next_action.due` を実態に合わせて直す。
   - 台帳にない新しい投稿・研究・演題を見つけたら、同じ形式で新規案件として追加する。
   - `meta.updated` を今日の日付にする。
4. `python3 tools/research.py check && python3 tools/research.py render` を実行する。
5. 変更があれば `claude/research-summary-automation-nt7rth` ブランチにコミットして push する。
   変更がなければ何もコミットしない。
6. 「今週やること」と「前回から変わった点」を 10 行以内で報告する。

守ること:
- 患者個人を特定できる情報は書かない（症例は件数・匿名化した記述で扱う）。
- メール送信・投稿システムの操作・共同研究者への連絡は行わない。必要なら提案にとどめる。
- 採否などが読み取れない場合は推測で書き換えず、`next_action` に「要確認」と残す。
