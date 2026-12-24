"""LaTeXML HTML(arXiv, ar5iv)을 옵시디언용 마크다운으로 변환한다."""

from __future__ import annotations

import base64
import binascii
import re
from dataclasses import dataclass, field
from urllib.parse import quote, unquote, urljoin, urlparse

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

from . import latex
from .names import safe_filename

# 굵게/기울임은 앞뒤 글자를 모두 안 뒤에 기호를 정해야 하므로 임시 문자로 표시한다.
_BOLD, _BOLD_END, _ITALIC, _ITALIC_END = "\ue000", "\ue001", "\ue002", "\ue003"
_MARKS = re.compile("[\ue000-\ue003]")
_MATH_END = "\ue004"

_BLOCK_TAGS = {
    "article", "blockquote", "div", "dl", "figcaption", "figure", "h1", "h2", "h3",
    "h4", "h5", "h6", "ol", "p", "pre", "section", "svg", "table", "ul",
}
_BLOCK_CLASSES = {
    "ltx_equation", "ltx_equationgroup", "ltx_listing", "ltx_p", "ltx_para",
    "ltx_tabular", "ltx_verbatim",
}
_SKIPPED_CLASSES = {
    "ltx_TOC", "ltx_authors", "ltx_bib_cited", "ltx_listing_data",
    "ltx_note_frontmatter", "ltx_page_footer", "ltx_pagination", "ltx_rule",
    "ltx_title_document",
}


@dataclass
class Asset:
    """images/ 아래에 저장할 파일. data가 없으면 url에서 받는다."""

    name: str
    url: str = ""
    data: bytes | None = None

    @property
    def link(self) -> str:
        return "images/" + quote(self.name)


@dataclass
class Document:
    title: str
    body: str
    assets: list[Asset] = field(default_factory=list)


def convert(html: str, base_url: str) -> Document:
    # html5lib만 SVG의 대소문자(viewBox 등)를 브라우저와 똑같이 보존한다.
    soup = BeautifulSoup(html, "html5lib")
    article = soup.select_one("article.ltx_document") or soup.select_one(".ltx_document")
    if article is None:
        raise ValueError("논문 본문을 찾을 수 없습니다.")
    return _Converter(article, base_url).run()


def _classes(node: Tag) -> set[str]:
    return set(node.get("class") or ())


def _squash(text: str) -> str:
    return re.sub(r"[ \t\r\n\f\u00a0]+", " ", text)


def _quote(text: str) -> str:
    return "\n".join(f"> {line}".rstrip() for line in text.split("\n"))


def _indent(text: str, width: int) -> str:
    pad = " " * width
    return "\n".join(pad + line if line else "" for line in text.split("\n"))


def _is_skipped(node: Tag) -> bool:
    return node.name in ("script", "style", "button") or bool(_classes(node) & _SKIPPED_CLASSES)


def _is_note(node: Tag) -> bool:
    return "ltx_note" in _classes(node)


def _is_block(node: Tag) -> bool:
    if _is_note(node):
        return False
    if node.name == "math":
        return node.get("display") == "block"
    if node.name in _BLOCK_TAGS or _classes(node) & _BLOCK_CLASSES:
        return True
    return any(_is_block(child) for child in node.children if isinstance(child, Tag))


def _block_id(html_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", html_id).strip("-")


def _fence(code: str, language: str = "") -> str:
    longest = max((len(run) for run in re.findall(r"`+", code)), default=0)
    ticks = "`" * max(3, longest + 1)
    return f"{ticks}{language}\n{code}\n{ticks}"


def _code_span(text: str) -> str:
    if "`" not in text:
        return f"`{text}`"
    ticks = "`" * (max(len(run) for run in re.findall(r"`+", text)) + 1)
    return f"{ticks} {text} {ticks}"


def _escape(text: str) -> str:
    text = re.sub(r"([\\`*$<\[])", r"\\\1", text)
    # 단어 중간의 _는 강조로 해석되지 않는다.
    text = re.sub(r"(?<![A-Za-z0-9])_|_(?![A-Za-z0-9])", r"\\_", text)
    text = re.sub(r"~~|==|%%", lambda m: "\\" + m[0][0] + "\\" + m[0][1], text)
    return re.sub(r"#(?=\S)", r"\\#", text)


def _escape_line_start(text: str) -> str:
    text = re.sub(r"^([-+>#])(?=\s|$)", r"\\\1", text)
    return re.sub(r"^(\d+)([.)])(?=\s)", r"\1\\\2", text)


def _finish_inline(text: str) -> str:
    """임시 표시를 실제 마크다운으로 바꾼다."""
    text = re.sub(r" *(<br>) *", r"\1", text)
    text = re.sub(r" {2,}", " ", text)
    # 바로 이어지는 같은 강조는 합치고, 빈 강조는 없앤다.
    for start, end in ((_BOLD, _BOLD_END), (_ITALIC, _ITALIC_END)):
        text = text.replace(end + start, "")
        text = re.sub(f"{start}(\\s*){end}", r"\1", text)

    out: list[str] = []
    stack: list[tuple[int, str]] = []  # (여는 표시의 위치, 뒤로 뺄 앞 공백)
    index = 0
    depth = {_BOLD: 0, _ITALIC: 0}
    tokens = re.split("([\ue000-\ue003])", text)
    while index < len(tokens):
        token = tokens[index]
        if token in depth:
            depth[token] += 1
            stack.append((len(out), token))
            out.append("")
        elif token in (_BOLD_END, _ITALIC_END) and stack:
            position, start = stack.pop()
            depth[start] -= 1
            content = "".join(out[position + 1 :])
            core = content.strip()
            if core and not depth[start]:
                following = _MARKS.sub("", "".join(tokens[index + 1 :]))[:1]
                before = "".join(out[:position])[-1:]
                lead = content[: len(content) - len(content.lstrip())]
                trail = content[len(content.rstrip()) :]
                mark, tag = ("**", "strong") if start == _BOLD else ("*", "em")
                # CommonMark에서 기호가 강조로 인식되지 않는 위치는 HTML 태그를 쓴다.
                closes = trail or not following.isalnum() or core[-1].isalnum()
                opens = lead or not before.isalnum() or core[0].isalnum()
                if closes and opens:
                    content = f"{lead}{mark}{core}{mark}{trail}"
                else:
                    content = f"{lead}<{tag}>{core}</{tag}>{trail}"
            del out[position:]
            out.append(content)
        else:
            out.append(token)
        index += 1
    text = "".join(out)
    # 닫는 $ 바로 뒤에 숫자가 오면 수식으로 인식되지 않는다.
    text = re.sub(_MATH_END + r"(?=\d)", "\u200b", text).replace(_MATH_END, "")
    return text.strip()


def render_table(rows: list[list[tuple[str, int, int]]]) -> str:
    """(내용, 열 병합, 행 병합) 칸들을 마크다운 표로 만든다. 병합된 칸은 비워 둔다."""
    grid: list[list[str]] = []
    carried: dict[int, int] = {}  # 열 번호 -> 위에서 병합되어 내려오는 행 수
    for row in rows:
        line: list[str] = []

        def fill_carried() -> None:
            while carried.get(len(line), 0) > 0:
                carried[len(line)] -= 1
                line.append("")

        for text, colspan, rowspan in row:
            fill_carried()
            for offset in range(colspan):
                if rowspan > 1:
                    carried[len(line)] = rowspan - 1
                line.append(text if offset == 0 else "")
        fill_carried()
        grid.append(line)
    grid = [line for line in grid if any(line)]
    if not grid:
        return ""
    width = max(map(len, grid))
    lines = ["| " + " | ".join(line + [""] * (width - len(line))) + " |" for line in grid]
    lines.insert(1, "|" + " --- |" * width)
    return "\n".join(lines)


class _Converter:
    def __init__(self, article: Tag, base_url: str) -> None:
        self.article = article
        self.base_url = base_url
        self.assets: list[Asset] = []
        self.asset_by_url: dict[str, Asset] = {}
        self.asset_names: set[str] = set()
        self.footnotes: list[str] = []
        self.footnote_by_mark: dict[str, int] = {}
        self.cell_depth = 0
        # 링크 대상의 HTML id -> 블록 ID를 붙일 요소의 id
        self.targets: dict[str, str] = {}
        for link in article.select('a[href^="#"]'):
            if holder := self._link_holder(link["href"][1:]):
                self.targets[link["href"][1:]] = holder
        self.holders = set(self.targets.values())

    def run(self) -> Document:
        heading = self.article.select_one(".ltx_title_document")
        title = ""
        if heading is not None:
            for extra in heading.select(".ltx_note, .ltx_ERROR"):
                extra.decompose()
            title = _squash(heading.get_text()).strip()
        self._drop_preamble_errors()
        blocks = self.blocks(self.article)
        blocks += [
            f"[^{number}]: " + _indent(text, 4).lstrip()
            for number, text in enumerate(self.footnotes, 1)
        ]
        return Document(title, "\n\n".join(blocks) + "\n", self.assets)

    def _drop_preamble_errors(self) -> None:
        """본문 앞에 남은 정의되지 않은 LaTeX 명령을 지운다."""
        first = self.article.select_one(".ltx_abstract, .ltx_section")
        if first is None:
            return
        for error in first.find_all_previous(class_="ltx_ERROR"):
            if self.article in error.parents:
                error.decompose()

    def _link_holder(self, html_id: str) -> str:
        """옵시디언 블록 ID를 붙일 요소를 찾는다. 참고문헌, 그림, 표, 수식만 지원한다."""
        node = self.article.find(id=html_id) if html_id else None
        if node is None:
            return ""
        if "ltx_bibitem" in _classes(node) or node.name == "figure":
            return html_id
        # 여러 줄 수식은 한 블록이 되므로 줄마다 ID를 붙이지 못하고 전체를 가리킨다.
        table = node if node.name == "table" else node.find_parent("table")
        if table is not None and "ltx_eqn_table" in _classes(table):
            return table.get("id") or html_id
        return ""

    def _anchor(self, node: Tag) -> str:
        html_id = node.get("id", "")
        return f"^{_block_id(html_id)}" if html_id and html_id in self.holders else ""

    # ---- 블록 ----

    def blocks(self, node: Tag) -> list[str]:
        out: list[str] = []
        pending: list[str] = []

        def flush() -> None:
            text = _finish_inline("".join(pending))
            pending.clear()
            if text:
                out.append(text if self.cell_depth else _escape_line_start(text))

        for child in node.children:
            if isinstance(child, Tag) and not _is_skipped(child) and _is_block(child):
                flush()
                out.extend(self.block(child))
            else:
                pending.append(self.inline(child))
        flush()
        return out

    def block(self, node: Tag) -> list[str]:
        classes = _classes(node)
        if node.name == "math":
            return [self.display_math(self.tex(node))]
        if node.name == "svg":
            return self.picture(node)
        if classes & {"ltx_equation", "ltx_equationgroup"}:
            return self.equation(node)
        if "ltx_tabular" in classes:
            return self.table(node)
        if "ltx_listing" in classes:
            return self.listing(node)
        if "ltx_verbatim" in classes or node.name == "pre":
            return [self.code_block(node.get_text().strip("\n"))]
        if re.fullmatch(r"h[1-6]", node.name):
            return self.heading(node)
        if node.name == "figure":
            return self.figure(node)
        if node.name == "figcaption":
            return self.caption(node)
        if "ltx_bibitem" in classes:
            return self.bibitem(node)
        if node.name in ("ul", "ol"):
            return self.list(node)
        if node.name == "dl":
            return self.description(node)
        if node.name == "blockquote":
            inner = "\n\n".join(self.blocks(node))
            return [inner if self.cell_depth else _quote(inner)] if inner else []
        return self.blocks(node)

    def heading(self, node: Tag) -> list[str]:
        text = self.text(node)
        if not text:
            return []
        classes = _classes(node)
        if self.cell_depth or any("theorem" in c or "proof" in c for c in classes):
            return [f"**{text.replace('**', '')}**"]
        level = 2 if node.name in ("h1", "h6") and "ltx_title_subparagraph" not in classes else int(node.name[1])
        return ["#" * level + " " + text.replace("**", "").replace("<br>", " ")]

    def text(self, node: Tag) -> str:
        """블록 구분 없이 한 줄로 만든다."""
        self.cell_depth += 1
        try:
            return "<br>".join(part.replace("\n", "<br>") for part in self.blocks(node))
        finally:
            self.cell_depth -= 1

    def figure(self, node: Tag) -> list[str]:
        out = self.blocks(node)
        anchor = self._anchor(node)
        if anchor and out and not self.cell_depth:
            captions = [c for c in node.find_all("figcaption") if c.find_parent("figure") is node]
            if captions and captions[-1].find_next_sibling() is None:
                out[-1] += f" {anchor}"
            else:
                out.append(anchor)
        return out

    def caption(self, node: Tag) -> list[str]:
        tag = node.find(class_="ltx_tag")
        label = ""
        if tag is not None:
            label = _squash(tag.get_text()).strip()
            tag.extract()
        text = self.text(node)
        return [" ".join(filter(None, (f"**{_escape(label)}**" if label else "", text)))]

    def bibitem(self, node: Tag) -> list[str]:
        tag = node.find(class_="ltx_tag_bibitem")
        label = ""
        if tag is not None:
            label = _escape(_squash(tag.get_text()).strip())
            tag.extract()
        parts = [f"**{label}**" if label else "", self.text(node).replace("<br>", " "), self._anchor(node)]
        return ["- " + " ".join(filter(None, parts))]

    def list(self, node: Tag) -> list[str]:
        items = []
        for item in node.find_all("li", recursive=False):
            if "ltx_bibitem" in _classes(item):
                items += self.bibitem(item)
                continue
            tag = item.find(class_="ltx_tag_item", recursive=False)
            label = ""
            if tag is not None:
                label = _squash(tag.get_text()).strip()
                tag.extract()
            marker = "- "
            if re.fullmatch(r"\d+\.", label):
                marker = f"{label} "
            body = self.blocks(item)
            if marker == "- " and re.search(r"\w", label):
                label = _escape(label)
                if body and not body[0].startswith(("$$", "```", "|", ">", "- ")):
                    body[0] = f"{label} {body[0]}"
                else:
                    body.insert(0, label)
            items.append(marker + _indent("\n\n".join(body), len(marker)).lstrip())
        return ["\n".join(items)] if items else []

    def description(self, node: Tag) -> list[str]:
        items = []
        for child in node.find_all(["dt", "dd"], recursive=False):
            if child.name == "dt":
                items.append("- **" + self.text(child).replace("**", "") + "**")
            else:
                body = _indent("\n\n".join(self.blocks(child)), 2)
                if items:
                    items[-1] += " " + body.lstrip()
                elif body:
                    items.append("- " + body.lstrip())
        return ["\n".join(items)] if items else []

    # ---- 수식 ----

    def tex(self, node: Tag) -> str:
        annotation = node.find("annotation", attrs={"encoding": "application/x-tex"})
        source = annotation.get_text() if annotation is not None else node.get("alttext", "")
        return latex.clean(source)

    def inline_math(self, tex: str) -> str:
        if not tex:
            return ""
        if self.cell_depth:
            tex = latex.for_table(tex)
        return f"${tex.strip()}${_MATH_END}"

    def display_math(self, tex: str) -> str:
        if self.cell_depth:
            return self.inline_math("\\displaystyle " + tex).replace(_MATH_END, "")
        return f"$$\n{tex}\n$$"

    def equation(self, node: Tag) -> list[str]:
        rows: list[tuple[list[str], str]] = []
        found = node.find_all("tr") or [node]
        for row in found:
            tag = row.find(class_="ltx_tag")
            number = _squash(tag.get_text()).strip() if tag is not None else ""
            cells = []
            for cell in row.find_all("td", recursive=False) or [row]:
                classes = _classes(cell)
                if classes & {"ltx_eqn_eqno", "ltx_eqn_center_padleft", "ltx_eqn_center_padright"}:
                    continue
                cells.append(self._equation_cell(cell))
            while cells and not cells[-1]:
                cells.pop()
            if cells or number:
                rows.append((cells, number))
        if not any(cells for cells, _ in rows):
            return []

        def tagged(number: str) -> str:
            inner = re.sub(r"^\((.*)\)$", r"\1", number)
            return f" \\tag{{{inner}}}" if inner and not self.cell_depth else ""

        numbers = [number for _, number in rows if number]
        lines = [" & ".join(cells) for cells, _ in rows]
        if len(rows) == 1 and len(rows[0][0]) == 1:
            tex = lines[0] + tagged(rows[0][1])
        elif len(numbers) > 1 and not self.cell_depth:
            body = " \\\\\n".join(
                line + tagged(number) for line, (_, number) in zip(lines, rows)
            )
            tex = f"\\begin{{align*}}\n{body}\n\\end{{align*}}"
        else:
            newline = " \\\\ " if self.cell_depth else " \\\\\n"
            tex = f"\\begin{{aligned}}\n{newline.join(lines)}\n\\end{{aligned}}"
            if self.cell_depth:
                tex = " ".join(tex.split())
            tex += tagged(numbers[0]) if numbers else ""
        out = [self.display_math(tex)]
        if not self.cell_depth:
            anchors = (self._anchor(holder) for holder in [node, *node.find_all(True)])
            out += [anchor for anchor in anchors if anchor][:1]
        return out

    def _equation_cell(self, cell: Tag) -> str:
        parts = []

        def walk(node: Tag) -> None:
            for child in node.children:
                if isinstance(child, NavigableString):
                    text = _squash(str(child))
                    if text.strip() and not isinstance(child, Comment):
                        parts.append("\\text{" + re.sub(r"([%#&_$])", r"\\\1", text) + "}")
                elif child.name == "math":
                    parts.append(latex.strip_displaystyle(self.tex(child)))
                elif not _classes(child) & {"ltx_tag", "ltx_note"}:
                    walk(child)

        walk(cell)
        return " ".join(parts)

    # ---- 표 ----

    def table(self, node: Tag) -> list[str]:
        rows = [
            row
            for row in node.find_all(class_="ltx_tr")
            if row.find_parent(class_="ltx_tabular") is node
        ]
        cells = [
            [
                (self.text(cell), self._span(cell, "colspan"), self._span(cell, "rowspan"))
                for cell in row.find_all(["td", "th", "span"], recursive=False)
                if cell.name != "span" or "ltx_td" in _classes(cell)
            ]
            for row in rows
        ]
        if self.cell_depth:  # 표 안의 표는 줄바꿈으로 편다.
            lines = (" ".join(text for text, _, _ in row if text) for row in cells)
            return [line for line in lines if line]
        if len(cells) == 1 and len(cells[0]) == 1:
            text = cells[0][0][0]
            return [text.replace("\\|", "|")] if text else []
        table = render_table(cells)
        return [table] if table else []

    @staticmethod
    def _span(cell: Tag, name: str) -> int:
        value = str(cell.get(name, ""))
        if value.isdigit():
            return max(1, int(value))
        match = re.search(rf"ltx_{name}_(\d+)", " ".join(_classes(cell)))
        return int(match[1]) if match else 1

    # ---- 코드 ----

    def code_block(self, code: str, language: str = "") -> str:
        if self.cell_depth:
            lines = [line for line in code.split("\n") if line.strip()]
            return "<br>".join(_code_span(line).replace("|", "\\|") for line in lines)
        return _fence(code, language)

    def listing(self, node: Tag) -> list[str]:
        classes = _classes(node)
        lines = node.find_all(class_="ltx_listingline")
        language = next(
            (c.removeprefix("ltx_lst_language_").lower() for c in classes if c.startswith("ltx_lst_language_")),
            "",
        )
        data = node.select_one('.ltx_listing_data a[href^="data:"]')
        if data is not None:
            try:
                raw = base64.b64decode(data["href"].partition(",")[2])
                return [self.code_block(raw.decode("utf-8").rstrip(), language)]
            except (binascii.Error, UnicodeDecodeError):
                pass
        if not lines:
            return self.blocks(node)
        if "ltx_lstlisting" in classes and node.find("math") is None:
            code = "\n".join(line.get_text().replace("\u00a0", " ").strip("\n") for line in lines)
            return [self.code_block(code, language)]
        # 의사 코드에는 수식이 섞여 있어 코드 블록 대신 줄 단위 본문으로 남긴다.
        out = []
        for line in lines:
            depth = self._listing_indent(line)
            text = self.text(line).replace("\\|", "|")
            if text:
                out.append("&emsp;" * depth + _escape_line_start(text))
        return ["<br>\n".join(out)] if out and not self.cell_depth else ["<br>".join(out)]

    @staticmethod
    def _listing_indent(line: Tag) -> int:
        """줄 앞의 빈칸 상자 너비로 들여쓰기 단계를 구한다."""
        points = 0.0
        for part in line.descendants:
            if isinstance(part, NavigableString):
                if part.strip() and part.find_parent(class_="ltx_tag") is None:
                    break
            elif "ltx_rule" in _classes(part):
                match = re.search(r"width:\s*([\d.]+)pt", part.get("style", ""))
                points += float(match[1]) if match else 0
        return min(8, round(points / 10))

    # ---- 그림 ----

    def picture(self, node: Tag) -> list[str]:
        boxes = [
            box for box in node.find_all("foreignObject")
            if box.find_parent("foreignObject") is None
        ]
        if node.find(["img", "object"]) is not None:
            # SVG 파일 안에서는 외부 이미지를 불러올 수 없으므로 원본 이미지를 꺼낸다.
            return [part for box in boxes for part in self.blocks(box)]
        words = sum(len(box.get_text(" ").split()) for box in boxes)
        # tcolorbox 같은 글상자는 그림이 아니라 본문이므로 인용문으로 옮긴다.
        if boxes and (len(boxes) <= 2 and words >= 15 or any(b.find(class_="ltx_p") and words / len(boxes) >= 15 for b in boxes)):
            inner = "\n\n".join(part for box in boxes for part in self.blocks(box))
            if self.cell_depth:
                return [inner]
            return [_quote(inner)] if inner else []
        node["xmlns"] = "http://www.w3.org/2000/svg"
        for box in node.find_all("foreignObject"):
            for child in box.find_all(True, recursive=False):
                child["xmlns"] = "http://www.w3.org/1999/xhtml"
        for math in node.find_all("math"):
            math["xmlns"] = "http://www.w3.org/1998/Math/MathML"
        name = self._unique_name(f"{_block_id(node.get('id', '')) or 'picture'}.svg")
        asset = Asset(name, data=str(node).encode("utf-8"))
        self.assets.append(asset)
        return [self._image_link(node, asset)]

    def image(self, node: Tag) -> str:
        source = node.get("src") or node.get("data") or ""
        if not source:
            return ""
        if source.startswith("data:"):
            header, _, payload = source.partition(",")
            kind = re.match(r"data:image/([a-z]+)", header)
            if kind is None or ";base64" not in header:
                return ""
            try:
                data = base64.b64decode(payload)
            except binascii.Error:
                return ""
            asset = Asset(self._unique_name(f"{_block_id(node.get('id', '')) or 'image'}.{kind[1]}"), data=data)
            self.assets.append(asset)
            return self._image_link(node, asset)
        url = urljoin(self.base_url, source)
        asset = self.asset_by_url.get(url)
        if asset is None:
            asset = Asset(self._unique_name(unquote(urlparse(url).path.rsplit("/", 1)[-1])), url)
            self.asset_by_url[url] = asset
            self.assets.append(asset)
        return self._image_link(node, asset)

    def _image_link(self, node: Tag, asset: Asset) -> str:
        figure = node.find_parent("figure")
        alt = ""
        while figure is not None and not alt:
            tag = figure.select_one("figcaption .ltx_tag")
            alt = _squash(tag.get_text()).strip(" :.") if tag is not None else ""
            figure = figure.find_parent("figure")
        return f"![{re.sub(r'[][|]', '', alt)}]({asset.link})"

    def _unique_name(self, name: str) -> str:
        name = safe_filename(name.replace(" ", "_")) or "image"
        stem, dot, suffix = name.rpartition(".")
        if not dot:
            stem, suffix = name, ""
        candidate, number = name, 2
        # 맥과 윈도우는 파일 이름의 대소문자를 구분하지 않는다.
        while candidate.lower() in self.asset_names:
            candidate = f"{stem}-{number}{dot}{suffix}"
            number += 1
        self.asset_names.add(candidate.lower())
        return candidate

    # ---- 인라인 ----

    def inline(self, node: Tag | NavigableString) -> str:
        if isinstance(node, NavigableString):
            if type(node) is not NavigableString:  # 주석 등
                return ""
            text = _escape(_squash(str(node)))
            return text.replace("|", "\\|") if self.cell_depth else text
        if _is_skipped(node):
            return ""
        classes = _classes(node)
        if _is_note(node):
            return self.note(node, classes)
        if node.name == "math":
            return self.inline_math(self.tex(node))
        if node.name == "br":
            return "<br>"
        if node.name in ("img", "object", "embed"):
            return self.image(node)
        if node.name == "a":
            return self.link(node)
        if "ltx_font_typewriter" in classes and node.find(["math", "a", "img", "br"]) is None and node.find(class_="ltx_note") is None:
            text = _squash(node.get_text())
            core = text.strip()
            if not core:
                return text
            span = _code_span(core)
            if self.cell_depth:
                span = span.replace("|", "\\|")
            return text.replace(core, span, 1) if text != core else span

        content = "".join(self.inline(child) for child in node.children)
        if not content.strip():
            return content
        if node.name in ("sup", "sub"):
            return f"<{node.name}>{content}</{node.name}>"
        if "ltx_underline" in classes or "ltx_framed_underline" in classes or node.name == "u":
            content = f"<u>{content}</u>"
        if "ltx_font_bold" in classes or node.name in ("b", "strong"):
            content = f"{_BOLD}{content}{_BOLD_END}"
        if "ltx_font_italic" in classes or node.name in ("i", "em"):
            content = f"{_ITALIC}{content}{_ITALIC_END}"
        return content

    def link(self, node: Tag) -> str:
        content = "".join(self.inline(child) for child in node.children)
        href = node.get("href", "")
        if href.startswith("#"):
            target = href[1:]
            if target in self.targets and content.strip():
                return f"[{content}](#^{_block_id(self.targets[target])})"
            return content
        if not content.strip() or not re.match(r"https?://", href):
            return content
        href = re.sub(r"[\s()<>|]", lambda m: f"%{ord(m[0]):02X}", href)
        return f"[{content}]({href})"

    def note(self, node: Tag, classes: set[str]) -> str:
        mark_tag = node.find(class_="ltx_note_mark")
        mark = mark_tag.get_text().strip() if mark_tag is not None else ""
        if "ltx_role_footnotemark" in classes:
            if mark in self.footnote_by_mark:
                return f"[^{self.footnote_by_mark[mark]}]"
            return f"<sup>{_escape(mark)}</sup>" if mark else ""
        body = node.find(class_="ltx_note_content")
        if body is None:
            return ""
        for extra in body.select(".ltx_note_mark, .ltx_tag_note, .ltx_note_type"):
            extra.extract()
        # 각주는 표 밖에 놓이므로 표 안의 규칙을 적용하지 않는다.
        self.footnotes.append("")
        number = len(self.footnotes)
        depth, self.cell_depth = self.cell_depth, 0
        try:
            self.footnotes[number - 1] = "\n\n".join(self.blocks(body))
        finally:
            self.cell_depth = depth
        if mark:
            self.footnote_by_mark[mark] = number
        return f"[^{number}]"
