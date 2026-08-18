# urokakomon — 研究ポートフォリオ管理

中村 雄一（順天堂大学 心臓血管外科）の研究・論文・倫理申請・学会演題を 1 か所で管理し、
週次で自動更新するためのリポジトリ。

| 見るもの | ファイル |
| --- | --- |
| 今週やること・停滞案件・全案件の一覧（自動生成） | [docs/STATUS.md](docs/STATUS.md) |
| 研究の全体像と、詰まりやすい所の分析 | [docs/研究総括.md](docs/研究総括.md) |
| 自動化の仕組みと止め方 | [docs/AUTOMATION.md](docs/AUTOMATION.md) |
| 案件台帳（**手で編集するのはここだけ**） | [research/portfolio.yml](research/portfolio.yml) |

```bash
python3 tools/research.py status   # 現況を表示
python3 tools/research.py render   # docs/STATUS.md を再生成
python3 tools/research.py check    # 台帳の書式チェック
```

自動更新は 2 段構え。GitHub Actions と Claude の週次ルーティン（毎週月曜 8:00 JST）が
期限・停滞判定を作り直して報告する。新着メールを読み込んで台帳（portfolio.yml）自体を更新するときは、
Gmail が使えるセッションで `/research-sync` を実行する。詳細は [docs/AUTOMATION.md](docs/AUTOMATION.md)。

> 注意: 患者個人を特定できる情報はこのリポジトリに置かない。症例は件数・匿名化した記述で扱う。
