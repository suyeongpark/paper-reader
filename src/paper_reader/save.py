"""변환 결과를 vault에 저장한다."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from .convert import Document, convert
from .names import safe_filename
from .pdf import DEFAULT_TIER, convert_pdf
from .source import (
    Metadata,
    NoHtmlError,
    PaperError,
    PaperId,
    fetch,
    fetch_html,
    fetch_metadata,
    fetch_pdf,
)


# 저자가 수백 명인 논문도 있어 앞부분만 적는다.
MAX_AUTHORS = 10


@dataclass
class Result:
    path: Path
    images: int
    source_url: str
    failed_images: list[str] = field(default_factory=list)


def front_matter(paper: PaperId, meta: Metadata, source_url: str) -> str:
    def text(value: str) -> str:
        return json.dumps(value, ensure_ascii=False)  # JSON 문자열은 YAML로도 유효하다.

    lines = ["---", f"title: {text(meta.title)}", "aliases:", f"  - {text(meta.title)}"]
    if meta.authors:
        lines += ["authors:", *(f"  - {text(author)}" for author in meta.authors[:MAX_AUTHORS])]
        if len(meta.authors) > MAX_AUTHORS:
            lines.append(f"author_count: {len(meta.authors)}")
    if meta.published:
        lines.append(f"published: {meta.published}")
    lines += [
        f"arxiv: {text(str(paper))}",
        f"url: https://arxiv.org/abs/{paper}",
        f"source: {source_url}",
        "---",
    ]
    return "\n".join(lines)


def render(paper: PaperId, meta: Metadata, document: Document, source_url: str) -> str:
    parts = [front_matter(paper, meta, source_url), f"# {meta.title}"]
    if meta.authors:
        names = ", ".join(meta.authors[:MAX_AUTHORS])
        more = f" et al. ({len(meta.authors)} authors)" if len(meta.authors) > MAX_AUTHORS else ""
        parts.append(names + more)
    return "\n\n".join([*parts, document.body])


def save_paper(
    client: httpx.Client,
    paper: PaperId,
    parent: Path,
    force: bool = False,
    report: Callable[[str], None] = lambda message: None,
    pdf: bool = False,
    pdf_tier: str = DEFAULT_TIER,
) -> Result:
    report("논문 정보를 받는 중...")
    meta = fetch_metadata(client, paper)
    if meta.title:
        _check_target(parent / _folder_name(meta.title, paper), force)

    document, source_url = _load_document(client, paper, report, pdf, pdf_tier)
    meta.title = meta.title or document.title or str(paper)

    folder = parent / _folder_name(meta.title, paper)
    target = _check_target(folder, force)
    result = Result(target, 0, source_url)
    folder.mkdir(parents=True, exist_ok=True)
    body = document.body
    for number, asset in enumerate(document.assets, 1):
        report(f"이미지 저장 중 ({number}/{len(document.assets)})...")
        data = asset.data
        if data is None:
            data = _download(client, asset.url)
        if data is None:
            # 파일이 없으면 최소한 온라인에서는 보이도록 원격 주소를 남긴다.
            body = body.replace(f"]({asset.link})", f"]({asset.url})")
            result.failed_images.append(asset.url)
            continue
        (folder / "images").mkdir(exist_ok=True)
        (folder / "images" / asset.name).write_bytes(data)
        result.images += 1
    document.body = body
    # 중간에 끊겨도 다시 실행할 수 있도록 본문은 마지막에 쓴다.
    target.write_text(render(paper, meta, document, source_url), encoding="utf-8", newline="\n")
    return result


def _load_document(
    client: httpx.Client, paper: PaperId, report: Callable[[str], None], pdf: bool, pdf_tier: str
) -> tuple[Document, str]:
    if not pdf:
        try:
            report("HTML을 받는 중...")
            page = fetch_html(client, paper)
        except NoHtmlError:
            report("HTML 버전이 없어 PDF를 변환합니다.")
        else:
            report("마크다운으로 변환하는 중...")
            return convert(page.html, page.url), page.url
    report("PDF를 받는 중...")
    file = fetch_pdf(client, paper)
    return convert_pdf(file.data, pdf_tier, report), file.url


def find_saved(parent: Path, paper: PaperId) -> Path:
    """저장된 논문을 arXiv ID로 찾는다."""
    for path in sorted(parent.glob("*/paper.md")):
        with path.open(encoding="utf-8") as file:
            head = file.read(20_000)
        match = re.search(r'^arxiv: "([^"]+)"$', head, re.M)
        if match and match[1] in (str(paper), paper.id):
            return path
    raise PaperError(f"저장된 논문이 없습니다: {paper} ({parent})")


def _folder_name(title: str, paper: PaperId) -> str:
    return safe_filename(title) or safe_filename(str(paper).replace("/", "-"))


def _check_target(folder: Path, force: bool) -> Path:
    target = folder / "paper.md"
    if target.exists() and not force:
        raise PaperError(f"이미 저장된 논문입니다: {target}\n덮어쓰려면 --force를, 번역만 하려면 translate 명령을 쓰세요.")
    return target


def _download(client: httpx.Client, url: str) -> bytes | None:
    try:
        response = fetch(client, url)
    except PaperError:
        return None
    is_page = response.headers.get("content-type", "").startswith("text/html")
    return response.content if response.status_code == 200 and not is_page else None
