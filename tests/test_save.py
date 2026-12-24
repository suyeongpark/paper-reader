import httpx
import pytest

from paper_reader import source
from paper_reader.names import safe_filename
from paper_reader.save import save_paper
from paper_reader.source import PaperError, PaperId, parse_paper_id

ABS = (
    '<meta name="citation_title" content="A: B?"><meta name="citation_author" content="Kim, Min">'
    '<meta name="citation_author" content=":"><meta name="citation_date" content="2026/01/02">'
)
PAGE = '<article class="ltx_document"><p>Hi <img src="v1/a.png"><img src="v1/gone.png"></p></article>'


def client(html_status: int = 200) -> httpx.Client:
    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.startswith("/abs/"):
            return httpx.Response(200, html=ABS)
        if path.endswith("/a.png"):
            return httpx.Response(200, content=b"PNG")
        if path.endswith("/gone.png"):
            return httpx.Response(404)
        return httpx.Response(html_status, html=PAGE if html_status == 200 else "")

    return httpx.Client(transport=httpx.MockTransport(handle))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2606.19348", PaperId("2606.19348")),
        ("arXiv:2606.19348v2", PaperId("2606.19348", "v2")),
        ("https://arxiv.org/abs/2606.19348", PaperId("2606.19348")),
        ("https://arxiv.org/pdf/2606.19348v1.pdf", PaperId("2606.19348", "v1")),
        ("arxiv.org/html/2606.19348v1/", PaperId("2606.19348", "v1")),
        ("https://huggingface.co/papers/2606.19348?x=1", PaperId("2606.19348")),
        ("https://arxiv.org/abs/hep-th/9711200", PaperId("hep-th/9711200")),
    ],
)
def test_parse_paper_id(text, expected):
    assert parse_paper_id(text) == expected


@pytest.mark.parametrize("text", ["https://example.com/2606.19348", "https://huggingface.co/deepseek-ai", "hello"])
def test_parse_paper_id_rejects(text):
    with pytest.raises(PaperError):
        parse_paper_id(text)


def test_safe_filename():
    assert safe_filename("DeepSeek-V4: Towards A/B?") == "DeepSeek-V4 - Towards AB"
    assert safe_filename("con") == "_con"
    assert not safe_filename("a" * 98 + " . tail").endswith((" ", "."))


def test_save_and_overwrite(tmp_path):
    result = save_paper(client(), PaperId("2606.19348"), tmp_path)
    assert result.path == tmp_path / "A - B" / "paper.md"
    assert (result.path.parent / "images" / "a.png").read_bytes() == b"PNG"
    text = result.path.read_bytes().decode("utf-8")
    assert "\r" not in text
    assert 'title: "A: B?"' in text
    assert "published: 2026-01-02" in text
    assert '  - "Min Kim"\narxiv' not in text and '  - "Min Kim"\npublished' in text
    # 받지 못한 이미지는 원격 주소로 남는다.
    assert len(result.failed_images) == 1
    assert "](https://arxiv.org/html/v1/gone.png)" in text

    with pytest.raises(PaperError, match="--force"):
        save_paper(client(), PaperId("2606.19348"), tmp_path)
    save_paper(client(), PaperId("2606.19348"), tmp_path, force=True)


def test_no_html_version(tmp_path, monkeypatch):
    monkeypatch.setattr(source.time, "sleep", lambda seconds: None)
    with pytest.raises(PaperError, match="HTML 버전이 없는"):
        save_paper(client(404), PaperId("2606.19348"), tmp_path)
    with pytest.raises(PaperError, match="일시적"):
        save_paper(client(503), PaperId("2606.19348"), tmp_path)
    assert list(tmp_path.iterdir()) == []
