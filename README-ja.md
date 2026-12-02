# Citation Count Viewer

[English version: README.md](README.md)

選択した機械学習・自然言語処理系の国際会議の論文を、被引用数順に閲覧するWebアプリです。
静的サイトとして GitHub Pages で公開します。

- 各会議の表示ON/OFFを1クリックで切り替え
- 対象期間の開始年・終了年をリストから選択
- 被引用数の昇順・降順を切り替え
- 1ページあたり 10 / 20 / 50 / 100 件を選んでページ送り
- タイトルは arXiv（arXiv IDが無い場合は Semantic Scholar）へリンク

論文データは**あらかじめローカルのSQLiteデータベースに取り込み**、それを**静的なJSONとして
書き出した**ものをサイトが読み込みます。そのため閲覧時にSemantic Scholar APIへアクセスする
ことは一切なく、サーバーも不要です（絞り込み・並べ替え・ページ送りはブラウザ側で行います）。
データの更新は管理者だけが実行できる操作です。

```
Semantic Scholar ──cvadmin refresh──▶ data/papers.db ──cvadmin export──▶ site/data/*.json
                                       （ローカル、gitignore対象）          （commitする）
                                                                               │ git push
                                                                               ▼
                                                     GitHub Actions ──▶ GitHub Pages
```

---

## 動作要件

- Python 3.12以上
- [`uv`](https://docs.astral.sh/uv/)

ビルド工程は不要です。フロントエンドは [`site/`](site/) にある素のHTML/CSS/JSです。
（Node.js は任意です。インストールされていれば、テストでブラウザ側のクエリ処理も検証します。）

> **補足:** `uv` を `~/.local/bin` にインストールした場合、非対話シェルでは
> そのディレクトリが `PATH` に含まれていないことがあります。`PATH` に追加するか、
> `~/.local/bin/uv` と絶対パスで実行してください。

## セットアップ

```bash
uv sync
```

## 初回のデータ投入

データベースは空の状態で配布されます（gitignore対象）。管理者が一度だけ投入し、
サイト用に書き出してください。

```bash
uv run cvadmin init
uv run cvadmin refresh
uv run cvadmin export
```

全体の更新は 6会議 × 10年 = 60パーティションを対象とし、APIキー無しのSemantic Scholar API
に対しておよそ **10〜25分** かかります。任意の一部だけを独立して再実行できるため、
途中で中断しても再開可能です（後述）。

## ローカルでの確認

```bash
uv run python -m http.server 8000 --directory site
```

起動後 <http://127.0.0.1:8000> を開きます。（`site/index.html` を `file://` で直接開くと
動作しません。ブラウザがデータファイルの `fetch()` をブロックするためです。）

現在の絞り込み状態はURLのクエリ文字列に保持されるため、任意の表示状態をブックマークしたり
共有したりでき、ブラウザの「戻る」も期待どおりに動作します。

---

## GitHub Pages での公開

[`.github/workflows/pages.yml`](.github/workflows/pages.yml) が、`main` への push で
`site/` 配下に変更があったときに `site/` フォルダを公開します。ビルドは行わず、
`site/data/meta.json` に記載されたファイルがすべてcommitされていることを確認してから、
フォルダをそのままアップロードします。

GitHub 側で一度だけ必要な設定:

1. **Settings → Pages → Build and deployment → Source** で **GitHub Actions** を選択します。
2. `main` に push します（または **Actions** タブからワークフローを手動実行します）。

公開URLは `https://<ユーザー名>.github.io/<リポジトリ名>/` です。サイト内のパスはすべて
相対パスなので、このサブパス配下でも、独自ドメインのルートでも動作します。

> 無料プランの GitHub Pages は公開リポジトリが必要です。また公開すると、サイトの動作に
> 必要な論文タイトルと被引用数の書き出しデータは誰でもダウンロードできる状態になります。
> この再配布はクレジット表記を条件にデータのライセンスで認められています
> （[データのライセンスとクレジット](#データのライセンスとクレジット)を参照）。

---

## 管理者向け

公開データの更新には、**ローカルのデータベースとリポジトリへのpush権限**が必要です。
公開サイトは静的ファイルのみで、サーバーも認証情報も書き込み処理も持たないため、
閲覧者がデータを変更することはできません。

- 変更処理はすべて `cvadmin` CLI にあります。`refresh` がローカルのデータベースに書き込み、
  `export` と `status` は**読み取り専用URI**（`file:…?mode=ro`）で開きます。
- サイトの表示内容が変わるのは、書き出した `site/data/` を `main` に push したときだけです。

### CLI

```bash
uv run cvadmin init                                     # スキーマを作成
uv run cvadmin refresh                                  # 全会議・全年を更新
uv run cvadmin refresh --venue neurips --venue icml     # 指定した会議のみ（繰り返し指定可）
uv run cvadmin refresh --year-from 2025 --year-to 2026  # 指定した年のみ
uv run cvadmin status                                   # 会議×年ごとの格納状況を表示
uv run cvadmin refresh -v                               # 詳細ログ（リクエスト単位）
uv run cvadmin export                                   # サイト用に site/data/ を書き出す
```

更新は `(会議, 年)` のパーティション単位で、1つのトランザクション内に置き換えます。
そのため実行を中断しても安全に再実行でき、Semantic Scholar側で分類が変わった論文が
古い行として残り続けることもありません。

再試行を使い切っても HTTP 429 で失敗したパーティションは、実行の最後に60秒待ってから
もう一度だけ取得し直します（レート制限は集中して発生するため）。それでも失敗したものは
最後に一覧表示され、以前のデータが残ります。`--venue`・`--year-from`・`--year-to` で
個別に再実行でき、状況は `cvadmin status` で確認できます。

### 公開データの更新手順

被引用数を最新に保つには、通常は直近の年を定期的に再取得し、書き出して push するだけで
十分です。

```bash
uv run --env-file .env cvadmin refresh --year-from 2024 --year-to 2026
uv run cvadmin export
git add site/data
git commit -m "Refresh paper data"
git push
```

`export` は毎回 `site/data/` 全体を書き出します（ディレクトリ単位で置き換えるため、
不要になったファイルは消えます）。ただし出力は決定的で、行は論文ID順・1行1件なので、
commit の差分は被引用数が実際に変わった行だけになります。設定上の `(会議, 年)` のうち
一度も取り込まれていないものがあれば警告を表示します。

（APIキーが無い場合は `--env-file .env` を外してください。その場合はレート制限で失敗する
パーティションが大幅に増えます。）このように一部の年だけを更新すると古い年は以前の値のまま
なので、サイトのフッターには最終実行日時ではなく、表示中の被引用数を取得した日付の範囲を
表示します。

閲覧者には次回のページ読み込みで新しいデータが表示されます。`meta.json` は毎回再検証され、
パーティションのファイルは書き出しのバージョンをURLに付けて取得するため、古い書き出しの
キャッシュと新しいデータが混ざることはありません。

### Semantic Scholar APIキー（任意）

bulkエンドポイントはAPIキー無しでも動作しますが、未認証の枠は共有されており
HTTP 429（レート制限）が頻繁に返ります。取り込み処理は指数バックオフで再試行し、
`Retry-After` ヘッダーも尊重します。APIキーがある場合は設定すると、更新が大幅に速く、確実になります。プロジェクト直下の `.env`
ファイルに記述してください（gitignore対象のため、commitや公開はされません）。

```
S2_API_KEY=取得したキー
```

実行時は uv の `--env-file` で読み込みます。

```bash
uv run --env-file .env cvadmin refresh
```

キーを `config/venues.toml` やコードに書かないでください。どちらも公開リポジトリにcommitされます。

APIキーのレート制限は**全エンドポイント合計で毎秒1リクエスト**です。取り込み処理は、
ページ間・パーティション間・再試行前のいずれでも、直前のリクエストの完了から1.5秒待ってから
次のリクエストを送ります（サーバーが `Retry-After: 0` を返した場合も同様です）。そのため
更新処理単体でこの制限を超えることはありません。ただし制限はキー単位で共有されるため、
更新を2つ同時に実行したり、実行中に同じキーを他の用途で使ったりしないでください。

---

## 拡張方法

**設定可能な項目はすべて [`config/venues.toml`](config/venues.toml) にまとまっています。**
書き出し処理もフロントエンドも会議名や年をハードコードしていません。フロントエンドは
ページ読み込み時に `site/data/meta.json` から各コントロールを組み立てます。
以下のいずれを変更した後も、`cvadmin export` を実行して push してください。

### 会議を追加する

ブロックを追記して更新を実行するだけです。

```toml
[[venue]]
key      = "aistats"        # 内部ID。英数字・'-'・'_' のみ
label    = "AISTATS"        # UIのボタンに表示される文字列
s2_query = "AISTATS"        # Semantic Scholar の ?venue= に渡す値
```

```bash
uv run cvadmin refresh --venue aistats
uv run cvadmin export
```

`s2_venue_ids` は任意です。Semantic Scholar の `?venue=` によるマッチングは曖昧なため、
その会議の `publicationVenue.id` を指定しておくと、名前の似た無関係な会議が
データに混入しないことを保証できます。IDは次のように一度APIを叩けば分かります。

```bash
curl -s "https://api.semanticscholar.org/graph/v1/paper/search/bulk?venue=AISTATS&year=2024&fields=publicationVenue&limit=5"
```

同梱の6会議分のIDは、すでに設定ファイルに記載済みです。

### 対象年を増やす

範囲を広げて、増えた年だけを更新します。

```toml
[years]
min = 2017
max = 2027
```

```bash
uv run cvadmin refresh --year-from 2027 --year-to 2027
uv run cvadmin export
```

### 1ページあたりの件数の選択肢を変える

[`src/citation_viewer/config.py`](src/citation_viewer/config.py) の `PAGE_SIZES` を編集します。
この値は書き出し時に `meta.json` に含まれます。共有URLにそれ以外の件数が指定されていた場合は
既定値で表示します。

---

## データに関する注意

- 件数は **Semantic Scholar 独自の会議分類**に従っており、その会議の採択論文リストよりも
  広い範囲を含みます。プレプリントや周辺のトラックが含まれることがあります。例えば
  NAACL は2020年に開催実績が無いにもかかわらず約97件が計上されています。
- **直近の年はデータが少なく、かつ会議ごとの差が非常に大きくなります。** Semantic Scholar が
  会議を収録するのは開催からかなり後になるため、当該年は徐々に埋まっていきますが、
  その速度は会議によって大きく異なります。2026年12月時点のスナップショットでは、2026年の
  件数は ACL 3,723件、ICLR 2,683件、EMNLP 2,328件である一方、NeurIPS 97件、ICML 23件
  （7月開催）、NAACL 7件にとどまっています。（2026年8月時点では、ACL 2026 がすでに3,612件
  あったのに対し、ICLR は22件でした。）6会議はすべて同一のコードで取得しているため、
  この偏りは本ツール側ではなく S2 の収録状況に起因します。当該年については定期的に
  `cvadmin refresh` を再実行してください。
- 被引用数は最終更新時点のスナップショットであり、リアルタイムの値ではありません。

## ディレクトリ構成

```
config/venues.toml            # 会議一覧と対象年 -- 拡張の起点
src/citation_viewer/
  config.py                   # venues.toml の読み込みと検証
  db.py                       # スキーマ、読み取り専用/読み書き接続、クエリ
  ingest.py                   # Semantic Scholar からの一括取得、ページング、429バックオフ
  export.py                   # データベースから site/data/（静的JSON）を書き出す
  admin.py                    # cvadmin CLI（唯一の書き込み経路）
site/                         # 公開する静的サイト（ビルド不要）
  index.html, style.css
  app.js                      # UI: コントロール、URL状態、パーティションの読み込み
  query.js                    # 絞り込み・並べ替え・ページ送り（DOM非依存、Nodeでテスト）
  data/                       # `cvadmin export` が生成。commitする
.github/workflows/pages.yml   # site/ を GitHub Pages にデプロイ
data/papers.db                # cvadmin が作成。gitignore対象
tests/                        # pytest のテスト群。ネットワーク接続は不要
```

## テスト

```bash
uv run pytest
```

テストは完全にオフラインで実行されます。Semantic Scholar の応答は
`httpx.MockTransport` で模擬しています。`tests/test_query_js.py` は実際の書き出し結果に対して
`site/query.js` を Node.js で実行します。`node` が `PATH` に無い場合はスキップされます。

## データファイル

`cvadmin export` は `site/data/` 以下に次のファイルを書き出します。

| ファイル | 内容 |
|---|---|
| `meta.json` | 会議一覧（論文数付き）、対象年の範囲、ページサイズ、最終更新日時、`fetched_range`（表示中のパーティションの最古・最新の取得日時）、書き出しの `version`、データの `source` とライセンス、空でない各 `(会議, 年)` パーティションの論文数 |
| `papers/<会議>/<年>.json` | `{"venue", "year", "papers": [[タイトル, 被引用数, ref], ...]}` |

`ref` はタイトルのリンク先を短縮した形式で、`arXiv:<id>` なら `https://arxiv.org/abs/<id>`、
`https://` で始まる場合はそのURL、それ以外は Semantic Scholar の論文IDです。
ブラウザは現在の絞り込み条件に必要なパーティションだけを読み込みます。

## データのライセンスとクレジット

論文のメタデータおよび被引用数は
[Semantic Scholar Academic Graph API](https://www.semanticscholar.org/product/api)
から取得しており、その利用には
[Semantic Scholar API License Agreement](https://www.semanticscholar.org/product/api/license)
が適用されます。同契約はデータそのものについては各データに付随するライセンスに委ねており、
Semantic Scholar の `papers` コレクション（タイトル・年・会議・被引用数・ID）は
[ODC-BY 1.0](https://opendatacommons.org/licenses/by/1.0/) で提供されています。
ODC-BY はクレジット表記を条件に再配布を認めているため、本プロジェクトでは次のようにしています。

- サイトのフッターに Semantic Scholar のクレジット（API契約が求める表記）と ODC-BY ライセンスを
  明記しています。
- `site/data/meta.json` の `source` フィールドにも同じ表記を含めており、書き出したデータが
  どこへ複製されてもライセンス表記が保たれます（ODC-BY §4.2）。
- データセットのREADMEが製品・再配布時に求めているとおり、次の論文を引用してください。

  > Kinney et al. (2023). *The Semantic Scholar Open Data Platform.*
  > [arXiv:2301.10140](https://arxiv.org/abs/2301.10140)

本プロジェクト自体のコードは、このデータのライセンスとは別物です。Semantic Scholar のロゴは
AI2 のブランドガイドラインに従う必要があるため使用していません。
