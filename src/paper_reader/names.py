"""맥, 윈도우, 옵시디언에서 모두 안전한 파일 이름."""

from __future__ import annotations

import re
import unicodedata

_RESERVED = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)(\..*)?", re.I)


def safe_filename(name: str, limit: int = 100) -> str:
    name = unicodedata.normalize("NFC", name)
    name = re.sub(r"\s*:\s+", " - ", name)
    name = re.sub(r'[<>:"/\\|?*#^\[\]\x00-\x1f]', "", name)
    name = " ".join(name.split())
    if len(name) > limit:
        stem, dot, suffix = name.rpartition(".")
        if dot and 1 <= len(suffix) <= 5 and " " not in suffix:
            name = stem[: limit - len(suffix) - 1] + dot + suffix
        else:
            name = name[:limit]
    name = name.strip(" .")
    return f"_{name}" if _RESERVED.fullmatch(name) else name
