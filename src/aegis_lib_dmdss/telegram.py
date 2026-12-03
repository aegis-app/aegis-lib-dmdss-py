"""気象庁電文 (Report) の共通部 (Python 版)。

Node 版 aegis-lib-dmdss の telegram.ts の移植。気象庁電文は
Control (伝送情報) / Head (見出し) / Body (本文) の3部構成で
全ドメイン共通。Headline の Information は type 属性ごとに
Item (Kind + Areas) を持ち、ドメインごとの対象・種別はここから取る。

📌 本モジュールは電文共通部の正を aegis-lib-jma-xml (Stage 5)
へ置く計画 (SPLIT-PLAN §6) だが、Stage 4 時点では未分離のため
本パッケージ内に複製を保持する (Node 版と同じ扱い。汎用 XML
パーサ自体は aegis-lib-core が正)。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from aegis_lib_core import XmlNode, child_of, child_text, parse_xml


@dataclass
class HeadlineItem:
    """Headline の Information 1件分の Item。"""

    kind_name: str
    kind_code: str
    kind_condition: str
    kind_status: str
    areas: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "kindName": self.kind_name,
            "kindCode": self.kind_code,
            "kindCondition": self.kind_condition,
            "kindStatus": self.kind_status,
            "areas": [dict(a) for a in self.areas],
        }


@dataclass
class HeadlineInfo:
    """Headline の Information (type 属性つき)。"""

    type: str
    items: list[HeadlineItem] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"type": self.type, "items": [i.to_dict() for i in self.items]}


@dataclass
class TelegramParts:
    """電文を共通部へ分解した結果。"""

    root: XmlNode
    control_title: str
    editorial_office: str
    publishing_office: str
    head_title: str
    report_date_time: str
    valid_date_time: str | None
    info_type: str
    headline_text: str
    headline_infos: list[HeadlineInfo] = field(default_factory=list)
    body: XmlNode | None = None


def parse_telegram_parts(xml: str) -> TelegramParts | None:
    """電文 XML を共通部へ分解する。Report でなければ None。"""
    root = parse_xml(xml)
    if root is None or root.name != "Report":
        return None
    control = child_of(root, "Control")
    head = child_of(root, "Head")
    if control is None or head is None:
        return None
    headline = child_of(head, "Headline")
    headline_infos: list[HeadlineInfo] = []
    if headline is not None:
        for info in [c for c in headline.children if c.name == "Information"]:
            items: list[HeadlineItem] = []
            for item in [c for c in info.children if c.name == "Item"]:
                kind = child_of(item, "Kind")
                areas_node = child_of(item, "Areas")
                areas: list[dict[str, str]] = []
                if areas_node is not None:
                    for a in [c for c in areas_node.children if c.name == "Area"]:
                        entry = {"name": child_text(a, "Name"), "code": child_text(a, "Code")}
                        if entry["name"]:
                            areas.append(entry)
                items.append(
                    HeadlineItem(
                        kind_name=child_text(kind, "Name") if kind is not None else "",
                        kind_code=child_text(kind, "Code") if kind is not None else "",
                        kind_condition=child_text(kind, "Condition") if kind is not None else "",
                        kind_status=child_text(kind, "Status") if kind is not None else "",
                        areas=areas,
                    )
                )
            headline_infos.append(HeadlineInfo(type=info.attrs.get("type", ""), items=items))
    valid = child_text(head, "ValidDateTime")
    return TelegramParts(
        root=root,
        control_title=child_text(control, "Title"),
        editorial_office=child_text(control, "EditorialOffice"),
        publishing_office=child_text(control, "PublishingOffice"),
        head_title=child_text(head, "Title"),
        report_date_time=child_text(head, "ReportDateTime"),
        valid_date_time=valid if valid else None,
        info_type=child_text(head, "InfoType"),
        headline_text=child_text(headline, "Text") if headline is not None else "",
        headline_infos=headline_infos,
        body=child_of(root, "Body"),
    )
