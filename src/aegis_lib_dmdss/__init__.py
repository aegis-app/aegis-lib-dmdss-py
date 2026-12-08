"""aegis-lib-dmdss (Python 版): DMDSS (dmdata) 経路 (EEW・地震・津波) の取り込みライブラリ。

Node 版 aegis-lib-dmdss の Python 移植。公開 API は Node 版の
index.ts (types / telegram / convert / ws の全公開) と揃え、
同一フィクスチャに対する出力の一致を契約テストで固定している。
WebSocket は接続自体ではなくメッセージ処理
(DmdssMessageHandler) として提供する。
"""

from .convert import (
    DMDSS_TELEGRAM_TYPES,
    DmdssDataMessage,
    DmdssQuakeAccumulator,
    HypocenterInfo,
    QuakeTelegramPart,
    decode_dmdss_body,
    dmdss_telegram_status,
    merge_lg_infos,
    parse_dmdss_eew,
    parse_dmdss_quake_part,
    parse_dmdss_tsunami,
    parse_dmdss_tsunami_observation,
    tsunami_kind_from_comment,
)
from .telegram import HeadlineInfo, HeadlineItem, TelegramParts, parse_telegram_parts
from .types import (
    DmdssDraft,
    DmdssEewAreaScale,
    DmdssEewDraft,
    DmdssQuakeDraft,
    EewAreaArrival,
    EewAreaScale,
    EewDraft,
    EewEvent,
    QuakeDraft,
    QuakeEvent,
    QuakeLgArea,
    QuakeLgInfo,
    QuakeLgStation,
    QuakePoint,
    QuakePrefScale,
    TsunamiArea,
    TsunamiDraft,
    TsunamiEvent,
    TsunamiObservation,
)
from .ws import (
    DMDSS_APP_NAME,
    DMDSS_CLASSIFICATIONS,
    DMDSS_SOCKET_START_URL,
    DmdssMessageHandler,
    DmdssSocketStartError,
    start_socket,
)

__all__ = [
    "DMDSS_APP_NAME",
    "DMDSS_CLASSIFICATIONS",
    "DMDSS_SOCKET_START_URL",
    "DMDSS_TELEGRAM_TYPES",
    "DmdssDataMessage",
    "DmdssDraft",
    "DmdssEewAreaScale",
    "DmdssEewDraft",
    "DmdssMessageHandler",
    "DmdssQuakeAccumulator",
    "DmdssQuakeDraft",
    "DmdssSocketStartError",
    "EewAreaArrival",
    "EewAreaScale",
    "EewDraft",
    "EewEvent",
    "HeadlineInfo",
    "HeadlineItem",
    "HypocenterInfo",
    "QuakeDraft",
    "QuakeEvent",
    "QuakeLgArea",
    "QuakeLgInfo",
    "QuakeLgStation",
    "QuakePoint",
    "QuakePrefScale",
    "QuakeTelegramPart",
    "TelegramParts",
    "TsunamiArea",
    "TsunamiDraft",
    "TsunamiEvent",
    "TsunamiObservation",
    "decode_dmdss_body",
    "dmdss_telegram_status",
    "merge_lg_infos",
    "parse_dmdss_eew",
    "parse_dmdss_quake_part",
    "parse_dmdss_tsunami",
    "parse_dmdss_tsunami_observation",
    "parse_telegram_parts",
    "start_socket",
    "tsunami_kind_from_comment",
]

__version__ = "0.1.2"
