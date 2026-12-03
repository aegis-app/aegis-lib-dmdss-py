"""DMDSS (Project DM-D.S.S) WebSocket のメッセージ処理 (Python 版)。

Node 版 aegis-lib-dmdss の ws.ts (DmdssWsClient) のうち、Socket
Start と、メッセージの解釈・変換・無ドラフトのログ切り分けを
移植したもの。Python 版では WebSocket 接続そのもの (再接続・
死活監視を含む) は組み込み側の責務とし、本モジュールは
「1メッセージを受けて下書きを取り出す」処理 (DmdssMessageHandler)
と、接続前に必要な Socket Start (start_socket) だけを担う
(変換規則は Node 版と同一)。

📌 接続手順 (公式 API リファレンス / WebSocket v2 ドキュメント):
1. start_socket でチケットを発行する (POST
   https://api.dmdata.jp/v2/socket、認証は Authorization:
   Basic base64("<APIキー>:")。チケットは1回限り・有効期限5分で、
   接続は1本だけ)。API キーは引数で受け取り、本モジュールには
   保存しない
2. 応答の websocket.url へサブプロトコル "dmdata.v2" で接続する
   (接続は組み込み側の責務)
3. サーバーから {"type":"ping","pingId":...} が届いたら、同じ
   pingId で {"type":"pong",...} を返す (120秒以内に返さないと
   切断される)。ハンドラは send コールバック経由で返す
4. 電文は {"type":"data", ...} で届く。body のデコードは変換器側
"""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request
from typing import Callable

from .convert import (
    DMDSS_TELEGRAM_TYPES,
    DmdssQuakeAccumulator,
    decode_dmdss_body,
    dmdss_telegram_status,
    parse_dmdss_eew,
    parse_dmdss_tsunami,
    parse_dmdss_tsunami_observation,
)
from .types import DmdssDraft

# 🎫 Socket Start のエンドポイント
DMDSS_SOCKET_START_URL = "https://api.dmdata.jp/v2/socket"
# 📌 購読区分の組み込み既定: 緊急地震速報 (予報)・緊急地震速報 (警報)
# ・地震津波情報。区分名は DMDATA API v2 公式ドキュメントの分類一覧
# による (判断記録 13)
DMDSS_CLASSIFICATIONS = ["eew.forecast", "eew.warning", "telegram.earthquake"]
# 🏷️ Socket Start で名乗るアプリケーション名
DMDSS_APP_NAME = "Aegis Alert Service"


class DmdssSocketStartError(Exception):
    """Socket Start の失敗。"""


def start_socket(
    api_key: str,
    classifications: list[str] | None = None,
    app_name: str = DMDSS_APP_NAME,
    *,
    timeout: float = 15.0,
) -> str:
    """Socket Start を実行し、チケットつき WebSocket URL を返す。

    失敗は DmdssSocketStartError (メッセージは Node 版と同一形式)。
    """
    auth = base64.b64encode(f"{api_key}:".encode("utf-8")).decode("ascii")
    body = json.dumps(
        {
            "classifications": classifications if classifications else DMDSS_CLASSIFICATIONS,
            "appName": app_name,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        DMDSS_SOCKET_START_URL,
        data=body,
        method="POST",
        headers={"Authorization": f"Basic {auth}", "Content-Type": "application/json"},
    )
    status = 0
    payload: dict | None = None
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            status = res.status
            try:
                payload = json.loads(res.read().decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                payload = None
    except urllib.error.HTTPError as e:
        status = e.code
        try:
            payload = json.loads(e.read().decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            payload = None
    except (urllib.error.URLError, TimeoutError) as e:
        raise DmdssSocketStartError(f"Socket Start に失敗しました: {e}") from e
    url = None
    if isinstance(payload, dict):
        ws = payload.get("websocket")
        if isinstance(ws, dict):
            url = ws.get("url")
    if status != 200 or not isinstance(payload, dict) or payload.get("status") != "ok" or not url:
        detail = None
        if isinstance(payload, dict):
            err = payload.get("error")
            if isinstance(err, dict):
                detail = err.get("message")
        raise DmdssSocketStartError(f"Socket Start に失敗しました: {detail if detail else f'HTTP {status}'}")
    return str(url)


class DmdssMessageHandler:
    """DMDSS WebSocket の受信メッセージを処理するハンドラ。

    Node 版 DmdssWsClient の handleMessage / handleData と同じ作法:
    - 全メッセージで on_activity を呼ぶ (死活の証跡)
    - ping には send コールバックで pong を返す (同じ pingId)
    - 試験電文 (head.test) は取り込まない
    - 変換できた下書きは on_draft へ渡す (on_draft の例外は握って
      WARN ログに残す)
    - 無ドラフトは理由を切り分けてログへ残す (判断記録 37):
      Status が通常以外 (訓練・試験) は正当な無ドラフトとして
      log (INFO)、それ以外は形式異常として warn (WARN)
    - 地震電文の蓄積 (DmdssQuakeAccumulator) はハンドラが保持する
    """

    def __init__(
        self,
        *,
        on_draft: Callable[[DmdssDraft], None],
        send: Callable[[str], None] | None = None,
        on_activity: Callable[[], None] | None = None,
        log: Callable[[str], None] | None = None,
        warn: Callable[[str], None] | None = None,
    ) -> None:
        self._on_draft = on_draft
        self._send = send
        self._on_activity = on_activity
        self._log = log if log is not None else (lambda _msg: None)
        self._warn = warn if warn is not None else (lambda _msg: None)
        self._quakes = DmdssQuakeAccumulator()

    def handle_message(self, data: object) -> DmdssDraft | None:
        """受信メッセージを処理する。変換できた下書きを返す (それ以外は None)。"""
        # 📌 ping を含む全メッセージを死活の証跡にする
        if self._on_activity is not None:
            self._on_activity()
        if isinstance(data, (bytes, bytearray)):
            text = bytes(data).decode("utf-8", errors="replace")
        elif isinstance(data, str):
            text = data
        else:
            text = str(data)
        try:
            parsed = json.loads(text)
        except ValueError:
            return None  # JSON でないメッセージは対象外として読み捨てる
        if not isinstance(parsed, dict):
            return None
        msg_type = parsed.get("type")
        if msg_type == "ping":
            # 📌 最新の pingId をそのまま返して pong する (不一致はエラー
            # 4640、無応答は 120秒で切断される。公式ドキュメントの作法)
            ping_id = parsed.get("pingId")
            if self._send is not None:
                try:
                    self._send(json.dumps({"type": "pong", "pingId": ping_id if isinstance(ping_id, str) else ""}))
                except Exception:  # noqa: BLE001 (Node 版も送信失敗を握って WARN に残す)
                    self._warn("DMDSS WebSocket への pong 送信に失敗しました")
            return None
        if msg_type == "start":
            classifications = parsed.get("classifications")
            self._log(
                "DMDSS の配信を開始しました "
                f"(socketId: {parsed.get('socketId', '?')}, "
                f"区分: {', '.join(classifications) if isinstance(classifications, list) else ''})"
            )
            return None
        if msg_type == "error":
            self._warn(f"DMDSS WebSocket エラー: {parsed.get('error', '不明')} (code {parsed.get('code', '?')})")
            return None
        if msg_type == "data":
            return self._handle_data(parsed)
        return None  # pong 等は無視する

    def _handle_data(self, msg: dict) -> DmdssDraft | None:
        """data メッセージをデコードして電文種別ごとに変換する。"""
        head = msg.get("head")
        # 🧪 試験電文 (test) は取り込まない
        if isinstance(head, dict) and head.get("test") is True:
            return None
        telegram_type = head.get("type", "") if isinstance(head, dict) else ""
        xml = decode_dmdss_body(msg)
        if xml is None:
            self._warn(f"DMDSS の電文をデコードできませんでした (type: {telegram_type or '?'})")
            return None
        draft: DmdssDraft | None = None
        try:
            if telegram_type in DMDSS_TELEGRAM_TYPES["eew"]:
                draft = parse_dmdss_eew(xml, telegram_type)
            elif telegram_type in DMDSS_TELEGRAM_TYPES["quake"]:
                draft = self._quakes.ingest(xml, telegram_type)
            elif telegram_type in DMDSS_TELEGRAM_TYPES["tsunami"]:
                # 🌊 VTSE41 は予報、VTSE51 / VTSE52 は観測情報で変換器が別
                draft = (
                    parse_dmdss_tsunami(xml)
                    if telegram_type == "VTSE41"
                    else parse_dmdss_tsunami_observation(xml, telegram_type)
                )
            else:
                return None  # 対象外の電文種別は読み飛ばす
        except Exception as err:  # noqa: BLE001 (Node 版も変換例外を握って WARN に残す)
            self._warn(f"DMDSS の電文変換に失敗しました (type: {telegram_type}): {err}")
            return None
        if draft is None:
            # 🛡️ 無ドラフトを無言で捨てない (判断記録 37)。Status が通常
            # 以外 (訓練・試験) の電文は正当な無ドラフトとして INFO に、
            # 通常電文なのに変換できない場合と XML 自体が解釈できない
            # 場合は形式異常として WARN に残す
            status = dmdss_telegram_status(xml)
            if status is not None and status != "" and status != "通常":
                self._log(f"DMDSS の電文は Status が「{status}」のため取り込みませんでした (type: {telegram_type or '?'})")
            else:
                self._warn(
                    f"DMDSS の電文を変換できませんでした (type: {telegram_type or '?'}"
                    f"{', XML を解釈できません' if status is None else ''})"
                )
            return None
        try:
            self._on_draft(draft)
        except Exception as err:  # noqa: BLE001 (Node 版も受け渡し側の例外を握って WARN に残す)
            self._warn(f"DMDSS で受信した電文の取り込みに失敗しました: {err}")
        return draft
