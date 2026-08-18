# 自動管理の仕組み

研究の進捗管理を「台帳 1 ファイル + 自動更新」に集約している。

```
research/portfolio.yml   ← 唯一の手編集ファイル（案件・状態・次のアクション・期限）
        │
        ├─ tools/research.py render → docs/STATUS.md（今週やること／停滞／全案件）
        ├─ GitHub Actions（毎週月曜 8:00 JST）→ 期限・停滞を再判定して STATUS.md を更新・コミット
        └─ Claude ルーティン（毎週月曜 8:00 JST）→ 新着メールを読んで台帳自体を更新
```

## 1. 手元で使うコマンド

```bash
python3 tools/research.py status    # 端末で現況を確認（今週やること・停滞・進行中一覧）
python3 tools/research.py render    # docs/STATUS.md を再生成
python3 tools/research.py check     # 台帳の書式チェック（CI と同じ検証）
python3 tools/research.py status --json   # 他ツール連携用
```

判定ルール:
- **期限切れ / 直近**: `next_action.due` が今日より前、または 7 日以内。
- **停滞**: 進行中なのに `timeline` の最終イベントから `meta.stale_days`（既定 21）日以上動きがない。
- 「進行中」に含まれる状態: 要対応 / 改訂中 / 査読中 / 準備中 / 倫理申請中 / 演題提出済 / 不採択（次を検討）。

## 2. GitHub Actions（依存なしの土台）

`.github/workflows/research-status.yml`

- `research/portfolio.yml` を push したとき → 書式チェック + STATUS.md 再生成。
- 毎週月曜 8:00 JST → 日付が進んだことによる期限・停滞の再判定を反映してコミット。
- 変更がなければ何もコミットしない。

## 3. Claude の週次ルーティン（台帳そのものの更新）

毎週月曜 8:00 JST に新しい Claude セッション（Routine: 「研究ポートフォリオ 週次同期」、
trigger id `trig_01KtCMHBjkrZi8TTntjZpXjS`）が起動し、次の手順を実行する。結果は push 通知とメールで届く。

**制限**: 自動起動したセッションには Gmail などのコネクタが引き継がれない（この環境では Routine に
コネクタを付与できない）。そのため週次の自動実行では **期限・停滞の再判定と報告まで**が行われ、
メールを読んでの台帳更新はスキップされ、その旨が報告に明記される。
メール連携込みの同期をしたいときは、Gmail が使える通常の Claude セッションで `/research-sync` と打つ
（指示の実体は `.claude/commands/research-sync.md`）。所要 1〜2 分。

1. このリポジトリの `claude/research-summary-automation-nt7rth` ブランチを取得する。
2. `research/portfolio.yml` を読み、各案件の `watch.gmail` のキーワードで
   **前回同期日以降**の Gmail を検索する（投稿システムからの通知、共同研究者とのやりとり）。
3. 状況が変わっていれば台帳を更新する。
   - `timeline` に日付付きで 1 行追記する（削除・書き換えはしない）。
   - `status` / `next_action`（内容・期限）を実態に合わせて直す。
   - 新しい投稿・新しい研究が見つかったら新規案件として追加する。
4. `python3 tools/research.py check && python3 tools/research.py render` を実行する。
5. 変更があればコミットして push する。変更がなければ何もしない。
6. 「今週やること」と「変わった点」を 10 行以内で要約して通知する。

### 守ること
- 患者個人を特定できる情報（氏名・ID・生年月日・カルテ番号）は台帳に書かない。症例は「脳梗塞 4 例」のように件数で扱う。
- メールの送受信・投稿システムへのログイン・共同研究者への連絡は**自動ではしない**。提案するだけにとどめる。
- 判断に迷う情報（採否が読み取れない等）は書き換えず、`next_action` に「要確認」と残す。

### 止め方・変え方
- 一時停止 / 再開 / 頻度変更: Claude に「研究の週次ルーティンを止めて（変えて）」と伝える。
  内部的には Routine（scheduled trigger）の update / delete で処理される。
- GitHub Actions だけ止めたい場合は `.github/workflows/research-status.yml` の `schedule:` を削除する。

## 4. 案件を 1 件追加するとき

`research/portfolio.yml` の `projects:` に以下を追記して `python3 tools/research.py render` を実行する。

```yaml
  - id: 短い英数字ID
    title: 英語タイトル
    title_ja: 日本語タイトル
    kind: case_report        # original_article / clinical_study / conference_abstract など
    role: first_author       # co_author / co_investigator
    status: in_preparation
    priority: medium
    venue:
      journal: 投稿先
      ms_id: 原稿番号
    collaborators: [共著者]
    timeline:
      - date: 2026-09-01
        event: 何が起きたか
    next_action:
      what: 次にやること
      owner: me              # journal / organizer など
      due: 2026-09-15
    watch:
      gmail: ["原稿番号", "雑誌名"]
```
