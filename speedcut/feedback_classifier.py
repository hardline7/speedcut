"""Lexical cues for Claude to use when classifying feedback."""

import re

_EXPLICIT = re.compile(r"앞으로는?|항상|매번|절대로?|다음(?:부턴?|부터는?| 영상에도)")
_LOCAL = re.compile(r"\d+\s*(?:분|초|번|번째)|\d{1,2}:\d{2}|(?:컷|씬|장면)\s*[#S]?\d+", re.I)


def hint(row: dict) -> str | None:
    if _EXPLICIT.search(row["utterance"]):
        return "EXPLICIT_RULE"
    if _LOCAL.search(row["utterance"]) or row.get("timecode") is not None:
        return "ONE_OFF"
    return None
