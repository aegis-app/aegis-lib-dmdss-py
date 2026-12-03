"""契約テスト: Node 版 aegis-lib-dmdss との出力一致 (言語間契約)。

tests/fixtures/expected/ は Node 版 (dist ビルド) の変換器を実
フィクスチャへ通して得た出力そのもの。Python 版の出力
(to_dict() の辞書) がこれと完全一致することを固定する。
期待値の再生成は Node 版リポジトリで変換器をビルドし、各
フィクスチャを変換して戻り値を JSON 化する (手順は README 参照)。

📌 表現差の扱い:
- フィールド名は Node 版と同じ camelCase (to_dict が変換する)
- 数値は IEEE 754 倍精度で両言語とも同一に往復する。整数は
  Python では int、期待値 JSON では数値として読み、== で一致する
- 地震の下書きの points (地点) だけは、同震度内の並び順が
  Node 版 (ICU の日本語照合) と Python 版 (コードポイント順)
  で食い違う既知の表現差があるため、地点を (名前・震度・地域か)
  で並べ直してから比較する。それ以外の配列 (prefScales =
  47都道府県の照合順を実測表で再現、区域・観測値 = 文書順) は
  順序まで完全一致を固定する
"""

import json
import unittest
from pathlib import Path

import _bootstrap  # noqa: F401
from aegis_lib_dmdss import (
    DmdssQuakeAccumulator,
    parse_dmdss_eew,
    parse_dmdss_tsunami,
    parse_dmdss_tsunami_observation,
)

FIXTURES = Path(__file__).parent / "fixtures"
EXPECTED = FIXTURES / "expected"


def fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def load_expected(name: str):
    return json.loads((EXPECTED / name).read_text(encoding="utf-8"))


def normalize_points(draft: dict) -> dict:
    """points だけ既知の表現差 (同震度内の並び) を吸収する。"""
    d = dict(draft)
    d["points"] = sorted(draft["points"], key=lambda p: (p["name"], p["scale"], p["isArea"]))
    return d


class NodeContractTest(unittest.TestCase):
    def test_eew予報_vxse45が_node版と完全一致する(self):
        draft = parse_dmdss_eew(fixture_text("dmdss-vxse45-eew.xml"), "VXSE45")
        self.assertIsNotNone(draft)
        assert draft is not None
        self.assertEqual(draft.to_dict(), load_expected("eew-vxse45.json"))

    def test_eew警報_vxse43が_node版と完全一致する(self):
        draft = parse_dmdss_eew(fixture_text("dmdss-vxse43-eew.xml"), "VXSE43")
        self.assertIsNotNone(draft)
        assert draft is not None
        self.assertEqual(draft.to_dict(), load_expected("eew-vxse43.json"))

    def test_震度速報のみの下書きが_node版と一致する(self):
        acc = DmdssQuakeAccumulator()
        draft = acc.ingest(fixture_text("dmdss-vxse51-quake.xml"), "VXSE51", now=1764000000000)
        self.assertIsNotNone(draft)
        assert draft is not None
        self.assertEqual(normalize_points(draft.to_dict()), normalize_points(load_expected("quake-vxse51.json")))

    def test_蓄積した地震の下書きが_node版と一致する(self):
        acc = DmdssQuakeAccumulator()
        acc.ingest(fixture_text("dmdss-vxse51-quake.xml"), "VXSE51", now=1764000000000)
        acc.ingest(fixture_text("dmdss-vxse52-quake.xml"), "VXSE52", now=1764000060000)
        draft = acc.ingest(fixture_text("dmdss-vxse53-quake.xml"), "VXSE53", now=1764000120000)
        self.assertIsNotNone(draft)
        assert draft is not None
        self.assertEqual(normalize_points(draft.to_dict()), normalize_points(load_expected("quake-accumulated.json")))

    def test_長周期統合後の下書きが_node版と一致する(self):
        acc = DmdssQuakeAccumulator()
        acc.ingest(fixture_text("dmdss-vxse53-quake.xml"), "VXSE53", now=1764000000000)
        draft = acc.ingest(fixture_text("dmdss-vxse62-quake.xml"), "VXSE62", now=1764000060000)
        self.assertIsNotNone(draft)
        assert draft is not None
        self.assertEqual(normalize_points(draft.to_dict()), normalize_points(load_expected("quake-lg.json")))

    def test_vxse62単独の下書きが_node版と一致する(self):
        acc = DmdssQuakeAccumulator()
        draft = acc.ingest(fixture_text("dmdss-vxse62-quake.xml"), "VXSE62", now=1764000000000)
        self.assertIsNotNone(draft)
        assert draft is not None
        self.assertEqual(normalize_points(draft.to_dict()), normalize_points(load_expected("quake-vxse62-alone.json")))

    def test_津波予報_vtse41が_node版と完全一致する(self):
        draft = parse_dmdss_tsunami(fixture_text("dmdss-vtse41-tsunami.xml"))
        self.assertIsNotNone(draft)
        assert draft is not None
        self.assertEqual(draft.to_dict(), load_expected("tsunami-vtse41.json"))

    def test_実電文の津波予報が_node版と完全一致する(self):
        draft = parse_dmdss_tsunami(fixture_text("dmdss-vtse41-20261130-real.xml"))
        self.assertIsNotNone(draft)
        assert draft is not None
        self.assertEqual(draft.to_dict(), load_expected("tsunami-real.json"))

    def test_津波観測_vtse51が_node版と完全一致する(self):
        draft = parse_dmdss_tsunami_observation(fixture_text("dmdss-vtse51-tsunami-observation.xml"), "VTSE51")
        self.assertIsNotNone(draft)
        assert draft is not None
        self.assertEqual(draft.to_dict(), load_expected("obs-vtse51.json"))

    def test_津波観測_vtse52が_node版と完全一致する(self):
        draft = parse_dmdss_tsunami_observation(fixture_text("dmdss-vtse52-tsunami-observation.xml"), "VTSE52")
        self.assertIsNotNone(draft)
        assert draft is not None
        self.assertEqual(draft.to_dict(), load_expected("obs-vtse52.json"))


if __name__ == "__main__":
    unittest.main()
