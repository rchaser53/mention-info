# mention-info

ローカルのCodexスケジュールから任意の定期タスクを実行し、タスクごとの指示に従って必要な場合だけSlackへ通知するための共通ランナーとCLIです。スケジュールが起動時刻を管理し、作業内容・通知条件はプロジェクト内の`TASK_PROMPT.md`、Slack通知の中継はこのCLIが担当します。GitHub Actionsのcronは使いません。

## 処理の流れ

[シーケンス図](docs/sequence.md)に、Codexスケジュール、Codex、ローカルプロンプト、CLI、Slackの担当とデータの流れを示しています。スケジュールに設定する共通ランナー指示は[CODEX_SCHEDULE.md](CODEX_SCHEDULE.md)、タスク固有の作業内容と通知条件は[TASK_PROMPT.md](TASK_PROMPT.md)で管理します。

## 共通の通知形式

各タスクのプロンプトが通知するかどうかとメンションの要否を決めます。通知する場合は次のJSONをCLIへ渡します:

```json
{
  "notify": true,
  "message": "Slackに投稿する本文",
  "mention": "here"
}
```

`mention`は`none`または`here`です。省略時は`none`です。通知しない場合は`{"notify": false}`を渡します。CLIは`here`の場合に`<!here>`を本文の先頭に付けて投稿します。

通知JSONに任意の`audio_text`を指定すると、CLIは稼働中のVOICEVOX Engineでずんだもん（ノーマル）のWAVを合成し、`artifacts/audio/`へ保存します。EngineのURLは`VOICEVOX_ENGINE_URL`で変更でき、既定値は`http://127.0.0.1:50021`です。音声ファイルと同名の`.txt`ファイルに`VOICEVOX:ずんだもん`のクレジットと読み上げ文を記録します。音声を使うには、通知実行時にVOICEVOX Engineが起動している必要があります。

環境変数を設定してください:

```sh
export SLACK_WEBHOOK_URL="https://hooks.slack.com/services/..."
```

値をプロンプト、リポジトリ、実行ログに書かないでください。

## サプライチェーン攻撃のサンプルタスク

このリポジトリの`TASK_PROMPT.md`は、製作者・メンテナーのアカウントや公開認証情報の侵害などで、既存の正規パッケージが攻撃者に奪取され、悪意あるバージョンが配布された事案だけを調査します。新規の悪意あるパッケージや、乗っ取りを伴わないマルウェア混入などは対象外です。調査結果はLOWからCRITICALまですべて`findings`配列でCLIへ渡します。CLIがHIGH/CRITICALだけを通知し、通知対象がある場合はHIGHだけの投稿でも`here`メンションを付けます。MEDIUM以下のみ・該当なしでも同じ形式を渡し、通知不要の判断はCLIで行います。

## 言語別上位100の参考情報

サプライチェーン調査では各findingに`packages`（`ecosystem`と`name`の配列）を記載すると、言語別上位100ライブラリの一覧に含まれるパッケージだけ、その照合結果がSlack本文に追加されます。一覧外・判定不能は表示せず、該当パッケージがなければ照合欄全体を省略します。8系統×100件の一覧を同梱し、公開依存リポジトリ数を参考指標にしています。全重要度の保存JSONにも結果を添えるには`mention-info-enrich-report`を使います。指標・出典・手動更新・入力形式は[言語別上位100の説明](docs/top-libraries.md)を参照してください。順位は通知条件や重要度には使いません。

## サプライチェーン通知の重複防止

`findings`形式では、Slackへの送信に成功したHIGH／CRITICALの記事をJSONへ記録します。同じ記事URLを次回以降のレポートに含めても、投稿済みの記事はSlack本文・通知件数・音声から除外されます。すべて投稿済みならWebhook設定や外部通信は不要で、正常終了します。LOW／MEDIUMは履歴に登録されないため、未投稿の記事が後でHIGH以上になった場合は通知できます。汎用の`notify`形式はこの履歴を使いません。

履歴の既定保存先は`~/.local/state/mention-info/posted-articles.json`です。絶対パスの`XDG_STATE_HOME`を設定している場合は、その配下の`mention-info/posted-articles.json`になります。作業ディレクトリや一時的なソース展開先が変わっても、同じユーザー・保存先なら履歴を共有します。必要に応じて`MENTION_INFO_HISTORY_PATH`で保存先を指定できます。スケジュールでは、各実行から読み書きできる同じ絶対パスを使ってください。

```sh
export MENTION_INFO_HISTORY_PATH="/absolute/path/to/posted-articles.json"
mention-info-notify < report.json
```

履歴は次の形式で、URLをキーとして保存します。タイトルや重要度が変更されても再投稿しません。URLの`#fragment`は除き、クエリ文字列は記事の識別に必要な場合があるため保持します。別URLで同じ事案を取り上げた記事や、コミットSHAの異なるソースURLは別記事として扱うので、調査結果には可能な限り同じ安定した一次情報URLを使ってください。

```json
{
  "schema_version": 1,
  "articles": {
    "https://example.com/advisory": {
      "url": "https://example.com/advisory",
      "title": "確認済み事案の日本語タイトル",
      "severity": "HIGH",
      "posted_at": "2026-01-01T12:00:00+00:00"
    }
  },
  "pending": {}
}
```

同一レポート内の重複もまとめ、macOS／Linuxのファイルロックで、履歴の読み込みから送信・保存までの同時実行を排他します。履歴は一時ファイルを経由して置換します。壊れた履歴を空として扱わず、保存先に書けない場合も送信前にエラー終了します。履歴と隣の`.lock`ファイルは実行間で保持してください。履歴を削除・変更すると再通知される可能性があります。

送信する直前に対象記事を`pending`へ記録し、Slack送信成功後に`articles`へ移します。音声生成失敗・設定不足・不正なWebhook URLは送信前に終了し、`pending`には登録しません。DNS解決失敗・接続拒否・証明書検証失敗やSlackの4xx応答など、未送信と判断できる失敗では`pending`を解除し、次回に再試行できます。

応答タイムアウト・5xx応答・送信途中のプロセス停止・送信成功後の履歴保存失敗では、送信済みの可能性があるため`pending`を残します。未確定の記事が1件でもあれば、次回のHIGH／CRITICAL通知処理は外部通信せず終了コード2で停止します。重複を防ぐため、単に履歴を削除して再実行しないでください。全プロセスを停止してSlackの投稿と照合し、送信済みなら該当項目を`articles`へ移して`attempted_at`を削除し、確認できた送信日時を`posted_at`へ記録、未送信を確認できた場合だけ`pending`から削除して再実行します。`pending`のない従来形式のJSONも読み込めます。

この方式は、送信直前に停止した未送信の記事も確認待ちにする場合があります。SlackとJSONを同時に確定することはできないため、自動再送による重複を避け、確認が必要な状態を明示します。導入前の投稿は自動では取り込まれず、新しい実装で送信成功した記事から記録します。Webhook URLは履歴に保存しません。

## USD/JPY急変監視のサンプル

[`tasks/usdjpy/TASK_PROMPT.md`](tasks/usdjpy/TASK_PROMPT.md)に、価格の参照時間と急変しきい値を変更できる監視プロンプトを置いています。[`tasks/usdjpy/CODEX_SCHEDULE.md`](tasks/usdjpy/CODEX_SCHEDULE.md)を使い、Codexスケジュールを平日毎正時に設定します。既定の急変しきい値は0.30%で、超えた場合だけ`here`メンション付きSlack通知を出します。

## 日本株カップ・アンド・ハンドル監視

[`tasks/japanese-cup-handle/TASK_PROMPT.md`](tasks/japanese-cup-handle/TASK_PROMPT.md)に、Yahoo!ファイナンスの週足・2年チャートを使った日本株候補スクリーニングを追加しています。1時間ごとに最大100銘柄を順番に処理し、進捗と重複通知抑制情報を`state.json`に保存します。新しい候補が見つかった場合だけSlackに通知します。Codexのローカルスケジュールには[`tasks/japanese-cup-handle/CODEX_SCHEDULE.md`](tasks/japanese-cup-handle/CODEX_SCHEDULE.md)を設定してください。

### 実行

日本株チャート監視を手動で1回実行するには、対象プロジェクトの仮想環境で次を実行します。1時間ごとのローカルスケジュールには[`tasks/japanese-cup-handle/CODEX_SCHEDULE.md`](tasks/japanese-cup-handle/CODEX_SCHEDULE.md)を設定してください。

```sh
mention-info-screen-cup-handle
```

1回あたり最大100銘柄を処理します。カーソルは`tasks/japanese-cup-handle/state.json`に保存されます。このファイルは実行時状態のためGit管理対象外です。候補通知には`SLACK_WEBHOOK_URL`が必要です。

## セットアップ

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
```

Codexのローカルスケジュールで対象プロジェクトを選び、[CODEX_SCHEDULE.md](CODEX_SCHEDULE.md)の共通ランナー指示を設定します。スケジュールの起動時にローカルの`TASK_PROMPT.md`を読み、指示どおりに処理します。別の処理を定期実行する場合は、対象プロジェクトにタスク用`TASK_PROMPT.md`を置き、作業と通知条件を記述します。GitHub Actions workflowは使いません。

スケジュール実行環境から`mention-info-notify`コマンドと`SLACK_WEBHOOK_URL`を利用できるように設定してください。

## 手動実行

汎用形式のJSONを標準入力からCLIに渡します:

```json
{
  "notify": true,
  "message": "定期処理の結果をここに記載します。",
  "mention": "none"
}
```

通知不要の場合は`{"notify": false}`を渡します。

```sh
mention-info-notify < report.json
```

CLIは通知対象があるのに`SLACK_WEBHOOK_URL`が設定されていない場合や、SlackがWebhook要求を拒否した場合にエラー終了します。以前のサプライチェーン専用形式（`findings`配列）も後方互換のため受け付けます。サプライチェーン調査ではこの`findings`形式を使い、全重要度を渡してください。CLIが未投稿のHIGH/CRITICALだけを選択し、通知対象がある投稿には`<!here>`を付けます。MEDIUM/LOWのみ・空配列の場合はWebhook設定なしで正常終了し、通信しません。`audio: true`を指定すると、CLIが通知対象だけから読み上げ文を作って音声を合成します。
