"""HTML이 없는 논문의 PDF를 MinerU로 변환한다.

MinerU는 용량이 크고 의존성이 많아, 이 프로젝트에 설치하지 않고 uv가 만드는
별도 환경에서 실행한다. 문서는 외부로 보내지 않고 이 PC에서만 처리한다.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

from bs4 import BeautifulSoup, NavigableString, Tag

from . import latex
from .blocks import split_parts
from .convert import Asset, Document, render_table
from .source import PaperError

# 버전이 바뀌면 출력 형식도 바뀔 수 있어 고정한다.
MINERU = "mineru==4.4.6"
TIERS = ("standard", "basic")
DEFAULT_TIER = "standard"

_MATH = re.compile(
    r"(?P<code>(?<!`)(?P<ticks>`+)(?!`).+?(?<!`)(?P=ticks)(?!`))"
    r"|(?<!\\)\$\$(?P<display>.+?)\$\$"
    r"|(?<![\\$])\$(?P<inline>(?:\\.|[^$\\\n])+?)\$",
    re.S,
)


def convert_pdf(
    pdf: bytes, tier: str = DEFAULT_TIER, report: Callable[[str], None] = lambda message: None
) -> Document:
    if not pdf.startswith(b"%PDF"):
        raise PaperError("받은 파일이 PDF가 아닙니다.")
    with tempfile.TemporaryDirectory(prefix="paper-reader-", ignore_cleanup_errors=True) as name:
        folder = Path(name)
        (folder / "paper.pdf").write_bytes(pdf)
        report("PDF 변환 도구를 준비하는 중... (처음에는 수 GB를 내려받아 오래 걸립니다)")
        # 내려받기는 오래 걸릴 수 있어 진행 상황을 그대로 보여 준다.
        _run(["models", "download", "--tier", tier], folder, show=True)
        report("PDF를 변환하는 중... (쪽수와 PC 성능에 따라 몇 분 걸립니다)")
        _run(["parse", "paper.pdf", "-o", "out", "--tier", tier, "-f", "zip"], folder)
        archive = next((folder / "out").rglob("*.zip"), None) if (folder / "out").is_dir() else None
        if archive is None:
            raise PaperError("PDF 변환 결과를 찾을 수 없습니다.")
        return read_result(archive)


def _run(arguments: list[str], folder: Path, show: bool = False) -> None:
    uv = os.environ.get("UV") or shutil.which("uv")
    if not uv:
        raise PaperError(
            "PDF 변환에는 uv가 필요합니다: https://docs.astral.sh/uv/getting-started/installation/"
        )
    command = [uv, "tool", "run", "--python", "3.12", "--from", MINERU, "mineru-kit", *arguments]
    environment = {**os.environ, "PYTHONUTF8": "1", "MINERU_TELEMETRY_DISABLED": "1"}
    environment.pop("VIRTUAL_ENV", None)
    if show:
        # 표준 출력에는 이 프로그램의 결과만 남긴다.
        done = subprocess.run(command, cwd=folder, env=environment, stdout=subprocess.DEVNULL)
        log = ""
    else:
        done = subprocess.run(
            command, cwd=folder, env=environment, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
        )
        log = done.stdout.decode("utf-8", errors="replace").replace("\r", "\n")
    if done.returncode:
        tail = "\n".join(line for line in log.splitlines() if line.strip())[-1500:]
        raise PaperError(
            "PDF를 변환하지 못했습니다. 메모리가 부족하면 --pdf-tier basic을 써 보세요."
            + (f"\n{tail}" if tail else "")
        )


def read_result(archive: Path) -> Document:
    with zipfile.ZipFile(archive) as file:
        names = {PurePosixPath(name).as_posix(): name for name in file.namelist()}
        if "markdown.md" not in names:
            raise PaperError("PDF 변환 결과에 본문이 없습니다.")
        title, body = clean_markdown(file.read(names["markdown.md"]).decode("utf-8"))
        assets = []
        for link in dict.fromkeys(re.findall(r"!\[[^\]\n]*\]\(images/([^)\s]+)\)", body)):
            # 압축 파일 안의 경로를 믿지 않고 파일 이름만 쓴다.
            image = PurePosixPath(unquote(link)).name
            if source := names.get(f"images/{image}"):
                assets.append(Asset(image, data=file.read(source)))
    return Document(title, body, assets)


def clean_markdown(markdown: str) -> tuple[str, str]:
    """MinerU의 마크다운을 HTML 변환 결과와 같은 모양으로 맞춘다."""
    title = ""
    out = []
    markdown = _merge_doubled_letters(markdown.replace("\r\n", "\n"))
    for index, part in enumerate(split_parts(markdown)):
        if re.match(r"\s*```", part):
            out.append(part)
            continue
        if heading := re.fullmatch(r"(#{1,6}) +(.+)", part.strip()):
            if index == 0 and heading[1] == "#":
                title = _clean_text(heading[2])
                continue
            out.append(_heading(heading[2]))
            continue
        if part.lstrip().startswith("<table"):
            out.extend(_tables(part))
            continue
        part = re.sub(r'<span class="docvortex-[^>]*>(.*?)</span>', r"\1", part, flags=re.S)
        part = _clean_text(part)
        part = re.sub(
            r"^((?:Figure|Fig\.|Table|Algorithm) ?[A-Z]?\.?\d+(?:\.\d+)*[.:])(?=\s)", r"**\1**", part
        )
        if part.strip():
            out.append(part.strip("\n"))
    return title, "\n\n".join(out) + "\n"


def _merge_doubled_letters(text: str) -> str:
    """Word로 만든 일부 PDF는 수학 글자가 𝑞𝑞(𝑡𝑡)처럼 두 번씩 추출된다."""
    letter = "[\U0001d400-\U0001d7ff]"
    doubled = re.compile(f"({letter})\\1")
    # 진짜로 같은 글자를 이어 쓴 문서를 망치지 않도록, 거의 모두 겹칠 때만 고친다.
    if 2 * len(doubled.findall(text)) < 0.8 * len(re.findall(letter, text)):
        return text
    return doubled.sub(r"\1", text)


def _single_tag(tex: str) -> str:
    """MathJax는 수식 하나에 번호를 하나만 허용하므로 마지막 것만 번호로 남긴다."""
    extra = len(re.findall(r"\\tag\s*\{", tex)) - 1
    if extra < 1 or re.search(r"\\begin\s*\{(align|gather)", tex):
        return tex
    return re.sub(r"\\tag\s*\{([^{}]*)\}", r"\\qquad \\text{(\1)}", tex, count=extra)


def _heading(text: str) -> str:
    """모든 제목이 같은 단계로 나오므로 절 번호로 단계를 정한다."""
    number = re.match(r"(?:\d+|[A-Z](?=\.\d))((?:\.\d+)*)\.?\s", text)
    level = 2 + (number[1].count(".") if number else 0)
    return "#" * min(level, 6) + " " + _clean_text(text)


def _clean_text(text: str, in_table: bool = False) -> str:
    def replace(match: re.Match[str]) -> str:
        if match["code"]:
            return match[0].replace("|", "\\|") if in_table else match[0]
        tex = latex.clean(match["display"] or match["inline"])
        if not tex:
            return ""
        if in_table:
            tex = latex.for_table(tex).strip()
        if match["display"] and not in_table:
            return f"$$\n{_single_tag(tex)}\n$$"
        # 닫는 $ 바로 뒤에 숫자가 오면 수식으로 인식되지 않는다.
        following = text[match.end() : match.end() + 1]
        return f"${tex}$" + ("\u200b" if following.isdigit() else "")

    if not in_table:
        return _MATH.sub(replace, text)
    # 수식과 코드 밖의 |만 이스케이프한다.
    out, position = [], 0
    for match in _MATH.finditer(text):
        out += [re.sub(r"(?<!\\)\|", r"\\|", text[position : match.start()]), replace(match)]
        position = match.end()
    return "".join(out) + re.sub(r"(?<!\\)\|", r"\\|", text[position:])


def _tables(html: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for node in soup.contents:
        if isinstance(node, Tag) and node.name == "table":
            rows = [
                [
                    (_cell(cell), _span(cell, "colspan"), _span(cell, "rowspan"))
                    for cell in row.find_all(["td", "th"], recursive=False)
                ]
                for row in node.find_all("tr")
                if row.find_parent("table") is node
            ]
            if table := render_table(rows):
                out.append(table)
        elif text := _clean_text(str(node)).strip():
            out.append(text)
    return out


def _span(cell: Tag, name: str) -> int:
    value = str(cell.get(name, ""))
    return max(1, int(value)) if value.isdigit() else 1


def _cell(cell: Tag) -> str:
    def inline(node: Tag) -> str:
        parts = []
        for child in node.children:
            if isinstance(child, NavigableString):
                parts.append(str(child))
            elif child.name == "br":
                parts.append("<br>")
            elif child.name == "img":
                parts.append(f"![]({child.get('src', '')})")
            elif child.name in ("sup", "sub"):
                parts.append(f"<{child.name}>{inline(child)}</{child.name}>")
            elif child.name in ("b", "strong"):
                parts.append(f"**{inline(child).strip()}**")
            else:
                parts.append(inline(child) + ("<br>" if child.name in ("p", "div", "tr") else " "))
        return "".join(parts)

    text = " ".join(_clean_text(inline(cell), in_table=True).split())
    return re.sub(r"^(<br>)+|(<br>)+$", "", text).strip()
