"""テスト: DMDSS WebSocket のメッセージ処理と Socket Start。

Node 版 aegis-lib-dmdss の tests/ws.test.ts の鏡像。Python 版は
接続管理を持たないため、検証は DmdssMessageHandler (メッセージ
処理) と start_socket (Socket Start) の単位になる (表現差は
README 参照)。Socket Start は urlopen を差し替えて検証し、
実ネットワークへは出ない。
"""

import base64
import gzip
import io
import json
import unittest
import urllib.error
from pathlib import Path

import _bootstrap  # noqa: F401
import aegis_lib_dmdss.ws as ws_mod
from aegis_lib_dmdss import (
    DMDSS_CLASSIFICATIONS,
    DmdssMessageHandler,
    DmdssSocketStartError,
    start_socket,
)

FIXTURES = Path(__file__).parent / "fixtures"


def fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def data_message(xml: str, telegram_type: str = "VXSE45", classification: str = "eew.forecast", test: bool = False) -> str:
    return json.dumps(
        {
            "type": "data",
            "classification": classification,
            "head": {"type": telegram_type, "test": test},
            "format": "xml",
            "compression": "gzip",
            "encoding": "base64",
            "body": base64.b64encode(gzip.compress(xml.encode("utf-8"))).decode("ascii"),
        }
    )


class MessageHandlerTest(unittest.TestCase):
    def test_pingへ同じ_ping_idで_pongを返し_dataの_eewが変換されて渡される(self):
        sent: list[str] = []
        received: list = []
        handler = DmdssMessageHandler(on_draft=received.append, send=sent.append)
        handler.handle_message(json.dumps({"type": "ping", "pingId": "abc-123"}))
        self.assertEqual(sent, [json.dumps({"type": "pong", "pingId": "abc-123"})])
        draft = handler.handle_message(data_message(fixture_text("dmdss-vxse45-eew.xml")))
        self.assertIsNotNone(draft)
        assert draft is not None
        self.assertEqual(len(received), 1)
        self.assertEqual(received[0].kind, "eew")
        self.assertEqual(draft.kind, "eew")

    def test_区分の組み込み既定は予報_警報_地震津波(self):
        # 📌 2026-11-30 の契約拡張で3区分すべてが既定に入る (判断記録 13)
        self.assertEqual(DMDSS_CLASSIFICATIONS, ["eew.forecast", "eew.warning", "telegram.earthquake"])

    def test_eew警報区分の_vxse43が_is_warnの下書きとして渡される(self):
        received: list = []
        handler = DmdssMessageHandler(on_draft=received.append)
        handler.handle_message(
            data_message(fixture_text("dmdss-vxse43-eew.xml"), telegram_type="VXSE43", classification="eew.warning")
        )
        self.assertEqual(len(received), 1)
        draft = received[0]
        self.assertEqual(draft.kind, "eew")
        # 📌 P2P 556 経路と同じく、警報は isWarn で表す
        self.assertEqual(draft.is_warn, True)

    def test_試験電文は取り込まない(self):
        received: list = []
        handler = DmdssMessageHandler(on_draft=received.append)
        handler.handle_message(data_message(fixture_text("dmdss-vxse45-eew.xml"), test=True))
        self.assertEqual(received, [])

    def test_無ドラフトの理由を切り分けてログに残す(self):
        received: list = []
        logs: list[str] = []
        warnings: list[str] = []
        handler = DmdssMessageHandler(on_draft=received.append, log=logs.append, warn=warnings.append)
        # 📌 Status が訓練の電文は正当な無ドラフトとして INFO ログに残す
        training_xml = fixture_text("dmdss-vxse45-eew.xml").replace("<Status>通常</Status>", "<Status>訓練</Status>")
        handler.handle_message(data_message(training_xml))
        self.assertEqual(received, [])
        self.assertEqual(len([m for m in logs if "訓練" in m]), 1)
        self.assertEqual(warnings, [])
        # 📌 XML として解釈できない電文は形式異常として WARN に残す
        handler.handle_message(data_message("this is not a telegram"))
        self.assertEqual(received, [])
        self.assertEqual(len([m for m in warnings if "変換できませんでした" in m]), 1)


class _FakeResponse:
    def __init__(self, status: int, payload: dict) -> None:
        self.status = status
        self._body = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *exc: object) -> bool:
        return False


class StartSocketTest(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_urlopen = ws_mod.urllib.request.urlopen

    def tearDown(self) -> None:
        ws_mod.urllib.request.urlopen = self._orig_urlopen

    def test_成功時は_urlを返し既定区分と_basic認証が送られる(self):
        seen: dict = {}

        def fake_urlopen(req, timeout=None):  # noqa: ANN001, ANN202
            seen["url"] = req.full_url
            seen["auth"] = req.headers.get("Authorization")
            seen["body"] = json.loads(req.data.decode("utf-8"))
            return _FakeResponse(200, {"status": "ok", "websocket": {"url": "wss://example.invalid/socket"}})

        ws_mod.urllib.request.urlopen = fake_urlopen
        url = start_socket("test-api-key")
        self.assertEqual(url, "wss://example.invalid/socket")
        self.assertEqual(seen["url"], "https://api.dmdata.jp/v2/socket")
        expected_auth = "Basic " + base64.b64encode(b"test-api-key:").decode("ascii")
        self.assertEqual(seen["auth"], expected_auth)
        self.assertEqual(seen["body"]["classifications"], ["eew.forecast", "eew.warning", "telegram.earthquake"])
        self.assertEqual(seen["body"]["appName"], "Aegis Alert Service")

    def test_失敗時はサーバーのメッセージで例外になる(self):
        def fake_urlopen(req, timeout=None):  # noqa: ANN001, ANN202
            raise urllib.error.HTTPError(
                req.full_url,
                400,
                "Bad Request",
                {},
                io.BytesIO(json.dumps({"status": "error", "error": {"message": "maximum connections"}}).encode("utf-8")),
            )

        ws_mod.urllib.request.urlopen = fake_urlopen
        with self.assertRaises(DmdssSocketStartError) as ctx:
            start_socket("test-api-key")
        self.assertEqual(str(ctx.exception), "Socket Start に失敗しました: maximum connections")


if __name__ == "__main__":
    unittest.main()
