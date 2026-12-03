"""DMDSS (dmdata.jp) の電文変換 (Python 版)。

Node 版 aegis-lib-dmdss の convert.ts の移植。DMDATA API v2 の
WebSocket で届く気象庁防災情報XML電文を、共通フォーマット
(eew / quake / tsunami) へ変換する。接続そのものは ws.py の
領分で、ここは封筒のデコードと電文変換だけを行う。
対象区分は eew.forecast (緊急地震速報（予報）)、eew.warning
(緊急地震速報（警報）) と telegram.earthquake (地震津波情報) の
3つ。変換先のフィールド規則は P2P 経路にそろえ、同一地震が
両経路から届いても同一イベントとして統合されるようにする。

📌 Node 版との表現差 (再現しないもの):
- 地点 (points) の並び: Node 版は同震度内の地点名を
  localeCompare (ICU の日本語照合) で並べるが、標準ライブラリ
  には日本語照合が無いため、Python 版はコードポイント順で
  並べる。同震度内の地点の順序だけが食い違う場合がある
  (都道府県別 (prefScales) は47都道府県の閉じた集合のため、
  Node 実測の照合順を表として埋め込み完全一致させている)
- 時刻解釈: Node 版の Date は ISO でない緩い形式や月末の
  繰り越し (2月31日→3月3日) も解釈するが、Python 版は
  fromisoformat で解釈できる ISO 8601 のみを扱う。実電文の
  時刻はすべて ISO 8601 (JST オフセット付き) のため影響しない
"""

from __future__ import annotations

import base64
import binascii
import gzip
import re
import time as time_mod
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from aegis_lib_core import (
    XmlNode,
    child_of,
    child_text,
    descendants,
    depth_or_null,
    eew_base_key,
    num_or_null,
    rounded_coord_key,
)
from aegis_lib_foreign import QuakeLgArea, QuakeLgInfo, QuakeLgStation, QuakePoint, QuakePrefScale
from aegis_lib_wolfx import EewAreaArrival, format_p2p_time, wolfx_intensity_to_scale

from .telegram import TelegramParts, parse_telegram_parts
from .types import (
    DmdssEewAreaScale,
    DmdssEewDraft,
    DmdssQuakeDraft,
    TsunamiArea,
    TsunamiDraft,
    TsunamiObservation,
)

_JST = timezone(timedelta(hours=9))


# ------------------------------------------
# 📦 data メッセージの封筒と body のデコード
# ------------------------------------------
# 📌 DMDATA API v2 の WebSocket `data` メッセージ。body は format /
# compression / encoding の組み合わせで運ばれる: 対象電文 (XML) は
# gzip 圧縮 + base64 が基本形で、一部電文は非圧縮 (encoding は
# utf-8 または base64)
DmdssDataMessage = dict[str, Any]


def decode_dmdss_body(msg: DmdssDataMessage) -> str | None:
    """data メッセージの body を XML 文字列へ戻す。

    対応できない形式 (zip 圧縮など) は None を返し、呼び出し側が
    ログして読み飛ばす。
    """
    body = msg.get("body")
    if not isinstance(body, str):
        return None
    if msg.get("format") != "xml":
        return None
    if msg.get("encoding") == "base64":
        try:
            buf = base64.b64decode(body)
        except (binascii.Error, ValueError):
            return None
    else:
        # 📌 encoding が "utf-8" の場合と、欠けている場合 (非圧縮の平文扱い)
        buf = body.encode("utf-8")
    compression = msg.get("compression")
    if compression == "gzip":
        try:
            buf = gzip.decompress(buf)
        except OSError:
            return None
    elif compression:
        # ⚠️ zip 圧縮は標準ライブラリの単純な展開では扱わない。対象の
        # 地震・EEW・津波電文は気象庁の一覧表で gzip 側のため読み飛ばす
        return None
    return buf.decode("utf-8", errors="replace")


# ------------------------------------------
# 🧩 XML の小物
# ------------------------------------------
def _parse_iso(iso: str) -> datetime | None:
    """ISO 8601 を datetime へ。解釈できなければ None。

    オフセットが無い場合は JST として解釈する (Node 版の Date は
    ローカル時刻として解釈する。ハブは JST で動くため一致する)。
    """
    if not iso:
        return None
    try:
        d = datetime.fromisoformat(iso.strip())
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=_JST)
    return d


def _iso_to_p2p(iso: str) -> str:
    """ISO 8601 (JST オフセット付き) → P2P 表記 "yyyy/MM/dd HH:mm:ss"。"""
    d = _parse_iso(iso)
    return format_p2p_time(d) if d is not None else ""


_EVENT_ID_RE = re.compile(r"^([0-9]{4})([0-9]{2})([0-9]{2})([0-9]{2})([0-9]{2})([0-9]{2})$")


def _event_id_to_p2p_time(event_id: str) -> str:
    """JMA イベント ID (14桁 = 発生時刻) → P2P 表記の発生時刻。"""
    m = _EVENT_ID_RE.match(event_id.strip())
    if not m:
        return ""
    return f"{m.group(1)}/{m.group(2)}/{m.group(3)} {m.group(4)}:{m.group(5)}:{m.group(6)}"


_COORD_NUM_RE = re.compile(r"([+-][0-9]+(?:\.[0-9]+)?)")


def _parse_coordinate(text: str) -> tuple[float | None, float | None, float | None]:
    """ISO6709 形式の座標文字列 ("+32.3+130.5-10000/" 等) を分解する。

    第3要素は深さ (m、符号は基準面方向) なので絶対値を km へ直す。
    """
    nums = [float(x) for x in _COORD_NUM_RE.findall(text)]
    lat = nums[0] if len(nums) >= 1 else None
    lon = nums[1] if len(nums) >= 2 else None
    depth_km = depth_or_null(abs(nums[2]) / 1000) if len(nums) >= 3 else None
    return lat, lon, depth_km


@dataclass
class HypocenterInfo:
    """震源要素 (Body/Earthquake) の読み取り結果。"""

    name: str
    lat: float | None
    lon: float | None
    depth_km: float | None
    magnitude: float | None
    condition: str
    origin_iso: str


def _read_earthquake(body: XmlNode | None) -> HypocenterInfo | None:
    """Body/Earthquake (震源要素) を読む。要素が無ければ None。"""
    if body is None:
        return None
    eq = child_of(body, "Earthquake")
    if eq is None:
        return None
    hypo = child_of(eq, "Hypocenter")
    area = child_of(hypo, "Area") if hypo is not None else None
    coord_text = child_text(area, "Coordinate") if area is not None else ""
    lat, lon, depth_km = _parse_coordinate(coord_text)
    mag_el = child_of(eq, "Magnitude")
    mag = num_or_null(mag_el.text.strip()) if mag_el is not None else None
    return HypocenterInfo(
        name=child_text(area, "Name") if area is not None else "",
        lat=lat,
        lon=lon,
        depth_km=depth_km,
        # 📌 P2P 経路と同じく、負のマグニチュードは欠測として None にする
        magnitude=mag if mag is not None and mag >= 0 else None,
        condition=child_text(eq, "Condition"),
        origin_iso=child_text(eq, "OriginTime"),
    )


def _comment_text(comments: XmlNode | None, name: str) -> str:
    """Comments 内のコメント文を取り出す。

    Text 子要素がある形と、要素自体が本文の形の両方に対応する。
    """
    if comments is None:
        return ""
    el = child_of(comments, name)
    if el is None:
        return ""
    return child_text(el, "Text") or el.text.strip()


def _is_normal_status(parts: TelegramParts) -> bool:
    """訓練・試験電文 (Control/Status が「通常」以外) は取り込まない。"""
    control = child_of(parts.root, "Control")
    status = child_text(control, "Status") if control is not None else ""
    return status == "" or status == "通常"


def dmdss_telegram_status(xml: str) -> str | None:
    """電文の Control/Status をそのまま返す (判断記録 37)。

    取得層が「変換器が None を返した理由」を切り分けるための
    読み取り専用ヘルパー: Status が通常以外 (訓練・試験) なら
    正当な無ドラフト、通常なのに変換できない場合は形式異常。
    XML 自体が解釈できなければ None を返す。
    """
    parts = parse_telegram_parts(xml)
    if parts is None:
        return None
    control = child_of(parts.root, "Control")
    return child_text(control, "Status") if control is not None else ""


def _head_event_id(parts: TelegramParts) -> str:
    """Head の EventID (JMA イベント ID) を取り出す。"""
    head = child_of(parts.root, "Head")
    return child_text(head, "EventID") if head is not None else ""


def _head_serial(parts: TelegramParts) -> int | None:
    """Head の Serial (報番号) を取り出す。"""
    head = child_of(parts.root, "Head")
    if head is None:
        return None
    v = num_or_null(child_text(head, "Serial"))
    if v is None:
        return None
    return int(v) if float(v).is_integer() else v  # type: ignore[return-value]


def _parse_forecast_lg_int(node: XmlNode | None) -> dict | None:
    """ForecastLgInt (予想長周期地震動階級) を読む。

    From / To は震度階級の文字列表ではなく、長周期地震動階級
    そのものの素の整数 (1〜4) として読む。From が 1〜4 で読め
    なければ全体を None とし、To が読めなければ None (下限のみ判明)。
    """
    if node is None:
        return None
    from_v = num_or_null(child_text(node, "From"))
    if from_v is None or not float(from_v).is_integer() or from_v < 1 or from_v > 4:
        return None
    to_v = num_or_null(child_text(node, "To"))
    to = int(to_v) if to_v is not None and float(to_v).is_integer() and 1 <= to_v <= 4 else None
    return {"from": int(from_v), "to": to}


def _first_kind_name(node: XmlNode) -> str:
    """Intensity/Forecast の Area / Pref 直下にある Category/Kind/Name。"""
    category = child_of(node, "Category")
    kind = child_of(category, "Kind") if category is not None else None
    return child_text(kind, "Name") if kind is not None else ""


# ------------------------------------------
# 🚨 緊急地震速報 (VXSE43 警報 / VXSE45 地震動予報) → eew
# ------------------------------------------
def parse_dmdss_eew(xml: str, telegram_type: str) -> DmdssEewDraft | None:
    """EEW 電文を下書きへ変換する。

    VXSE45 は現行の予報電文 (旧 VXSE44 は終了し、予想震度と長周期
    地震動階級を持つ VXSE45 へ置き換わった)。両形式とも Body の
    構造 (Earthquake + Intensity/Forecast) は共通のため同じ変換を
    使う。警報判定は、電文種別 (VXSE43) と、地域ごとの
    Category/Kind/Name (「緊急地震速報 (警報)」) の両方から行う。
    """
    parts = parse_telegram_parts(xml)
    if parts is None or not _is_normal_status(parts):
        return None
    event_id = _head_event_id(parts)
    serial = _head_serial(parts)
    announced = _iso_to_p2p(parts.report_date_time)
    if not announced:
        return None
    eq = _read_earthquake(parts.body)
    origin_time = (
        (_iso_to_p2p(eq.origin_iso) if eq is not None and eq.origin_iso else "")
        or _event_id_to_p2p_time(event_id)
        or announced
    )
    cancel = parts.info_type == "取消"

    # 🗺 予想震度 (Intensity/Forecast) を府県・地域単位で読む
    prefs: list[str] = []
    area_arrivals: list[EewAreaArrival] = []
    area_scales: list[DmdssEewAreaScale] = []
    is_warn = telegram_type == "VXSE43" or "警報" in parts.control_title
    est_scale = -1
    intensity = child_of(parts.body, "Intensity") if parts.body is not None else None
    forecast = child_of(intensity, "Forecast") if intensity is not None else None
    # 📳 予想長周期地震動階級のイベント最大 (Forecast 直下の ForecastLgInt)
    lg_forecast: dict | None = None
    if forecast is not None:
        lg_forecast = _parse_forecast_lg_int(child_of(forecast, "ForecastLgInt"))
        for pref in [c for c in forecast.children if c.name == "Pref"]:
            pref_name = child_text(pref, "Name")
            if pref_name and pref_name not in prefs:
                prefs.append(pref_name)
            # 📳 府県直下に ForecastLgInt がある電文では、区域側に無い場合の
            # 代替として使う (区域側があれば区域側を優先する)
            pref_lg = _parse_forecast_lg_int(child_of(pref, "ForecastLgInt"))
            earliest_arrival = ""
            for area in [c for c in pref.children if c.name == "Area"]:
                area_name = child_text(area, "Name")
                kind = _first_kind_name(area)
                if "警報" in kind:
                    is_warn = True
                fi = child_of(area, "ForecastInt")
                from_v = wolfx_intensity_to_scale(child_text(fi, "From")) if fi is not None else -1
                to_raw = wolfx_intensity_to_scale(child_text(fi, "To")) if fi is not None else -1
                if from_v > est_scale:
                    est_scale = from_v
                if pref_name and area_name and from_v > 0:
                    # 📳 区域ごとの予想長周期地震動階級 (ForecastInt と並ぶ
                    # ForecastLgInt)。無い区域は None を明示する
                    lg = _parse_forecast_lg_int(child_of(area, "ForecastLgInt"))
                    if lg is None:
                        lg = pref_lg
                    area_scales.append(
                        DmdssEewAreaScale(
                            pref=pref_name,
                            name=area_name,
                            scale=from_v,
                            scale_to=to_raw if to_raw > 0 else None,
                            lg_from=lg["from"] if lg is not None else None,
                            lg_to=lg["to"] if lg is not None else None,
                        )
                    )
                arrival = _iso_to_p2p(child_text(area, "ArrivalTime"))
                if arrival and (not earliest_arrival or arrival < earliest_arrival):
                    earliest_arrival = arrival
            if pref_name and earliest_arrival:
                area_arrivals.append(EewAreaArrival(pref=pref_name, arrival_time=earliest_arrival))
        # 📌 地域別が無い電文では Forecast 直下の ForecastInt を代表値にする
        if est_scale < 0:
            fi = child_of(forecast, "ForecastInt")
            if fi is not None:
                est_scale = wolfx_intensity_to_scale(child_text(fi, "From"))

    lat = eq.lat if eq is not None else None
    lon = eq.lon if eq is not None else None
    hypocenter = (eq.name if eq is not None else "") or "不明"
    base_key = eew_base_key(event_id or None, origin_time, rounded_coord_key(lat, lon), hypocenter)
    return DmdssEewDraft(
        kind="eew",
        # 📌 key は P2P / Wolfx 経路と完全に同じ規則 (取消時のみ "-cancel")
        key=base_key + ("-cancel" if cancel else ""),
        base_key=base_key,
        time=announced,
        # 🕐 発表時刻の明示フィールド (判断記録 25)。time と同値
        announced_time=announced,
        origin_time=origin_time,
        serial=serial,
        event_id=event_id or None,
        hypocenter=hypocenter,
        lat=lat,
        lon=lon,
        depth_km=eq.depth_km if eq is not None else None,
        # 📌 Wolfx 経路と同じく、正の値のときだけ推定マグニチュードとする
        est_magnitude=eq.magnitude if eq is not None and eq.magnitude is not None and eq.magnitude > 0 else None,
        est_scale=est_scale,
        is_warn=is_warn,
        # 📌 XML には最終報フラグが無いため P2P 556 経路と同じく False。
        # 終端は取消電文 (cancel) で表す
        is_final=False,
        cancel=cancel,
        is_assumption="仮定震源要素" in (eq.condition if eq is not None else ""),
        prefs=prefs[:6],
        area_arrivals=area_arrivals,
        area_scales=area_scales,
        lg_forecast=lg_forecast,
    )


# ------------------------------------------
# 🌋 地震情報 (VXSE51 震度速報 / VXSE52 震源 / VXSE53 震源・震度) → quake
# ------------------------------------------
@dataclass
class QuakeTelegramPart:
    """電文1件を部品として読んだ結果 (同一 EventID の複数電文を蓄積側で統合する)。"""

    # 📌 報の完全さ: 1=震度速報 / 2=震源 / 3=震源・震度 / 4=詳細 (観測点あり)
    type_rank: int
    issue_type: str
    report_iso: str
    info_type: str
    eq: HypocenterInfo | None
    max_scale: int
    points: list[QuakePoint] = field(default_factory=list)
    forecast_comment: str = ""
    free_form_comment: str = ""
    # 📳 長周期地震動の観測情報 (VXSE62 のみ。それ以外は None)
    lg: QuakeLgInfo | None = None


def _lg_int_or_null(text: str) -> int | None:
    """長周期地震動階級 (素の整数 1〜4) を読む。範囲外・欠落は None。

    震度階級の文字列変換 (wolfx_intensity_to_scale) は使わない。
    """
    v = num_or_null(text)
    if v is None or not float(v).is_integer() or v < 1 or v > 4:
        return None
    return int(v)


def _parse_lg_observation(observation: XmlNode | None) -> QuakeLgInfo | None:
    """VXSE62 (長周期地震動に関する観測情報) の Observation を読む。

    構造は VXSE53 と同じ Intensity/Observation で、MaxLgInt (全体) と
    LgCategory を持ち、Pref / Area ごとの MaxLgInt、観測点ごとの
    LgInt (任意で周期別 LgIntPerPeriod) が並ぶ。長周期の観測点は
    震度観測点の部分集合のため、points へは混ぜず lg.stations として
    別に保持する。
    """
    if observation is None:
        return None
    max_lg_int = _lg_int_or_null(child_text(observation, "MaxLgInt"))
    if max_lg_int is None:
        return None
    category = num_or_null(child_text(observation, "LgCategory"))
    areas: list[QuakeLgArea] = []
    stations: list[QuakeLgStation] = []
    for pref in [c for c in observation.children if c.name == "Pref"]:
        pref_name = child_text(pref, "Name")
        if not pref_name:
            continue
        # 📌 Pref 直下の MaxLgInt は区域が無い場合の府県代表として保持する
        pref_max = _lg_int_or_null(child_text(pref, "MaxLgInt"))
        saw_area = False
        for area in [c for c in pref.children if c.name == "Area"]:
            area_name = child_text(area, "Name")
            area_max = _lg_int_or_null(child_text(area, "MaxLgInt"))
            if area_name and area_max is not None:
                areas.append(QuakeLgArea(pref=pref_name, name=area_name, max_lg_int=area_max))
                saw_area = True
            for st in descendants(area, "IntensityStation"):
                st_name = child_text(st, "Name")
                # 📌 LgIntPerPeriod (周期別の内訳) は任意要素であり、観測点の
                # 代表値は LgInt そのもののため内訳は保持しない
                st_lg = _lg_int_or_null(child_text(st, "LgInt"))
                if st_name and st_lg is not None:
                    stations.append(QuakeLgStation(name=st_name, lg_int=st_lg))
        if not saw_area and pref_max is not None:
            areas.append(QuakeLgArea(pref=pref_name, name=pref_name, max_lg_int=pref_max))
    return QuakeLgInfo(max_lg_int=max_lg_int, category=category, areas=areas, stations=stations)


def merge_lg_infos(a: QuakeLgInfo | None, b: QuakeLgInfo | None) -> QuakeLgInfo | None:
    """複数報の長周期観測情報を統合する。

    最大階級を残し、区域・観測点は和集合で最大を取る。どちらか
    一方しか無ければそのまま返す。
    """
    if a is None:
        return b
    if b is None:
        return a
    areas: dict[str, QuakeLgArea] = {}
    for x in [*a.areas, *b.areas]:
        k = f"{x.pref}|{x.name}"
        prev = areas.get(k)
        if prev is None or x.max_lg_int > prev.max_lg_int:
            areas[k] = x
    stations: dict[str, QuakeLgStation] = {}
    for x in [*a.stations, *b.stations]:
        prev = stations.get(x.name)
        if prev is None or x.lg_int > prev.lg_int:
            stations[x.name] = x
    winner = b if b.max_lg_int > a.max_lg_int else a
    category = winner.category if winner.category is not None else (b.category if winner is a else a.category)
    return QuakeLgInfo(
        max_lg_int=max(a.max_lg_int, b.max_lg_int),
        category=category,
        areas=list(areas.values()),
        stations=list(stations.values()),
    )


def parse_dmdss_quake_part(xml: str, telegram_type: str) -> QuakeTelegramPart | None:
    """地震電文1件を部品として読む。"""
    parts = parse_telegram_parts(xml)
    if parts is None or not _is_normal_status(parts):
        return None
    eq = _read_earthquake(parts.body)
    intensity = child_of(parts.body, "Intensity") if parts.body is not None else None
    observation = child_of(intensity, "Observation") if intensity is not None else None
    is_lg_telegram = telegram_type == "VXSE62"
    lg = _parse_lg_observation(observation) if is_lg_telegram else None
    points: list[QuakePoint] = []
    has_stations = False
    if observation is not None and not is_lg_telegram:
        for pref in [c for c in observation.children if c.name == "Pref"]:
            pref_name = child_text(pref, "Name")
            if not pref_name:
                continue
            for area in [c for c in pref.children if c.name == "Area"]:
                area_name = child_text(area, "Name")
                area_scale = wolfx_intensity_to_scale(child_text(area, "MaxInt"))
                if area_name and area_scale > 0:
                    points.append(QuakePoint(pref=pref_name, name=area_name, scale=area_scale, is_area=True))
                for st in descendants(area, "IntensityStation"):
                    st_name = child_text(st, "Name")
                    st_scale = wolfx_intensity_to_scale(child_text(st, "Int"))
                    if st_name and st_scale > 0:
                        points.append(QuakePoint(pref=pref_name, name=st_name, scale=st_scale, is_area=False))
                        has_stations = True
    if telegram_type == "VXSE62":
        # 📌 VXSE62 は震源・震度の続報として届く観測情報であり、代表報の
        # 選定では震源報 (VXSE52) と同格に置く (震源・震度詳細報には劣後する)
        type_rank = 2
        issue_type = "ScaleAndDestination"
    elif telegram_type == "VXSE51":
        type_rank = 1
        issue_type = "ScalePrompt"
    elif telegram_type == "VXSE52":
        type_rank = 2
        issue_type = "Destination"
    else:
        # VXSE53: 観測点 (IntensityStation) を含めば詳細報として扱う
        type_rank = 4 if has_stations else 3
        issue_type = "DetailScale" if has_stations else "ScaleAndDestination"
    comments = child_of(parts.body, "Comments") if parts.body is not None else None
    return QuakeTelegramPart(
        type_rank=type_rank,
        issue_type=issue_type,
        report_iso=parts.report_date_time,
        info_type=parts.info_type,
        eq=eq,
        max_scale=wolfx_intensity_to_scale(child_text(observation, "MaxInt")) if observation is not None else -1,
        points=points,
        forecast_comment=_comment_text(comments, "ForecastComment"),
        free_form_comment=_comment_text(comments, "FreeFormComment"),
        lg=lg,
    )


def tsunami_kind_from_comment(text: str) -> str:
    """津波の有無・程度を ForecastComment の定型文から判定する。

    ⚠️ P2P 経路では JMA の分類値がそのまま来るが、XML では本文の
    文面から推定するしかない。実電文での検証は残タスク。
    """
    if not text:
        return "Unknown"
    # 📌 「若干の海面変動」の定型文にも「被害の心配はありません」が
    # 含まれるため、こちらを先に判定する
    if "若干の海面変動" in text:
        return "Forecast"
    if "心配はありません" in text:
        return "None"
    if "調査中" in text:
        return "Checking"
    if "大津波警報" in text or "津波警報" in text:
        return "Warning"
    if "津波注意報" in text:
        return "Advisory"
    return "Unknown"


# 📌 都道府県の並び順: Node 版の localeCompare (ICU の日本語照合) を
# Node 実機で実測した47都道府県の照合順。prefScales の同震度時の
# 並びを Node 版と完全一致させるための閉じた表 (対象は47都道府県のみ)
_PREF_JA_ORDER = [
    "愛知県", "愛媛県", "茨城県", "岡山県", "沖縄県", "岩手県", "岐阜県", "宮崎県", "宮城県", "京都府",
    "熊本県", "群馬県", "広島県", "香川県", "高知県", "佐賀県", "埼玉県", "三重県", "山形県", "山口県",
    "山梨県", "滋賀県", "鹿児島県", "秋田県", "新潟県", "神奈川県", "青森県", "静岡県", "石川県", "千葉県",
    "大阪府", "大分県", "長崎県", "長野県", "鳥取県", "島根県", "東京都", "徳島県", "栃木県", "奈良県",
    "富山県", "福井県", "福岡県", "福島県", "兵庫県", "北海道", "和歌山県",
]
_PREF_JA_RANK = {name: i for i, name in enumerate(_PREF_JA_ORDER)}


def _pref_sort_key(pref: str) -> tuple[int, str]:
    return (_PREF_JA_RANK.get(pref, len(_PREF_JA_ORDER)), pref)


@dataclass
class _QuakeGroup:
    parts: list[QuakeTelegramPart] = field(default_factory=list)
    updated_at: float = 0.0


class DmdssQuakeAccumulator:
    """同一 EventID の地震電文を蓄積し、1件の quake ドラフトへ統合する。

    震度速報→震源→震源・震度の順に届く電文をまたいで観測点を
    合体させるために必要 (P2P 経路は API 側が履歴をまとめて返す
    ため不要だったが、電文プッシュでは自前で持つ)。統合規則は
    P2P の buildQuakeEvent と同じ。
    """

    def __init__(self, max_groups: int = 200, ttl_ms: float = 3 * 60 * 60 * 1000) -> None:
        self._groups: dict[str, _QuakeGroup] = {}
        self._max_groups = max_groups
        self._ttl_ms = ttl_ms

    def ingest(self, xml: str, telegram_type: str, now: float | None = None) -> DmdssQuakeDraft | None:
        """電文1件を取り込み、統合済みドラフトを返す。対象外は None。

        now はミリ秒 (Node 版の Date.now() と同じ単位)。
        """
        if now is None:
            now = time_mod.time() * 1000
        parts0 = parse_telegram_parts(xml)
        if parts0 is None:
            return None
        part = parse_dmdss_quake_part(xml, telegram_type)
        if part is None:
            return None
        event_id = _head_event_id(parts0)
        group_key = (
            event_id
            or f"{part.eq.origin_iso if part.eq is not None else ''}|{part.eq.name if part.eq is not None else ''}|{parts0.report_date_time}"
        )
        group = self._groups.get(group_key)
        if group is None:
            group = _QuakeGroup()
            self._groups[group_key] = group
        group.parts.append(part)
        group.updated_at = now
        self._prune(now)
        return self._build(group.parts, event_id or None)

    def _prune(self, now: float) -> None:
        """TTL 超過と件数超過のグループを落とす。"""
        for k in [k for k, g in self._groups.items() if now - g.updated_at > self._ttl_ms]:
            del self._groups[k]
        while len(self._groups) > self._max_groups:
            oldest = next(iter(self._groups), None)
            if oldest is None:
                break
            del self._groups[oldest]

    def _build(self, parts: list[QuakeTelegramPart], event_id: str | None) -> DmdssQuakeDraft | None:
        """蓄積した部品群から統合済みドラフトを作る。"""
        # 📌 最も内容の揃った電文を代表にする (P2P の primary 選定と同じ規則)
        primary = sorted(parts, key=lambda p: -p.type_rank)[0]
        eq = next((p.eq for p in reversed(parts) if p.eq is not None), None)
        # 📌 震度速報 (VXSE51) は震源要素を持たないため、発生時刻はイベント
        # ID (発生時刻そのもの) から復元する
        origin_time = (
            _iso_to_p2p(eq.origin_iso) if eq is not None and eq.origin_iso else ""
        ) or _event_id_to_p2p_time(event_id or "")
        if not origin_time:
            return None
        announced_time = _iso_to_p2p(primary.report_iso)
        report_times = sorted(t for t in (_iso_to_p2p(p.report_iso) for p in parts) if t)
        latest_report = report_times[-1] if report_times else announced_time

        # 🗺 観測点は (府県|地点名|地域か) で重ね、最大震度を残す (P2P と同じ)
        point_map: dict[str, QuakePoint] = {}
        for part in parts:
            for pt in part.points:
                k = f"{pt.pref}|{pt.name}|{'a' if pt.is_area else 's'}"
                prev = point_map.get(k)
                if prev is None or pt.scale > prev.scale:
                    point_map[k] = pt
        # 📌 並びは震度降順 → 地点名順。Node 版の地点名順は日本語照合の
        # ため、Python 版はコードポイント順になる (表現差。冒頭参照)
        points = sorted(point_map.values(), key=lambda p: p.name)
        points = sorted(points, key=lambda p: -p.scale)
        # 📌 代表地点は最大震度の中から観測点を優先する (P2P と同じ規則)
        at_max = [p for p in points if p.scale == (points[0].scale if points else -1)]
        top_point = next((p for p in at_max if not p.is_area), at_max[0] if at_max else None)
        pref_map: dict[str, float] = {}
        for pt in points:
            if pt.scale > pref_map.get(pt.pref, 0):
                pref_map[pt.pref] = pt.scale
        pref_list = sorted(pref_map.items(), key=lambda kv: _pref_sort_key(kv[0]))
        pref_list = sorted(pref_list, key=lambda kv: -kv[1])
        pref_scales = [QuakePrefScale(pref=pref, scale=scale) for pref, scale in pref_list]
        max_scale = max([-1, *[p.max_scale for p in parts], *[p.scale for p in points]])

        # 🌍 国外地震の推定: 観測点が無く、震央が日本の範囲の外にあるもの
        foreign = (
            len(points) == 0
            and eq is not None
            and eq.lat is not None
            and eq.lon is not None
            and (eq.lat < 24 or eq.lat > 46 or eq.lon < 122 or eq.lon > 150)
        )
        hypocenter = (eq.name if eq is not None else "") or "不明"
        coord_key = rounded_coord_key(eq.lat if eq is not None else None, eq.lon if eq is not None else None)
        key = f"551:{origin_time}|{coord_key}" if coord_key else f"551:{origin_time}|{hypocenter}"
        # 📳 長周期観測情報は VXSE62 の部品だけが持つ。複数報があれば統合する
        lg: QuakeLgInfo | None = None
        for p in parts:
            lg = merge_lg_infos(lg, p.lg)
        free_form = next((p.free_form_comment for p in reversed(parts) if p.free_form_comment), "")
        # 🌊 津波の見通しは、確定した値を持つ電文を優先する (P2P と同じ規則)
        determined = next(
            (
                p
                for p in reversed(parts)
                if tsunami_kind_from_comment(p.forecast_comment) not in ("Checking", "Unknown")
            ),
            None,
        )
        tsunami_kind = tsunami_kind_from_comment(
            determined.forecast_comment if determined is not None else primary.forecast_comment
        )
        return DmdssQuakeDraft(
            kind="quake",
            key=key,
            time=latest_report if foreign else origin_time,
            # 📌 電文 ID は JMA イベント ID (P2P 経路の P2P 電文 ID とは別体系。
            # 同一視はキー側で行うため、ここは由来が分かる値をそのまま持つ)
            telegram_id=event_id or "",
            issue_type="Foreign" if foreign else primary.issue_type,
            issue_correct=primary.info_type,
            foreign=foreign,
            # 🕐 発生時刻の明示フィールド (判断記録 25): 経路・国内外を
            # 問わず常に持つ。国内では time と同値
            origin_time=origin_time,
            announced_time=announced_time,
            hypocenter=hypocenter,
            lat=eq.lat if eq is not None else None,
            lon=eq.lon if eq is not None else None,
            depth_km=eq.depth_km if eq is not None else None,
            magnitude=eq.magnitude if eq is not None else None,
            max_scale=max_scale,
            points=points,
            top_point=top_point.name if top_point is not None else None,
            top_point_is_area=top_point.is_area if top_point is not None else False,
            pref_scales=pref_scales,
            tsunami_kind=tsunami_kind,
            tsunami_text=free_form or None,
            lg=lg,
        )


# ------------------------------------------
# 🌊 津波警報・注意報・予報 (VTSE41) → tsunami
# ------------------------------------------
# 📌 グレードの順位 (最上位グレードの判定用)
_TSUNAMI_GRADE_RANK = {"MajorWarning": 3, "Warning": 2, "Watch": 1}


def _tsunami_grade_of(kind_name: str) -> str:
    """区域ごとの種別名 → grade 表記。

    津波予報 (若干の海面変動) は P2P の grade 段階に無いため
    "Forecast" とし、最上位 grade の判定では段階外 (Unknown 相当)
    として扱う。
    """
    if "大津波警報" in kind_name:
        return "MajorWarning"
    if "津波警報" in kind_name:
        return "Warning"
    if "津波注意報" in kind_name:
        return "Watch"
    if "津波予報" in kind_name:
        return "Forecast"
    return "Unknown"


def _js_num_str(v: float) -> str:
    """JavaScript の数値→文字列変換 (例: 1 → "1"、0.5 → "0.5")。"""
    if float(v).is_integer() and abs(v) < 1e21:
        return str(int(v))
    return repr(float(v))


def parse_dmdss_tsunami(xml: str) -> TsunamiDraft | None:
    """津波電文を下書きへ変換する。発表日時が読めなければ None。"""
    parts = parse_telegram_parts(xml)
    if parts is None or not _is_normal_status(parts):
        return None
    time_s = _iso_to_p2p(parts.report_date_time)
    if not time_s:
        return None
    tsunami = child_of(parts.body, "Tsunami") if parts.body is not None else None
    forecast = child_of(tsunami, "Forecast") if tsunami is not None else None
    areas: list[TsunamiArea] = []
    if forecast is not None:
        # 📌 実電文の構造は Forecast/Item の繰り返しで、Area・Category・
        # FirstHeight・MaxHeight はすべて Item の子 (2026-11-30 の実電文
        # で確認、判断記録 17)
        for item in [c for c in forecast.children if c.name == "Item"]:
            area = child_of(item, "Area")
            name = child_text(area, "Name") if area is not None else ""
            if not name:
                continue
            grade = _tsunami_grade_of(_first_kind_name(item))
            first_height = child_of(item, "FirstHeight")
            arrival_iso = child_text(first_height, "ArrivalTime") if first_height is not None else ""
            arrival = _iso_to_p2p(arrival_iso) if arrival_iso else ""
            condition = child_text(first_height, "Condition") if first_height is not None else ""
            # 📏 高さは MaxHeight の子が本形。実電文の要素名は TsunamiHeight
            # (当初想定した Height ではない。判断記録 17)
            max_height = child_of(item, "MaxHeight")
            height = None
            if max_height is not None:
                height = child_of(max_height, "TsunamiHeight")
                if height is None:
                    height = child_of(max_height, "Height")
            areas.append(
                TsunamiArea(
                    name=name,
                    grade=grade,
                    # 📌 P2P 経路と同じく到達時刻は "HH:MM" 表記にする
                    arrival_label=arrival[11:16] if arrival else None,
                    first_height_condition=condition or None,
                    # 📏 予想高は description 属性 ("1m" 等) をラベルに、要素値を数値に
                    max_height_label=(height.attrs.get("description") or None) if height is not None else None,
                    max_height_value=num_or_null(height.text.strip()) if height is not None else None,
                )
            )
    grade = "Unknown"
    for a in areas:
        if _TSUNAMI_GRADE_RANK.get(a.grade, 0) > _TSUNAMI_GRADE_RANK.get(grade, 0):
            grade = a.grade
    # 📌 解除の判定: 取消電文、または全区域が津波予報で見出し・標題に
    # 「解除」を含むもの
    all_forecast = len(areas) > 0 and all(a.grade == "Forecast" for a in areas)
    cancelled = parts.info_type == "取消" or (
        all_forecast and ("解除" in parts.headline_text or "解除" in parts.control_title)
    )
    return TsunamiDraft(
        kind="tsunami",
        # 📌 キーは発表時刻ベース (P2P の電文 ID とは一致しないため、ストア側で
        # 発表時刻+区域名による経路間の同一視を行う)
        key=f"552:{time_s}",
        time=time_s,
        grade=grade,
        cancelled=cancelled,
        areas=areas,
        # 🆔 観測情報 (VTSE51 / VTSE52) との同一視に使う気象庁イベント ID
        event_id=_head_event_id(parts) or None,
    )


# ------------------------------------------
# 🌊 津波観測情報 (VTSE51 沿岸 / VTSE52 沖合) → tsunami (観測値)
# ------------------------------------------
def parse_dmdss_tsunami_observation(xml: str, telegram_type: str) -> TsunamiDraft | None:
    """津波観測情報を下書きへ変換する。

    予報電文 (VTSE41) の姉妹変換。観測値は予報と同じ TsunamiEvent
    へ統合される (同一視は気象庁イベント ID) ため、下書きの areas
    は空・grade は "Unknown" とし、観測値だけを observations に
    持つ。観測の構造は Tsunami/Observation/Item で、Area の下
    (または Item 直下) に Station が並び、高さは MaxHeight /
    FirstHeight の TsunamiHeight 要素が持つ (VTSE41 と同じ作法)。
    """
    parts = parse_telegram_parts(xml)
    if parts is None or not _is_normal_status(parts):
        return None
    time_s = _iso_to_p2p(parts.report_date_time)
    if not time_s:
        return None
    offshore = telegram_type == "VTSE52"
    tsunami = child_of(parts.body, "Tsunami") if parts.body is not None else None
    observation = child_of(tsunami, "Observation") if tsunami is not None else None
    observations: list[TsunamiObservation] = []
    if observation is not None:
        for item in [c for c in observation.children if c.name == "Item"]:
            for station in descendants(item, "Station"):
                name = child_text(station, "Name")
                if not name:
                    continue
                first_height = child_of(station, "FirstHeight")
                max_height = child_of(station, "MaxHeight")
                height_el = None
                if max_height is not None:
                    height_el = child_of(max_height, "TsunamiHeight")
                    if height_el is None:
                        height_el = child_of(max_height, "Height")
                if height_el is None and first_height is not None:
                    height_el = child_of(first_height, "TsunamiHeight")
                    if height_el is None:
                        height_el = child_of(first_height, "Height")
                height = num_or_null(height_el.text.strip()) if height_el is not None else None
                observed_iso = child_text(first_height, "ArrivalTime") if first_height is not None else ""
                height_label = (
                    (height_el.attrs.get("description") if height_el is not None else None)
                    or (_js_num_str(height) + "m" if height is not None else "")
                    or (child_text(first_height, "Condition") if first_height is not None else "")
                )
                observations.append(
                    TsunamiObservation(
                        station=name,
                        observed_at=_iso_to_p2p(observed_iso) or time_s,
                        height=height,
                        height_label=height_label,
                        offshore=offshore,
                    )
                )
    return TsunamiDraft(
        kind="tsunami",
        key=f"552:{time_s}",
        time=time_s,
        grade="Unknown",
        cancelled=False,
        areas=[],
        event_id=_head_event_id(parts) or None,
        observations=observations,
    )


# ------------------------------------------
# 🎛 電文種別 → 変換先の対応 (ws.py の振り分け用)
# ------------------------------------------
DMDSS_TELEGRAM_TYPES = {
    "eew": ["VXSE43", "VXSE45"],
    "quake": ["VXSE51", "VXSE52", "VXSE53", "VXSE62"],
    "tsunami": ["VTSE41", "VTSE51", "VTSE52"],
}
