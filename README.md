# aegis-lib-dmdss (Python 版)

DMDSS (Project DM-D.S.S / dmdata.jp) 経路の取り込みライブラリの
Python 版。Node 版 `aegis-lib-dmdss` の移植で、外部の開発者が
自分のプログラムへ解析処理を組み込めるよう、両言語で同じ挙動を
提供する (二言語方針は `https://github.com/aegis-app/aegis-lib-core/blob/main/SPLIT-PLAN.md` 参照)。

- 変換 (`convert`): DMDATA API v2 の WebSocket `data` メッセージ
  (gzip + base64 が基本形) をデコードし、気象庁防災情報XML電文を
  EEW (VXSE43 / VXSE45)・地震 (VXSE51 / 52 / 53 / 62)・津波
  (VTSE41)・津波観測 (VTSE51 / 52) の下書きへ変換する。地震電文は
  `DmdssQuakeAccumulator` が同一 EventID で蓄積し、震度速報→
  震源→震源・震度の順に届く電文を1件へ統合する (VXSE62 の長周期
  地震動観測情報も統合先の `lg` へ入る)。同一視キーは P2P 経路と
  一致。訓練・試験電文は取り込まず、無ドラフトの理由は
  `dmdss_telegram_status` で切り分けられる (判断記録 37)
- WebSocket (`ws`): `DmdssMessageHandler` が受信メッセージの
  解釈・変換・無ドラフトのログ切り分けと、ping への pong 応答
  (send コールバック経由) を担う。接続そのもの (再接続・死活
  監視) は Node 版と違い組み込み側の責務とし、変換規則とログの
  切り分け (訓練・試験は INFO、形式異常は WARN) は同一にして
  いる。接続前の Socket Start は `start_socket(api_key)` が担う
  (API キーは引数で受け取り、本パッケージには保存しない)
- 電文共通部 (`telegram`): Control / Head / Body への分解
  (`parse_telegram_parts`)。正は aegis-lib-jma-xml へ置く計画の
  ため、本パッケージ内の複製として保持している (Node 版と同じ)
- 型 (`types`): 津波の形 (`TsunamiEvent` / `TsunamiDraft` /
  `TsunamiObservation`) は本パッケージが正。地震の形は
  aegis-lib-foreign、EEW の形は aegis-lib-wolfx が正のため参照
  する (dataclass。属性は snake_case、`to_dict()` が Node 版と
  同一の camelCase 辞書を返す)

依存: `aegis-lib-core` (Python 版。数値解釈・同一視キー規則・
汎用 XML パーサ)、`aegis-lib-wolfx` (Python 版。震度階級表・
P2P 時刻表記・EEW の型)、`aegis-lib-foreign` (Python 版。地震の
型)、Python 標準ライブラリのみ (Python 3.11+)

📌 Node 版との表現差 (再現しないもの):
- WebSocket の接続管理 (再接続・死活監視) は持たない
  (メッセージ処理のみ。上記のとおり)
- 地震の下書きの地点 (points) は、同震度内の並び順が Node 版
  (ICU の日本語照合) と食い違う場合がある (Python 版は
  コードポイント順)。都道府県別 (prefScales) は47都道府県の
  閉じた集合のため、Node 実測の照合順を表として埋め込み
  完全一致させている
- 時刻解釈は ISO 8601 のみ (Node 版の Date が解釈する緩い
  形式や月末の繰り越しは再現しない)。実電文の時刻はすべて
  ISO 8601 (JST オフセット付き) のため影響しない

## 使い方 (Python)

変換だけを使う場合 (取得は自前で行う組み込み):

```python
from aegis_lib_dmdss import parse_dmdss_eew

draft = parse_dmdss_eew(open("vxse45.xml", encoding="utf-8").read(), "VXSE45")
if draft is not None:
    print(draft.hypocenter, draft.est_scale, draft.is_warn)
```

WebSocket のメッセージ処理を使う場合 (接続は自前):

```python
from aegis_lib_dmdss import DmdssMessageHandler, start_socket

url = start_socket(api_key)  # チケット発行 (1回限り・有効期限5分)
handler = DmdssMessageHandler(
    on_draft=lambda draft: print(draft.kind, draft.key),
    send=ws.send,  # ping への pong 応答に使う
)
# 受信のたびに handler.handle_message(raw_text) を呼ぶ
```

## テスト

```sh
python -m unittest discover -s tests   # 31件 (鏡像14 + WS 7 + 契約10)
```

契約テストの期待値 (tests/fixtures/expected/) は Node 版の
再生成手順: Node 版リポジトリで `npm run build` し、
dist の変換器を各フィクスチャへ通して戻り値を JSON 化する。
