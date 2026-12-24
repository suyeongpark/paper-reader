"""LaTeXML이 남긴 LaTeX를 옵시디언(MathJax)에서 그릴 수 있게 다듬는다."""

from __future__ import annotations

import re

_RENAMES = {
    "bm": "boldsymbol",
    "mathbbm": "mathbb",
    "mathds": "mathbb",
    "nicefrac": "frac",
    "textsc": "text",
    "coloneq": "mathrel{:=}",
    "coloneqq": "mathrel{:=}",
    "eqqcolon": "mathrel{=:}",
    "tenrm": "rm",
    "tenbf": "bf",
    "tenit": "it",
    "textnormal": "text",
}
_DROPPED = (
    "leavevmode", "nobreak", "penalty", "xspace", "ensuremath", "centering", "protect",
    # 본문용 글자 크기 명령은 수식 안에서 정의되지 않는다.
    "footnotesize", "normalsize",
)


def clean(tex: str) -> str:
    tex = re.sub(r"(?<!\\)%[^\n]*(\n|$)", "", tex)
    tex = re.sub(r"\\(?:definecolor|colorlet)(?:\[[^]]*\])?(?:\{[^{}]*\}){2,3}", "", tex)
    tex = re.sub(r"\\(?:page)?color(?:\[[^]]*\])?\{[^{}]*\}", "", tex)
    for old, new in _RENAMES.items():
        tex = re.sub(rf"\\{old}(?![A-Za-z])", lambda _: "\\" + new, tex)
    tex = re.sub(rf"\\(?:{'|'.join(_DROPPED)})(?![A-Za-z])[ \n]*", "", tex)
    # \text{... $x$ ...} 안의 $는 마크다운 수식 구분자와 충돌한다.
    tex = re.sub(r"(?<!\\)\$([^$]*)(?<!\\)\$", r"\\(\1\\)", tex)
    return " ".join(tex.split())


def for_table(tex: str) -> str:
    """표 안에서는 |가 칸 구분자로 해석되므로 같은 뜻의 명령으로 바꾼다."""
    return tex.replace(r"\|", r"\Vert ").replace("|", r"\vert ")


def strip_displaystyle(tex: str) -> str:
    return re.sub(r"^\\displaystyle(?![A-Za-z])\s*", "", tex)
