"""DMDSS 経路が出す下書きの型 (Python 版)。

Node 版 aegis-lib-dmdss の types.ts の移植。地震・EEW の形は
経路共通のため、最初に分離した経路パッケージの型を正として
参照する (aegis_lib_foreign の QuakeDraft、aegis_lib_wolfx の
EewDraft)。津波の形は本パッケージが最初の分離になるため、
ここで正を持つ。

📌 DMDSS 由来の下書きは、兄弟パッケージの下書きと形が違う
ため、専用のサブクラスで表す:
- EEW: lgForecast を常にキーとして持つ (値が無い場合は None)。
  Wolfx 由来の下書きはキー自体を持たない
- 地震: lg (長周期地震動の観測情報) を常にキーとして持つ
  (VXSE62 が無ければ None)。国外経路の下書きはキーを持たない
- 地震: feltText はキー自体を持たない。国外経路の下書きは
  常に持つ (BMKG の有感報告用で、Node 版の国外変換器は値が
  無い場合も null で明示する) が、Node 版の DMDSS 変換器は
  一切代入しない
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Union

from aegis_lib_foreign import (
    QuakeDraft,
    QuakeEvent,
    QuakeLgArea,
    QuakeLgInfo,
    QuakeLgStation,
    QuakePoint,
    QuakePrefScale,
)
from aegis_lib_wolfx import EewAreaArrival, EewAreaScale, EewDraft, EewEvent

__all__ = [
    "DmdssDraft",
    "DmdssEewAreaScale",
    "DmdssEewDraft",
    "DmdssQuakeDraft",
    "EewAreaArrival",
    "EewAreaScale",
    "EewDraft",
    "EewEvent",
    "QuakeDraft",
    "QuakeEvent",
    "QuakeLgArea",
    "QuakeLgInfo",
    "QuakeLgStation",
    "QuakePoint",
    "QuakePrefScale",
    "TsunamiArea",
    "TsunamiDraft",
    "TsunamiEvent",
    "TsunamiObservation",
]


@dataclass
class DmdssEewAreaScale(EewAreaScale):
    """DMDSS 由来の区域別予想震度。

    Node 版の DMDSS 下書きは lgFrom / lgTo を常にキーとして持つ
    (読めない区域は None) ため、to_dict でも常に出す (Wolfx
    由来の EewAreaScale は欠落時にキーを出さない)。
    """

    def to_dict(self) -> dict:
        return {
            "pref": self.pref,
            "name": self.name,
            "scale": self.scale,
            "scaleTo": self.scale_to,
            "lgFrom": self.lg_from,
            "lgTo": self.lg_to,
        }


@dataclass
class DmdssEewDraft(EewDraft):
    """DMDSS 由来の EEW 下書き。lgForecast を常にキーとして持つ。"""

    # 📳 予想長周期地震動階級のイベント最大 ({"from": int, "to": int | None})
    lg_forecast: dict | None = None

    def to_dict(self) -> dict:
        d = super().to_dict()
        d["lgForecast"] = self.lg_forecast
        return d


@dataclass
class DmdssQuakeDraft(QuakeDraft):
    """DMDSS 由来の地震下書き。lg を常にキーとして持つ。

    feltText はキー自体を持たない。Node 版の DMDSS 変換器は
    feltText を一切代入しない (国外経路の変換器だけが BMKG の
    有感報告のために明示的に持つフィールドで、値が無い場合も
    null で出すのは国外経路側の形)。基底クラス (国外経路の
    QuakeDraft) の to_dict は常に出してしまうため、ここで落とす。
    """

    # 📳 長周期地震動の観測情報 (VXSE62 由来)。無ければ None
    lg: QuakeLgInfo | None = None

    def to_dict(self) -> dict:
        d = super().to_dict()
        d.pop("feltText", None)
        d["lg"] = self.lg.to_dict() if self.lg is not None else None
        return d


@dataclass
class TsunamiArea:
    """津波予報の区域1件。"""

    name: str
    grade: str
    # 🕐 第1波到達予想時刻の "HH:MM" 表記。無ければ None
    arrival_label: str | None
    # 📌 第1波の condition (例「第1波の到達を確認」)。無ければ None
    first_height_condition: str | None
    # 🌊 予想される津波の高さの説明 (例 "1m")。無ければ None
    max_height_label: str | None
    # 🌊 予想される津波の高さの数値 (m)。数値化できない場合は None
    max_height_value: float | None

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "grade": self.grade,
            "arrivalLabel": self.arrival_label,
            "firstHeightCondition": self.first_height_condition,
            "maxHeightLabel": self.max_height_label,
            "maxHeightValue": self.max_height_value,
        }


@dataclass
class TsunamiObservation:
    """津波の観測値1件 (VTSE51 沿岸 / VTSE52 沖合の観測情報由来)。"""

    # 📍 観測地点名 (沿岸の験潮所・港、沖合の GPS 波浪計 等)
    station: str
    # 🕐 観測時刻 (P2P 表記。第1波の到達・観測時刻)
    observed_at: str
    # 📏 観測された津波の高さ (m)。数値が読めなければ None
    height: float | None
    # 📏 高さの原文ラベル (例 "0.5m"、数値化できない場合は "微弱" 等)
    height_label: str
    # 🌊 沖合観測 (VTSE52) かどうか。沿岸観測 (VTSE51) は False
    offshore: bool

    def to_dict(self) -> dict:
        return {
            "station": self.station,
            "observedAt": self.observed_at,
            "height": self.height,
            "heightLabel": self.height_label,
            "offshore": self.offshore,
        }


@dataclass
class TsunamiDraft:
    """津波イベントの下書き (Node 版 TsunamiDraft 相当)。

    📌 observations は観測情報 (VTSE51 / 52) の下書きだけが持ち、
    予報 (VTSE41) の下書きでは None として to_dict() に含めない
    (Node 版のオブジェクトがキーを持たないことと揃える)。
    """

    kind: str = field(default="tsunami")
    # 📌 同一視キー ("552:<発表時刻>")
    key: str = ""
    # 🕐 発表時刻 (P2P 表記)
    time: str = ""
    cancelled: bool = False
    grade: str = "Unknown"
    areas: list[TsunamiArea] = field(default_factory=list)
    # 🆔 気象庁イベント ID (DMDSS 経路のみが持つ)
    event_id: str | None = None
    # 🌊 津波の観測値 (VTSE51 / VTSE52 由来)
    observations: list[TsunamiObservation] | None = None

    def to_dict(self) -> dict:
        d: dict = {
            "kind": self.kind,
            "key": self.key,
            "time": self.time,
            "grade": self.grade,
            "cancelled": self.cancelled,
            "areas": [a.to_dict() for a in self.areas],
            "eventId": self.event_id,
        }
        if self.observations is not None:
            d["observations"] = [o.to_dict() for o in self.observations]
        return d


@dataclass
class TsunamiEvent(TsunamiDraft):
    """津波イベント (封筒つき。Node 版 TsunamiEvent 相当)。

    封筒フィールド (id / source / sources / received_at /
    updated_at) はハブのストアが割り当てるため、下書き
    (TsunamiDraft) には含まれない。
    """

    id: str = ""
    source: str = ""
    sources: tuple[str, ...] = ()
    received_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict:
        base = super().to_dict()
        d: dict = {
            "kind": base["kind"],
            "id": self.id,
            "key": base["key"],
            "source": self.source,
            "sources": list(self.sources),
            **{k: v for k, v in base.items() if k not in ("kind", "key")},
            "receivedAt": self.received_at,
            "updatedAt": self.updated_at,
        }
        return d


# 📦 DMDSS 経路が出す下書きの判別共用体 (Node 版 DmdssDraft 相当)
DmdssDraft = Union[DmdssEewDraft, DmdssQuakeDraft, TsunamiDraft]
