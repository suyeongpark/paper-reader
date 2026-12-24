import subprocess
import zipfile

import httpx
import pytest

from paper_reader import pdf
from paper_reader.pdf import clean_markdown, convert_pdf, read_result
from paper_reader.save import save_paper
from paper_reader.source import PaperError, PaperId

ABS = '<meta name="citation_title" content="T"><meta name="citation_author" content="Kim, Min">'


def clean(markdown: str) -> str:
    return clean_markdown(markdown)[1].strip()


def test_title_and_heading_levels():
    title, body = clean_markdown("# Paper $x$\n\n## Abstract\n\n## 1 A\n\n## 3.2.1 B\n\n## A.1 C\n\n# 2. D")
    assert title == "Paper $x$"
    assert body.split("\n\n") == ["## Abstract", "## 1 A", "#### 3.2.1 B", "### A.1 C", "## 2. D\n"]


def test_math_is_cleaned():
    assert clean("Let $ \\bm {x} $5 be") == "Let $\\boldsymbol {x}$\u200b5 be"
    assert clean("$$\na%c\nb\\tag{1}\n$$") == "$$\nab\\tag{1}\n$$"


def test_only_last_equation_number_is_a_tag():
    assert clean("$$\na\\tag{1} b\\tag{2}\n$$") == "$$\na\\qquad \\text{(1)} b\\tag{2}\n$$"


def test_doubled_letters_are_merged_only_when_systematic():
    assert clean("𝑞𝑞(𝑡𝑡) = 𝛼𝛼") == "𝑞(𝑡) = 𝛼"
    assert clean("𝑞𝑞 𝑎 𝑏 𝑐 𝑑") == "𝑞𝑞 𝑎 𝑏 𝑐 𝑑"


def test_html_table_becomes_markdown():
    html = (
        '<table><tr><td rowspan="2">M</td><td colspan="2">A|B</td></tr>'
        "<tr><td> $|x|$ </td><td>10<sup>2</sup></td></tr></table>"
    )
    assert clean(html) == "| M | A\\|B |  |\n| --- | --- | --- |\n|  | $\\vert x\\vert$ | 10<sup>2</sup> |"


def test_footnote_caption_and_code():
    note = '<small><span class="docvortex-page-footnote" style="color:#6b7280"><sup>1</sup>Note $x$.</span></small>'
    assert clean(note) == "<small><sup>1</sup>Note $x$.</small>"
    assert clean("Figure 1: Cap") == "**Figure 1:** Cap"
    assert clean("Figure 1 shows") == "Figure 1 shows"
    assert clean("```\n# a\n\n<table>\n```") == "```\n# a\n\n<table>\n```"


def make_zip(path, markdown="# T\n\nHi\n\n![](images/a.webp)"):
    with zipfile.ZipFile(path, "w") as file:
        file.writestr("markdown.md", markdown)
        file.writestr("images/a.webp", b"A")
        file.writestr("images/unused.webp", b"B")


def test_read_result_keeps_only_used_images(tmp_path):
    make_zip(tmp_path / "r.zip")
    document = read_result(tmp_path / "r.zip")
    assert [(asset.name, asset.data) for asset in document.assets] == [("a.webp", b"A")]


def fake_run(command, cwd, **kwargs):
    if "parse" in command:
        (cwd / "out").mkdir()
        make_zip(cwd / "out" / "paper.zip")
    return subprocess.CompletedProcess(command, 0, stdout=b"")


def test_falls_back_to_pdf_without_html(tmp_path, monkeypatch):
    monkeypatch.setattr(pdf.subprocess, "run", fake_run)
    monkeypatch.setenv("UV", "uv")

    def handle(request):
        if request.url.path.startswith("/abs/"):
            return httpx.Response(200, html=ABS)
        if request.url.path.startswith("/pdf/"):
            return httpx.Response(200, content=b"%PDF-1.5")
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handle))
    result = save_paper(client, PaperId("2612.31366"), tmp_path)
    text = result.path.read_text(encoding="utf-8")
    assert "source: https://arxiv.org/pdf/2612.31366" in text
    assert "# T\n\nMin Kim\n\nHi\n\n![](images/a.webp)\n" in text
    assert (tmp_path / "T" / "images" / "a.webp").read_bytes() == b"A"


def test_conversion_failure_is_reported(monkeypatch):
    monkeypatch.setenv("UV", "uv")
    monkeypatch.setattr(
        pdf.subprocess, "run", lambda command, **kwargs: subprocess.CompletedProcess(command, 1, stdout=b"out of memory")
    )
    with pytest.raises(PaperError, match="변환하지 못했습니다"):
        convert_pdf(b"%PDF-1.5")
    with pytest.raises(PaperError, match="PDF가 아닙니다"):
        convert_pdf(b"<html>")
