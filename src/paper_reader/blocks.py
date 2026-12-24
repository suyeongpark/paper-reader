"""마크다운을 번역 단위로 나누고, 번역문이 원문의 구조를 지켰는지 검사한다."""

from __future__ import annotations

import re
import textwrap
from collections import Counter
from dataclasses import dataclass

from .languages import Language, detect_language

_FENCE = re.compile(r"^[ >]*(`{3,})")
_ANCHOR = re.compile(r"\s+\^[A-Za-z0-9-]+$")
_PROTECTED = re.compile(
    r"""
      ^[ >]*(?P<fence>`{3,})[^\n]*\n.*?^[ >]*(?P=fence)[ ]*$   # 코드 블록
    | (?<!\\)\$\$.*?\$\$                                      # 별행 수식
    | (?<!`)(?P<ticks>`+)(?!`).+?(?<!`)(?P=ticks)(?!`)        # 인라인 코드
    | (?<![\\$])\$(?!\s)(?:\\.|[^$\\\n])+?(?<!\s)\$(?!\d)     # 인라인 수식
    | !\[[^\]\n]*\]\([^)\n]*\)                                # 이미지
    | \]\([^)\n]*\)                                           # 링크 주소
    | \[\^\d+\]                                               # 각주
    """,
    re.X | re.S | re.M,
)


@dataclass
class Block:
    source: str  # 원문 그대로
    text: str = ""  # 번역할 부분. 비어 있으면 원문을 그대로 쓴다.
    indent: str = ""
    anchor: str = ""

    def rebuild(self, translated: str) -> str:
        return textwrap.indent(fix_emphasis(translated), self.indent) + self.anchor


def split_front_matter(markdown: str) -> tuple[str, str]:
    match = re.match(r"---\n.*?\n---\n+", markdown, re.S)
    return (match[0], markdown[match.end() :]) if match else ("", markdown)


def split_parts(body: str) -> list[str]:
    """빈 줄로 나누되 코드 블록은 쪼개지 않는다."""
    parts: list[str] = []
    fence = ""
    for part in body.strip("\n").split("\n\n"):
        if fence:
            parts[-1] += "\n\n" + part
        else:
            parts.append(part)
        for line in part.split("\n"):
            if match := _FENCE.match(line):
                if not fence:
                    fence = match[1]
                elif match[1] == fence:
                    fence = ""
    return parts


def split_blocks(body: str) -> list[Block]:
    """번역 단위로 나눈다. source를 빈 줄로 이으면 원문이 된다."""
    blocks = []
    in_references = False
    title_seen = False
    previous_was_title = False
    for part in split_parts(body):
        if re.match(r"#{1,2} ", part):
            in_references = bool(re.match(r"## (References|Bibliography|참고\s*문헌|参考文献|參考文獻|Références|Literatur|Referencias|Bibliografia)\s*$", part, re.I))
        is_title = part.startswith("# ") and not title_seen
        # 제목 바로 아래 줄은 저자 이름이다(save.render 참고).
        is_authors = previous_was_title and not part.startswith("#")
        title_seen = title_seen or is_title
        previous_was_title = is_title
        skip = is_authors or (in_references and not part.startswith("## "))
        blocks.append(Block(part) if skip else _make_block(part))
    return blocks


def _make_block(source: str) -> Block:
    anchor = match[0] if (match := _ANCHOR.search(source)) else ""
    text = source[: len(source) - len(anchor)]
    indent = min((re.match(r" *", line)[0] for line in text.split("\n") if line), default="")
    text = textwrap.dedent(text) if indent else text
    if not re.search(r"[^\W\d_]{2,}", re.sub(r"&emsp;|<br>|</?\w+>", "", _PROTECTED.sub("", text))):
        return Block(source)
    return Block(source, text, indent, anchor)


def language_of(body: str) -> Language:
    return detect_language(_PROTECTED.sub("", body))


def find_problem(source: str, translated: str) -> str:
    """번역문이 원문의 구조를 깨뜨렸으면 이유를, 아니면 빈 문자열을 돌려준다."""
    if not translated.strip():
        return "번역문이 비어 있음"
    before = Counter(match[0] for match in _PROTECTED.finditer(source))
    after = Counter(match[0] for match in _PROTECTED.finditer(translated))
    if missing := list((before - after).elements()):
        return "빠지거나 바뀐 요소: " + ", ".join(missing[:5])
    if extra := list((after - before).elements()):
        return "원문에 없는 요소: " + ", ".join(extra[:5])
    if _prefix(source) != _prefix(translated):
        return f"블록의 시작 기호가 다름(원문: {_prefix(source)!r})"
    if "\n\n" in _PROTECTED.sub("", translated):
        return "한 블록이 빈 줄로 나뉨"
    source_lines, lines = source.split("\n"), translated.split("\n")
    if source.startswith("|"):
        if [_columns(line) for line in source_lines] != [_columns(line) for line in lines]:
            return "표의 행이나 열 개수가 다름"
    elif source.startswith(">"):
        if not all(line.startswith(">") for line in lines):
            return "인용문의 모든 줄이 >로 시작하지 않음"
    elif len(source_lines) > 1 and len(source_lines) != len(lines):
        return "줄 수가 다름"
    return ""


def _prefix(text: str) -> str:
    return re.match(r"(#{1,6} |> ?|[-*] |\d+\. |\||\[\^\d+\]: )?", text)[0].strip()


def _columns(line: str) -> int:
    return len(re.findall(r"(?<!\\)\|", line))


def fix_emphasis(text: str) -> str:
    """`**단어(word)**는`처럼 조사가 붙어 풀리는 강조를 HTML 태그로 바꾼다."""
    kept: list[str] = []

    def keep(match: re.Match[str]) -> str:
        kept.append(match[0])
        return f"\ue000{len(kept) - 1}\ue001"

    def tag(name: str):
        def replace(match: re.Match[str]) -> str:
            inner = match[1]
            before = match.string[match.start() - 1 : match.start()]
            after = match.string[match.end() : match.end() + 1]
            closes = _is_word(inner[-1]) or not _is_word(after)
            opens = _is_word(inner[0]) or not _is_word(before)
            return match[0] if closes and opens else f"<{name}>{inner}</{name}>"

        return replace

    text = _PROTECTED.sub(keep, text)
    text = re.sub(r"(?<![\\*])\*\*(?![\s*])((?:[^*\n]|(?<!\*)\*(?!\*))+?)(?<![\s\\])\*\*(?!\*)", tag("strong"), text)
    text = re.sub(r"(?<![\\*])\*(?![\s*])([^*\n]+?)(?<![\s\\])\*(?!\*)", tag("em"), text)
    return re.sub("\ue000(\\d+)\ue001", lambda match: kept[int(match[1])], text)


def _is_word(char: str) -> bool:
    return bool(char) and char.isalnum()
