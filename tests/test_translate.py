import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import anthropic
import pytest

from paper_reader import translate
from paper_reader.blocks import find_problem, fix_emphasis, split_blocks, split_front_matter
from paper_reader.languages import get_language
from paper_reader.llm import Claude, TranslationError
from paper_reader.source import PaperError
from paper_reader.translate import translate_file

PAPER = """---
title: "T"
aliases:
  - "T"
arxiv: "2606.19348"
---

# Title here

Min Kim

## 1 Intro

We use $x$ and `code` ([Kim, 2020](#^bib-bib1)). ^S1-F1

$$
a=b
$$

```python
x = 1

y = 2
```

- item one

  nested text

| Name | Value |
| --- | --- |
| Speed | 1 |

## References

- **Kim (2020)** Some paper. ^bib-bib1

## Appendix A More

Last words.
"""


class Server:
    """실제 SDK가 접속하는 가짜 Messages API."""

    def __init__(self):
        self.requests = []
        self.reply = lambda number, text: re.sub(r"(?<![`#-])\b[a-z]{4,}\b(?!`)", "번역", text)
        self.fail_after = None
        self.cut = False
        self.stop_reason = "end_turn"
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                outer.requests.append(body)
                if outer.fail_after is not None and len(outer.requests) > outer.fail_after:
                    data = b'{"type":"error","error":{"type":"invalid_request_error","message":"no credit"}}'
                    self.send_response(400)
                    self.send_header("content-type", "application/json")
                    self.send_header("content-length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                content = body["messages"][0]["content"]
                if "<paper>" in content:
                    text = "용어집입니다\nattention = 어텐션"
                else:
                    text = "\n".join(
                        f'<block id="{n}">\n{outer.reply(int(n), t)}\n</block>'
                        for n, t in re.findall(r'<block id="(\d+)">\n(.*?)\n</block>', content, re.S)
                    )
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                if outer.cut:
                    self.send_header("content-length", "100000")
                self.end_headers()
                usage = {"input_tokens": 10, "output_tokens": 1}
                message = {"id": "m", "type": "message", "role": "assistant", "model": body["model"],
                           "content": [], "stop_reason": None, "stop_sequence": None, "usage": usage}
                for event in (
                    {"type": "message_start", "message": message},
                    {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                    {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}},
                    {"type": "content_block_stop", "index": 0},
                    {"type": "message_delta", "delta": {"stop_reason": outer.stop_reason, "stop_sequence": None},
                     "usage": {"output_tokens": 5}},
                    {"type": "message_stop"},
                ):
                    self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.http.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        client = anthropic.Anthropic(
            api_key="test", base_url=f"http://127.0.0.1:{self.http.server_port}", max_retries=0
        )
        self.llm = Claude("claude-opus-5-6", client)


@pytest.fixture
def server():
    server = Server()
    yield server
    server.http.shutdown()
    server.http.server_close()


@pytest.fixture
def paper(tmp_path, monkeypatch):
    monkeypatch.setattr(translate, "user_cache_path", lambda *args, **kwargs: tmp_path / "cache")
    path = tmp_path / "paper.md"
    path.write_text(PAPER, encoding="utf-8")
    return path


def test_blocks_rebuild_the_source():
    _, body = split_front_matter(PAPER)
    blocks = split_blocks(body)
    assert "\n\n".join(block.source for block in blocks) == body.strip("\n")
    assert all(block.rebuild(block.text) == block.source for block in blocks if block.text)
    kept = [block.source for block in blocks if not block.text]
    assert kept == ["Min Kim", "$$\na=b\n$$", "```python\nx = 1\n\ny = 2\n```", "- **Kim (2020)** Some paper. ^bib-bib1"]


@pytest.mark.parametrize(
    ("source", "translated", "ok"),
    [
        ("Let $x$ be `a`.", "`a`를 $x$라 하자.", True),
        ("Let $x$ be.", "$y$라 하자.", False),
        ("See [Kim](#^a).", "[Kim](#^b) 참고.", False),
        ("## Title", "제목", False),
        ("| a | b |\n| --- | --- |", "| 가 | 나 |\n| --- | --- |", True),
        ("| a | b |\n| --- | --- |", "| 가 |\n| --- | --- |", False),
        ("> a\n> b", "> 가\n나", False),
        ("one", "하나\n\n둘", False),
    ],
)
def test_find_problem(source, translated, ok):
    assert (find_problem(source, translated) == "") is ok


def test_fix_emphasis_before_korean_particles():
    assert fix_emphasis("**주의(attention)**는") == "<strong>주의(attention)</strong>는"
    assert fix_emphasis("**주의**는 `**a.**b` \\*") == "**주의**는 `**a.**b` \\*"
    assert fix_emphasis("**$x$**를") == "<strong>$x$</strong>를"


def test_translate_file(server, paper):
    result = translate_file(paper, server.llm)
    text = result.path.read_text(encoding="utf-8")
    assert result.path.name == "paper.ko.md"
    assert result.untranslated == []
    assert '  - "T (한국어)"' in text and "\nlang: ko\n" in text
    assert "([Kim, 2020](#^bib-bib1)). ^S1-F1" in text
    assert "x = 1\n\ny = 2" in text and "- **Kim (2020)** Some paper." in text
    assert "Last 번역." in text and "\n  번역 번역\n" in text
    assert "attention = 어텐션" in server.requests[1]["system"]
    assert "용어집입니다" not in server.requests[1]["system"]
    assert server.requests[1]["fallbacks"] == "default"
    assert not list((paper.parent / "cache" / "translations").iterdir())


def test_broken_block_is_retried_then_left_in_source(server, paper):
    server.reply = lambda number, text: text.replace("$x$", "x")
    result = translate_file(paper, server.llm)
    assert len(result.untranslated) == 1 and "$x$" in result.untranslated[0]
    assert "We use $x$ and `code`" in result.path.read_text(encoding="utf-8")
    assert len(server.requests) == 1 + translate.MAX_ATTEMPTS
    assert "$x$" in server.requests[-1]["messages"][0]["content"]

    # 다시 실행하면 실패한 블록만 보낸다.
    server.requests.clear()
    server.reply = lambda number, text: text
    assert translate_file(paper, server.llm, force=True).untranslated == []
    assert len(server.requests) == 1
    assert server.requests[0]["messages"][0]["content"].count("<block") == 1


def test_interrupted_translation_resumes(server, paper, monkeypatch):
    monkeypatch.setattr(translate, "CHUNK_CHARS", 20)
    monkeypatch.setattr(translate, "JOBS", 1)
    server.fail_after = 3
    with pytest.raises(TranslationError, match="no credit"):
        translate_file(paper, server.llm)
    assert not paper.with_name("paper.ko.md").exists()
    total = len(translate._make_chunks(split_blocks(split_front_matter(PAPER)[1]), translate._Progress(paper)))
    server.fail_after = None
    server.requests.clear()
    translate_file(paper, server.llm)
    assert len(server.requests) == total - 2


def test_connection_cut_mid_response(server, paper):
    server.cut = True
    with pytest.raises(TranslationError, match="연결하지 못했습니다"):
        translate_file(paper, server.llm)


def test_refusal_leaves_source(server, paper):
    server.stop_reason = "refusal"
    result = translate_file(paper, server.llm)
    assert result.untranslated
    assert "Last words." in result.path.read_text(encoding="utf-8")


def test_translate_to_japanese(server, paper):
    source = paper.rename(paper.with_name("paper.en.md"))
    source.write_text(PAPER.replace('arxiv: "2606.19348"', 'arxiv: "2606.19348"\nlang: en'), encoding="utf-8")
    result = translate_file(source, server.llm, get_language("ja"))
    assert result.path.name == "paper.jp.md"
    text = result.path.read_text(encoding="utf-8")
    assert '  - "T (日本語)"' in text
    assert text.count("\nlang: ") == 1 and "\nlang: ja\n" in text
    glossary, chunk = (request["system"] for request in server.requests[:2])
    assert "일본어 용어" in glossary and "である" in chunk and "図1" in chunk
    assert "한국어" not in chunk and "{" not in glossary + chunk

    with pytest.raises(PaperError, match="이미 영어"):
        translate_file(source, server.llm, get_language("en"))


def test_progress_is_kept_per_language():
    ko, ja = (translate._progress_path("b", "m", get_language(code)) for code in ("ko", "ja"))
    assert ko != ja
