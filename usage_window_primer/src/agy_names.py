"""Name the third-party Antigravity quota after the model families it covers today.

``agy usage --json`` calls the quota ``3p`` and describes its group in prose, for example
``Models within this group: Claude Opus 5.5, Claude Sonnet 5.5``. That list changes with
Antigravity's catalog, so the name is built from it rather than fixed here: each model's
leading word, once, in order. The text is untrusted and its wording is observed, not
documented: anything unreadable gives no name, and the caller's built-in one stands in.
"""

from __future__ import annotations

import re
from typing import Final

from usage_record import LABEL_MAX_CHARS

THIRD_PARTY_BUCKET_IDS: Final = ("3p-5h", "3p-weekly")
_NAME_PREFIX: Final = "Antigravity "
_FAMILY_JOINER: Final = " + "
# Far past any real model list; bounds the work an oversized description can cause.
_DESCRIPTION_MAX_CHARS: Final = 1000
# A model's leading word stops at the first separator, so ``GPT-OSS 120B`` reads ``GPT``.
_LEADING_WORD: Final = re.compile(r"[^\W_]+")


def _is_third_party_group(group: dict[str, object]) -> bool:
    """Whether *group* holds one of the third-party buckets."""
    buckets = group.get("buckets")
    return isinstance(buckets, list) and any(
        isinstance(bucket, dict) and bucket.get("id") in THIRD_PARTY_BUCKET_IDS
        for bucket in buckets
    )


def _model_families(description: str) -> list[str]:
    """The leading word of each model *description* lists after its colon, once each."""
    _intro, _colon, listed = description[:_DESCRIPTION_MAX_CHARS].partition(":")
    families: dict[str, str] = {}
    for model in listed.split(","):
        word = _LEADING_WORD.match(model.strip())
        if word is not None and word.group().isprintable():
            families.setdefault(word.group().casefold(), word.group())
    return list(families.values())


def _joined_name(families: list[str]) -> str | None:
    """*families* behind the prefix, leaving out any that would pass the label bound."""
    name = ""
    for family in families:
        longer = f"{name}{_FAMILY_JOINER}{family}" if name else _NAME_PREFIX + family
        if len(longer) <= LABEL_MAX_CHARS:
            name = longer
    return name or None


# fuzz-target
def third_party_name(groups: list[object]) -> str | None:
    """The third-party quota's name from ``command.data.groups``. Never raises."""
    for group in groups:
        if isinstance(group, dict) and _is_third_party_group(group):
            description = group.get("description")
            if isinstance(description, str):
                return _joined_name(_model_families(description))
    return None
