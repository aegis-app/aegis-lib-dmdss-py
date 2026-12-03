"""テスト: DMDSS (dmdata.jp) の電文変換 (Node 版テストの鏡像)。

Node 版 aegis-lib-dmdss の tests/convert.test.ts と同じ
フィクスチャ・同じ期待値で検証する。ストア統合と経路間の
同一視の検証はハブ側に残る (SPLIT-PLAN §5)。
"""

import base64
import gzip
import unittest
from pathlib import Path

import _bootstrap  # noqa: F401
from aegis_lib_dmdss import (
    DMDSS_TELEGRAM_TYPES,
    DmdssQuakeAccumulator,
    decode_dmdss_body,
    parse_dmdss_eew,
    parse_dmdss_tsunami,
    parse_dmdss_tsunami_observation,
    tsunami_kind_from_comment,
)

FIXTURES = Path(__file__).parent / "fixtures"


def fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


class EnvelopeDecodingTest(unittest.TestCase):
    def test_gzip_base64_bodyをxmlへ戻す(self):
        xml = fixture_text("dmdss-vxse45-eew.xml")
        msg = {
            "type": "data",
            "classification": "eew.forecast",
            "head": {"type": "VXSE45"},
            "format": "xml",
            "compression": "gzip",
            "encoding": "base64",
            "body": base64.b64encode(gzip.compress(xml.encode("utf-8"))).decode("ascii"),
        }
        self.assertEqual(decode_dmdss_body(msg), xml)

    def test_非圧縮utf8_bodyを戻す(self):
        xml = fixture_text("dmdss-vtse41-tsunami.xml")
        msg = {"type": "data", "format": "xml", "compression": None, "encoding": "utf-8", "body": xml}
        self.assertEqual(decode_dmdss_body(msg), xml)

    def test_zip圧縮と非xml形式は_none(self):
        self.assertIsNone(
            decode_dmdss_body({"type": "data", "format": "xml", "compression": "zip", "encoding": "base64", "body": "AAAA"})
        )
        self.assertIsNone(
            decode_dmdss_body({"type": "data", "format": "a/n", "compression": None, "encoding": "utf-8", "body": "text"})
        )
        self.assertIsNone(decode_dmdss_body({"type": "data", "format": "xml"}))


class EewConversionTest(unittest.TestCase):
    def test_vxse45_予報が_wolfxと一致する_base_keyで変換される(self):
        draft = parse_dmdss_eew(fixture_text("dmdss-vxse45-eew.xml"), "VXSE45")
        self.assertIsNotNone(draft)
        assert draft is not None
        self.assertEqual(draft.kind, "eew")
        # 📌 同一視キーは JMA イベント ID ベースで、Wolfx / P2P 556 と一致する
        self.assertEqual(draft.base_key, "eew-id:20261126085642")
        self.assertEqual(draft.key, "eew-id:20261126085642")
        self.assertEqual(draft.event_id, "20261126085642")
        self.assertEqual(draft.serial, 4)
        self.assertEqual(draft.time, "2026/11/26 08:57:19")
        self.assertEqual(draft.origin_time, "2026/11/26 08:56:40")
        self.assertEqual(draft.hypocenter, "熊本県天草・芦北地方")
        self.assertEqual(draft.lat, 32.3)
        self.assertEqual(draft.lon, 130.5)
        self.assertEqual(draft.depth_km, 10)
        self.assertEqual(draft.est_magnitude, 2.9)
        self.assertEqual(draft.est_scale, 30)
        self.assertEqual(draft.is_warn, False)
        self.assertEqual(draft.cancel, False)
        self.assertEqual(draft.prefs, ["熊本県", "鹿児島県"])
        self.assertEqual(
            [a.to_dict() for a in draft.area_arrivals],
            [
                {"pref": "熊本県", "arrivalTime": "2026/11/26 08:57:10"},
                {"pref": "鹿児島県", "arrivalTime": "2026/11/26 08:58:10"},
            ],
        )
        self.assertEqual(
            [a.to_dict() for a in draft.area_scales],
            [
                {"pref": "熊本県", "name": "熊本県熊本地方", "scale": 30, "scaleTo": 30, "lgFrom": None, "lgTo": None},
                {"pref": "熊本県", "name": "熊本県天草・芦北地方", "scale": 30, "scaleTo": 40, "lgFrom": 2, "lgTo": 3},
                {"pref": "鹿児島県", "name": "鹿児島県薩摩地方", "scale": 20, "scaleTo": 30, "lgFrom": None, "lgTo": None},
            ],
        )
        # 📳 予想長周期地震動階級: From / To は震度階級表ではなく素の整数 (1〜4)
        self.assertEqual(draft.lg_forecast, {"from": 2, "to": 3})

    def test_vxse43_警報は_is_warnで震度表記が変換される(self):
        draft = parse_dmdss_eew(fixture_text("dmdss-vxse43-eew.xml"), "VXSE43")
        self.assertIsNotNone(draft)
        assert draft is not None
        self.assertEqual(draft.is_warn, True)
        self.assertEqual(draft.est_scale, 70)
        self.assertEqual(draft.depth_km, 15)
        self.assertEqual(
            [a.to_dict() for a in draft.area_scales],
            [
                {"pref": "石川県", "name": "石川県能登", "scale": 70, "scaleTo": 70, "lgFrom": 3, "lgTo": 4},
                {"pref": "新潟県", "name": "新潟県上越", "scale": 50, "scaleTo": 55, "lgFrom": None, "lgTo": None},
            ],
        )
        # 📳 Forecast 直下の ForecastLgInt が無い電文ではイベント最大は None
        self.assertIsNone(draft.lg_forecast)

    def test_取消は_cancelに_訓練電文は落ちる(self):
        cancel_xml = fixture_text("dmdss-vxse45-eew.xml").replace("<InfoType>発表</InfoType>", "<InfoType>取消</InfoType>")
        cancel = parse_dmdss_eew(cancel_xml, "VXSE45")
        self.assertIsNotNone(cancel)
        assert cancel is not None
        self.assertEqual(cancel.cancel, True)
        self.assertEqual(cancel.key, "eew-id:20261126085642-cancel")
        self.assertEqual(cancel.base_key, "eew-id:20261126085642")
        training_xml = fixture_text("dmdss-vxse45-eew.xml").replace("<Status>通常</Status>", "<Status>訓練</Status>")
        self.assertIsNone(parse_dmdss_eew(training_xml, "VXSE45"))


class QuakeAccumulationTest(unittest.TestCase):
    def test_vxse51_52_53が_event_idで1件へ蓄積される(self):
        acc = DmdssQuakeAccumulator()
        d1 = acc.ingest(fixture_text("dmdss-vxse51-quake.xml"), "VXSE51")
        self.assertIsNotNone(d1)
        assert d1 is not None
        # 📌 震度速報だけの段階: 発生時刻は EventID から復元し、キーは震源名側
        self.assertEqual(d1.issue_type, "ScalePrompt")
        self.assertEqual(d1.key, "551:2026/11/19 06:41:00|不明")
        self.assertEqual(d1.max_scale, 20)
        self.assertEqual(len(d1.points), 1)
        self.assertEqual(d1.points[0].is_area, True)

        d2 = acc.ingest(fixture_text("dmdss-vxse52-quake.xml"), "VXSE52")
        self.assertIsNotNone(d2)
        assert d2 is not None
        self.assertEqual(d2.key, "551:2026/11/19 06:41:00|@32.3,130.4")
        self.assertEqual(d2.hypocenter, "熊本県天草・芦北地方")
        self.assertEqual(d2.magnitude, 2.8)
        self.assertEqual(d2.tsunami_kind, "None")

        d3 = acc.ingest(fixture_text("dmdss-vxse53-quake.xml"), "VXSE53")
        self.assertIsNotNone(d3)
        assert d3 is not None
        self.assertEqual(d3.issue_type, "DetailScale")
        self.assertEqual(d3.key, "551:2026/11/19 06:41:00|@32.3,130.4")
        self.assertEqual(d3.time, "2026/11/19 06:41:00")
        self.assertEqual(d3.announced_time, "2026/11/19 06:44:00")
        # 🕐 発生時刻の明示フィールドは国内でも常に持つ (判断記録 25)
        self.assertEqual(d3.origin_time, "2026/11/19 06:41:00")
        self.assertEqual(d3.telegram_id, "20261119064100")
        self.assertEqual(d3.depth_km, 10)
        self.assertEqual(d3.max_scale, 20)
        self.assertEqual(d3.top_point, "球磨村渡")
        self.assertEqual(d3.top_point_is_area, False)
        self.assertEqual([p.to_dict() for p in d3.pref_scales], [{"pref": "熊本県", "scale": 20}])
        names = sorted(f"{p.name}:{p.scale}:{'a' if p.is_area else 's'}" for p in d3.points)
        self.assertEqual(
            names,
            [
                "水俣市牧ノ内:10:s",
                "水俣市陣内:10:s",
                "熊本県天草・芦北:20:a",
                "球磨村渡:20:s",
            ],
        )

    def test_vxse62の長周期観測情報が同じ地震へ_lgとして統合される(self):
        self.assertIn("VXSE62", DMDSS_TELEGRAM_TYPES["quake"])
        acc = DmdssQuakeAccumulator()
        base = acc.ingest(fixture_text("dmdss-vxse53-quake.xml"), "VXSE53")
        self.assertIsNotNone(base)
        assert base is not None
        self.assertIsNone(base.lg)
        point_names_before = sorted(p.name for p in base.points)
        merged = acc.ingest(fixture_text("dmdss-vxse62-quake.xml"), "VXSE62")
        self.assertIsNotNone(merged)
        assert merged is not None
        self.assertEqual(merged.key, base.key)
        self.assertIsNotNone(merged.lg)
        assert merged.lg is not None
        self.assertEqual(
            merged.lg.to_dict(),
            {
                "maxLgInt": 3,
                "category": 2,
                "areas": [{"pref": "熊本県", "name": "熊本県天草・芦北", "maxLgInt": 3}],
                "stations": [
                    {"name": "球磨村渡", "lgInt": 3},
                    {"name": "水俣市牧ノ内", "lgInt": 2},
                    {"name": "水俣市陣内", "lgInt": 1},
                    {"name": "芦北町役場", "lgInt": 2},
                ],
            },
        )
        # 📌 VXSE62 の観測点は震度観測点の部分集合のため points へ混ぜない
        self.assertEqual(sorted(p.name for p in merged.points), point_names_before)
        self.assertFalse(any(p.name == "芦北町役場" for p in merged.points))

    def test_vxse62単独でも_lgを持つ下書きになる(self):
        acc = DmdssQuakeAccumulator()
        draft = acc.ingest(fixture_text("dmdss-vxse62-quake.xml"), "VXSE62")
        self.assertIsNotNone(draft)
        assert draft is not None
        self.assertIsNotNone(draft.lg)
        assert draft.lg is not None
        self.assertEqual(draft.lg.max_lg_int, 3)
        self.assertEqual(draft.points, [])

    def test_津波の見通しは_forecast_commentの定型文で判定する(self):
        self.assertEqual(tsunami_kind_from_comment("この地震による津波の心配はありません。"), "None")
        self.assertEqual(
            tsunami_kind_from_comment("この地震により、日本の沿岸では若干の海面変動があるかもしれませんが、被害の心配はありません。"),
            "Forecast",
        )
        self.assertEqual(tsunami_kind_from_comment("津波警報等を発表しています。"), "Warning")
        self.assertEqual(tsunami_kind_from_comment("津波注意報を発表しました。"), "Advisory")
        self.assertEqual(tsunami_kind_from_comment("現在、津波の到達状況を調査中です。"), "Checking")
        self.assertEqual(tsunami_kind_from_comment(""), "Unknown")


class TsunamiConversionTest(unittest.TestCase):
    def test_vtse41が共通の津波形式へ変換される(self):
        draft = parse_dmdss_tsunami(fixture_text("dmdss-vtse41-tsunami.xml"))
        self.assertIsNotNone(draft)
        assert draft is not None
        self.assertEqual(draft.key, "552:2026/11/19 06:44:00")
        self.assertEqual(draft.time, "2026/11/19 06:44:00")
        self.assertEqual(draft.grade, "Watch")
        self.assertEqual(draft.cancelled, False)
        self.assertEqual(
            [a.to_dict() for a in draft.areas],
            [
                {
                    "name": "宮崎県沿岸",
                    "grade": "Watch",
                    "arrivalLabel": "07:10",
                    "firstHeightCondition": None,
                    "maxHeightLabel": "1m",
                    "maxHeightValue": 1,
                },
                {
                    "name": "鹿児島県東部",
                    "grade": "Watch",
                    "arrivalLabel": "07:20",
                    "firstHeightCondition": "第1波の到達を確認",
                    "maxHeightLabel": "1m",
                    "maxHeightValue": 1,
                },
            ],
        )

    def test_実電文_vtse41_20261130の全区域が変換される(self):
        draft = parse_dmdss_tsunami(fixture_text("dmdss-vtse41-20261130-real.xml"))
        self.assertIsNotNone(draft)
        assert draft is not None
        self.assertEqual(draft.key, "552:2026/11/30 13:00:00")
        self.assertEqual(draft.time, "2026/11/30 13:00:00")
        self.assertEqual(draft.grade, "Unknown")
        self.assertEqual(draft.cancelled, False)
        self.assertEqual(len(draft.areas), 31)
        self.assertEqual(
            draft.areas[0].to_dict(),
            {
                "name": "北海道太平洋沿岸東部",
                "grade": "Forecast",
                "arrivalLabel": None,
                "firstHeightCondition": None,
                "maxHeightLabel": "０．２ｍ未満",
                "maxHeightValue": 0.2,
            },
        )
        self.assertEqual(draft.areas[30].name, "宮古島・八重山地方")
        self.assertTrue(all(a.grade == "Forecast" for a in draft.areas))
        self.assertTrue(all(a.max_height_value == 0.2 for a in draft.areas))


class TsunamiObservationConversionTest(unittest.TestCase):
    def test_vtse51_沿岸の観測点が観測値へ変換される(self):
        self.assertIn("VTSE51", DMDSS_TELEGRAM_TYPES["tsunami"])
        self.assertIn("VTSE52", DMDSS_TELEGRAM_TYPES["tsunami"])
        draft = parse_dmdss_tsunami_observation(fixture_text("dmdss-vtse51-tsunami-observation.xml"), "VTSE51")
        self.assertIsNotNone(draft)
        assert draft is not None
        self.assertEqual(draft.event_id, "20261119064100")
        # 📌 観測の下書きは区域・級を持たず、統合先の予報を消さない形にする
        self.assertEqual(draft.areas, [])
        self.assertEqual(draft.grade, "Unknown")
        assert draft.observations is not None
        self.assertEqual(
            [o.to_dict() for o in draft.observations],
            [
                {"station": "宮崎港", "observedAt": "2026/11/19 07:12:00", "height": 0.5, "heightLabel": "0.5m", "offshore": False},
                {"station": "油津港", "observedAt": "2026/11/19 07:18:00", "height": None, "heightLabel": "微弱", "offshore": False},
                {"station": "志布志港", "observedAt": "2026/11/19 07:25:00", "height": 0.3, "heightLabel": "0.3m", "offshore": False},
            ],
        )

    def test_vtse52_沖合は_offshoreになる(self):
        draft = parse_dmdss_tsunami_observation(fixture_text("dmdss-vtse52-tsunami-observation.xml"), "VTSE52")
        self.assertIsNotNone(draft)
        assert draft is not None
        assert draft.observations is not None
        self.assertEqual(
            [o.to_dict() for o in draft.observations],
            [
                {"station": "日向灘沖GPS波浪計", "observedAt": "2026/11/19 07:05:00", "height": 0.4, "heightLabel": "0.4m", "offshore": True},
            ],
        )


if __name__ == "__main__":
    unittest.main()
