# Citation Count Viewer

[English version: README.md](README.md)

選択した機械学習・自然言語処理系の国際会議の論文を、被引用数順に閲覧するWebアプリです。
自前でホストして運用できます。

- 各会議の表示ON/OFFを1クリックで切り替え
- 対象期間の開始年・終了年をリストから選択
- 被引用数の昇順・降順を切り替え
- 1ページあたり 10 / 20 / 50 / 100 件を選んでページ送り
- タイトルは arXiv（arXiv IDが無い場合は Semantic Scholar）へリンク

論文データは**あらかじめローカルのSQLiteデータベースに取り込まれている**ため、
閲覧時にSemantic Scholar APIへアクセスすることは一切ありません。
データの更新は管理者だけが実行できる操作です。

---

## 動作要件

- Python 3.12以上
- [`uv`](https://docs.astral.sh/uv/)

Node.jsもビルド工程も不要です。フロントエンドはAPIが配信する素のHTML/CSS/JSです。

> **補足:** `uv` を `~/.local/bin` にインストールした場合、非対話シェルでは
> そのディレクトリが `PATH` に含まれていないことがあります。`PATH` に追加するか、
> `~/.local/bin/uv` と絶対パスで実行してください。

## セットアップ

```bash
uv sync
```

## 初回のデータ投入

データベースは空の状態で配布されます（gitignore対象）。管理者が一度だけ投入してください。

```bash
uv run cvadmin init
uv run cvadmin refresh
```

全体の更新は 6会議 × 10年 = 60パーティションを対象とし、APIキー無しのSemantic Scholar API
に対しておよそ **10〜25分** かかります。任意の一部だけを独立して再実行できるため、
途中で中断しても再開可能です（後述）。

## アプリの起動

```bash
uv run uvicorn citation_viewer.api:app --host 127.0.0.1 --port 8000
```

起動後 <http://127.0.0.1:8000> を開きます。

現在の絞り込み状態はURLのクエリ文字列に保持されるため、任意の表示状態をブックマークしたり
共有したりでき、ブラウザの「戻る」も期待どおりに動作します。

---

## 管理者向け

データの更新には、**データベースファイルに書き込み権限を持つユーザーとしてホストの
シェルにアクセスできること**が必要です。これは運用上の取り決めではなく、構造として
保証されています。

- Webアプリケーションは**書き込みを行うルートを一切公開していません**。全エンドポイントが `GET` です。
- Webアプリケーションは SQLite を**読み取り専用URI**（`file:…?mode=ro`）で開くため、
  想定外の経路で到達されたとしても論文データを変更できません。
- 変更処理はすべて、独立したコンソールスクリプトである `cvadmin` CLI に置かれています。

より厳格に運用する場合は、`data/papers.db` を所有する管理者ユーザーで `cvadmin` を実行し、
uvicorn は同ファイルに読み取り権限のみを持つサービスアカウントで動かしてください。

### CLI

```bash
uv run cvadmin init                                     # スキーマを作成
uv run cvadmin refresh                                  # 全会議・全年を更新
uv run cvadmin refresh --venue neurips --venue icml     # 指定した会議のみ（繰り返し指定可）
uv run cvadmin refresh --year-from 2025 --year-to 2026  # 指定した年のみ
uv run cvadmin status                                   # 会議×年ごとの格納状況を表示
uv run cvadmin refresh -v                               # 詳細ログ（リクエスト単位）
```

更新は `(会議, 年)` のパーティション単位で、1つのトランザクション内に置き換えます。
そのため実行を中断しても安全に再実行でき、Semantic Scholar側で分類が変わった論文が
古い行として残り続けることもありません。

**更新後にWebサーバーを再起動する必要はありません。** 読み取り専用接続は次回のクエリで
コミット済みのパーティションを参照するため、アプリを稼働させたまま更新できます。
（トグルボタンに表示される会議ごとの件数はページ読み込み時に取得されるので、
開いたままのタブでは再読み込み後に新しい件数が反映されます。）

被引用数を最新に保つには、通常は直近の年を定期的に再取得するだけで十分です。

```bash
uv run cvadmin refresh --year-from 2024 --year-to 2026
```

### Semantic Scholar APIキー（任意）

bulkエンドポイントはAPIキー無しでも動作しますが、未認証の枠は共有されており
HTTP 429（レート制限）が頻繁に返ります。取り込み処理は指数バックオフで再試行し、
`Retry-After` ヘッダーも尊重します。APIキーがある場合は設定すると更新が大幅に速くなります。

```bash
S2_API_KEY=取得したキー uv run cvadmin refresh
```

---

## 拡張方法

**設定可能な項目はすべて [`config/venues.toml`](config/venues.toml) にまとまっています。**
APIもフロントエンドも会議名や年をハードコードしていません。フロントエンドは
ページ読み込み時に `/api/meta` から各コントロールを組み立てます。

### 会議を追加する

ブロックを追記して更新を実行するだけです。

```toml
[[venue]]
key      = "aistats"        # 内部ID。データベースに格納される
label    = "AISTATS"        # UIのボタンに表示される文字列
s2_query = "AISTATS"        # Semantic Scholar の ?venue= に渡す値
```

```bash
uv run cvadmin refresh --venue aistats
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
```

### 1ページあたりの件数の選択肢を変える

[`src/citation_viewer/config.py`](src/citation_viewer/config.py) の `PAGE_SIZES` を編集します。
APIはこの集合に無い値を拒否するため、手で細工したリクエストで
無制限の件数を要求することはできません。

---

## データに関する注意

- 件数は **Semantic Scholar 独自の会議分類**に従っており、その会議の採択論文リストよりも
  広い範囲を含みます。プレプリントや周辺のトラックが含まれることがあります。例えば
  NAACL は2020年に開催実績が無いにもかかわらず約97件が計上されています。
- **直近の年はデータが少なく、かつ会議ごとの差が非常に大きくなります。** Semantic Scholar が
  会議を収録するのは開催からかなり後になるため、当該年は徐々に埋まっていきますが、
  その速度は会議によって大きく異なります。2026年8月時点のスナップショットでは、
  ACL 2026 が3,612件だったのに対し、NeurIPS 73件、ICLR 22件、ICML 17件、EMNLP 20件、
  NAACL 7件でした。このACLのレコード群は DBLP・DOI・arXiv の識別子と S2 の正規ACL会議IDを
  持つ一方、ACL Anthology のIDは持ちません。6会議はすべて同一のコードで取得しているため、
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
  admin.py                    # cvadmin CLI（唯一の書き込み経路）
  api.py                      # FastAPI アプリ（読み取り専用）
  static/                     # フロントエンド（ビルド不要）
data/papers.db                # cvadmin が作成。gitignore対象
tests/                        # pytest のテスト群。ネットワーク接続は不要
```

## テスト

```bash
uv run pytest
```

テストは完全にオフラインで実行されます。Semantic Scholar の応答は
`httpx.MockTransport` で模擬しています。

## API

| エンドポイント | 用途 |
|---|---|
| `GET /api/meta` | 会議一覧、対象年の範囲、ページサイズ、最終更新日時 |
| `GET /api/papers` | `venues`, `year_from`, `year_to`, `order`, `page`, `page_size` |
| `GET /healthz` | データベースが読み込まれているか |

```bash
curl "http://127.0.0.1:8000/api/papers?venues=neurips,iclr&year_from=2020&year_to=2022&order=desc&page=1&page_size=10"
```

## クレジット

論文のメタデータおよび被引用数は
[Semantic Scholar Academic Graph API](https://www.semanticscholar.org/product/api)
から取得しています。
