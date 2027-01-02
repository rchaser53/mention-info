# 言語別の上位100ライブラリとの照合

調査対象のパッケージが、言語ごとの利用規模上位100件に入るかを参考情報として添えます。順位による重要度の変更や通知対象の追加は行いません。

## 初期一覧と指標

一覧は[`src/mention_info/data/top_libraries.json`](../src/mention_info/data/top_libraries.json)に保存しています。8系統それぞれ100件、合計800件です。JavaScriptとTypeScriptは同じnpmレジストリを利用するため1系統にまとめています。JavaやC#なども言語全体ではなく代表レジストリの単位です。JVMの他言語や.NETの他言語からの利用も含みます。

| 表示する言語 | ecosystem | 対象レジストリ |
| --- | --- | --- |
| JavaScript/TypeScript | npm | npmjs.org |
| Python | PyPI | pypi.org |
| Java | Maven | repo1.maven.org |
| C# | NuGet | nuget.org |
| Go | Go | proxy.golang.org |
| Rust | crates.io | crates.io |
| PHP | Packagist | packagist.org |
| Ruby | RubyGems | rubygems.org |

8系統で指標を揃えるため、[ecosyste.ms Packages](https://packages.ecosyste.ms/)が収集した`dependent_repos_count`（依存リポジトリ数）の降順を使っています。ダウンロード数を提供しないレジストリもあるため、ダウンロード数順の一覧ではありません。テスト・ビルド用ライブラリも除外しません。

この数値は収集範囲内の公開リポジトリでの採用規模の代理指標です。利用率の百分率、利用者数、非公開リポジトリを含む世界全体の順位、直近のダウンロード数ではありません。言語間で数値を比較しません。間接依存・開発用途や収集の偏りにも影響されるため、攻撃の実被害や実行数の根拠には使いません。

`snapshot_at`は一覧を取得した日時です。提供元の全件の集計基準日時は揃っているとは限りません。同数の場合は取得時のAPI掲載順で1～100位を固定します。境界の同数項目をすべて収録するものではありません。

## 手動更新

リポジトリのルートで必要なタイミングにだけ実行します。自動更新のスケジュールや通知中のネットワーク取得はありません。

```sh
python3 scripts/update_top_libraries.py
PYTHONPATH=src python3 -m unittest discover -s tests
git diff -- src/mention_info/data/top_libraries.json
```

APIの出典URL、取得日時、順位、パッケージ名、指標値をJSONに保存します。すべての言語で100件・重複なし・指標値降順を確認してから、一時ファイルを経由して一覧を置換します。一部でも取得・検証に失敗すれば既存の一覧は保持します。変更内容を確認してコミットしてください。ファイルを直接編集する場合もこのスキーマと検証条件を維持します。

取得元データは[ecosyste.ms Packages](https://github.com/ecosyste-ms/packages#license)によるもので、[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/)です。このリポジトリの一覧も同ライセンスで、元データを順位・名前・採用数に絞り、言語表示と順位を追加したものです。取得時点のデータを示すもので、提供元による本ツールの推奨を意味しません。

## 調査結果の入力

各findingに、一次情報で確認したパッケージの`ecosystem`と`name`を追加します。同一事案で複数パッケージが影響を受けた場合は全件を列挙します。バージョンは`name`に含めません。Mavenは`groupId:artifactId`、Goはモジュールパス、npmはスコープ込みの名前を指定します。タイトルや要約から推測して照合しません。

```json
{
  "findings": [
    {
      "title": "事案の日本語タイトル",
      "severity": "MEDIUM",
      "url": "https://example.com/advisory",
      "summary": "調査で確認した内容・影響・重要度の根拠",
      "packages": [
        {"ecosystem": "PyPI", "name": "requests"},
        {"ecosystem": "npm", "name": "@example/client"}
      ]
    }
  ]
}
```

上記は形式の説明用で、実際の侵害事案ではありません。

全重要度の生レポートを一時出力先で付加情報付きJSONへ変換し、成功時だけ最終ファイルへ移します。`mention-info-enrich-report`はSlackや音声合成を呼びません。

```sh
mention-info-enrich-report < work/report.raw.json > outputs/report.json.tmp &&
  mv outputs/report.json.tmp outputs/report.json &&
  mention-info-notify < outputs/report.json
```

標準出力はJSONだけ、エラーは標準エラーへ出ます。変換では元の追加フィールドと全重要度の事案を保持します。通知CLIでも同じ同梱一覧から照合を再計算するので、入力に書かれた順位や該当フラグを信用しません。一覧はPythonのwheelに含まれ、インストール先・実行ディレクトリを変えても同じ一覧を使います。更新した一覧を通知環境へ反映するにはパッケージを再インストールしてください。

## 判定の読み方

各findingに`library_popularity`を付けます。

- `top100`: 少なくとも1パッケージが同じエコシステムの一覧内。`results`に順位、指標値、言語、取得日時、出典URLを記録します。
- `outside_top100`: 全パッケージが対象8系統で、すべて一覧外。101位以下の正確な順位や「利用者が少ない」という意味ではありません。
- `unknown`: パッケージ情報なし、対象外のエコシステム、または一覧外と対象外が混在。未確認を「一覧外」と断定しません。

`results`には各パッケージの個別判定が入り、上位100内と対象外の混在でも対象外項目を残します。照合はエコシステムと完全な名前の組み合わせで行います。PyPIの大文字小文字・連続する`-_.`、NuGetの大文字小文字、Rustの大文字小文字・`-_`、Packagistの大文字小文字だけを同一名として扱います。GoやMavenの大文字小文字、npmスコープは保持します。部分一致・類似名・タイポスクワットは一致とみなしません。

Slack本文の照合欄には、`top100`のパッケージだけを表示します。複数パッケージが混在していても`outside_top100`と`unknown`は表示せず、`top100`がなければ照合欄全体を省略します。保存JSONには全パッケージの判定を引き続き記録します。

従来の`packages`がないレポートも使えますが、判定は`unknown`になります。対応している言語でも、パッケージ名とエコシステムを確認できなければ空配列にします。壊れた一覧や不正なパッケージ入力はエラーとし、誤った一覧外判定を付けて通知しません。

正規化の参考仕様：[Pythonの名前正規化](https://packaging.python.org/en/latest/specifications/name-normalization/)、[NuGetの完全一致検索](https://learn.microsoft.com/en-us/nuget/consume-packages/finding-and-choosing-packages#search-syntax)、[crates.ioの名前衝突制限](https://doc.rust-lang.org/stable/cargo/reference/registry-index.html#name-restrictions)。

通知対象のHIGH／CRITICALで上位100に該当する場合だけ、Slack本文にも判定を表示します。MEDIUM／LOWの照合結果は保存JSONに保持し、通知本文・件数・音声には含めません。音声はこれまでどおり通知対象のタイトルとsummaryを読み上げ、順位・出典はJSONとSlackで参照します。汎用`notify`形式の動作は変えません。
