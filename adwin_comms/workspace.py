"""Thin compatibility re-export of ``rapidpy_common.workspace``."""
from __future__ import annotations

from rapidpy_common.layout_store import validate_layout_record
from rapidpy_common.workspace import (
    DEFAULT_SPLITS,
    GAP,
    HEADER,
    RAIL,
    CardHeader,
    CardSpec,
    CardWorkspace,
    Chevron,
    DropOverlay,
    GlassCard,
    HairlineDivider,
    SideRail,
)

TITLES = {"controls": "Controls", "console": "Console & Self-Test", "plot": "Loopback Signal Plot"}
Workspace = CardWorkspace
Card = GlassCard
Divider = HairlineDivider


def valid_workspace(record: dict) -> bool:
    """Compatibility wrapper validating an ADwin tester layout record."""
    return validate_layout_record(record, card_keys=tuple(TITLES))


__all__ = [
    "GAP",
    "HEADER",
    "RAIL",
    "DEFAULT_SPLITS",
    "TITLES",
    "CardSpec",
    "CardWorkspace",
    "GlassCard",
    "CardHeader",
    "HairlineDivider",
    "SideRail",
    "Chevron",
    "DropOverlay",
    "Workspace",
    "Card",
    "Divider",
    "valid_workspace",
]
