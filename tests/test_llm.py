import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import openai
import pytest
from google import genai

from paper_reader.llm import Gemini, OpenAI, TranslationError, make_llm, resolve_model
from paper_reader.source import PaperError


class Server:
    """실제 SDK가 접속하는 가짜 서버. status와 events를 바꿔 응답을 정한다."""

    def __init__(self):
        self.requests = []
        self.status = 200
        self.events = []
        self.error = {}
        self.cut = False
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                outer.requests.append((self.path, body))
                if outer.status != 200:
                    data, kind = json.dumps({"error": outer.error}).encode(), "application/json"
                else:
                    kind = "text/event-stream"
                    data = "".join(f"data: {json.dumps(event)}\n\n" for event in outer.events).encode()
                self.send_response(outer.status)
                self.send_header("content-type", kind)
                self.send_header("content-length", str(len(data) + (100 if outer.cut else 0)))
                self.end_headers()
                self.wfile.write(data)

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_port}"
        threading.Thread(target=self.http.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()


@pytest.fixture
def server():
    server = Server()
    yield server
    server.http.shutdown()
    server.http.server_close()


def make_openai(server, model="gpt-6.2-sol"):
    return OpenAI(model, openai.OpenAI(api_key="k", base_url=server.url, max_retries=0))


def make_gemini(server, model="gemini-3.8-flash"):
    return Gemini(model, genai.Client(api_key="k", http_options={"base_url": server.url, "retry_options": {"attempts": 1}}))


def openai_events(status="completed", text="안녕"):
    response = {
        "id": "r", "object": "response", "created_at": 0, "model": "m", "output": [], "status": status,
        "parallel_tool_calls": True, "tool_choice": "auto", "tools": [],
        "error": {"code": "server_error", "message": "boom"} if status == "failed" else None,
        "usage": {"input_tokens": 7, "output_tokens": 3, "total_tokens": 10,
                  "input_tokens_details": {"cached_tokens": 0}, "output_tokens_details": {"reasoning_tokens": 0}},
    }
    delta = {"type": "response.output_text.delta", "item_id": "i", "output_index": 0, "content_index": 0,
             "logprobs": [], "sequence_number": 1}
    return [
        *({**delta, "delta": char} for char in text),
        {"type": f"response.{status}", "response": response, "sequence_number": 2},
    ]


def gemini_events(finish="STOP"):
    return [
        {"candidates": [{"content": {"role": "model", "parts": [{"text": "생각", "thought": True}, {"text": "안"}]}}]},
        {"candidates": [{"content": {"role": "model", "parts": [{"text": "녕"}]}, "finishReason": finish}],
         "usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 2, "thoughtsTokenCount": 1}},
    ]


@pytest.mark.parametrize("status", ["completed", "incomplete"])
def test_openai(server, status):
    server.events = openai_events(status)
    llm = make_openai(server)
    assert llm.ask("규칙", "본문") == "안녕"
    assert (llm.input_tokens, llm.output_tokens) == (7, 3)
    path, body = server.requests[0]
    assert path == "/responses"
    assert (body["instructions"], body["input"], body["store"]) == ("규칙", "본문", False)
    assert body["reasoning"] == {"effort": "low"}


def test_openai_failure_in_stream(server):
    server.events = openai_events("failed")
    with pytest.raises(TranslationError, match="boom"):
        make_openai(server).ask("a", "b")


def test_gemini(server):
    server.events = gemini_events()
    llm = make_gemini(server)
    assert llm.ask("규칙", "본문") == "안녕"
    assert (llm.input_tokens, llm.output_tokens) == (7, 3)
    path, body = server.requests[0]
    assert "gemini-3.8-flash:streamGenerateContent" in path
    assert body["systemInstruction"]["parts"][0]["text"] == "규칙"
    assert list(body["generationConfig"]["thinkingConfig"].values()) == ["LOW"]


def test_gemini_blocked_prompt_is_a_refusal(server):
    server.events = [{"promptFeedback": {"blockReason": "PROHIBITED_CONTENT"}}]
    assert make_gemini(server).ask("a", "b") == ""


@pytest.mark.parametrize("make", [make_openai, make_gemini])
@pytest.mark.parametrize(
    ("status", "message"),
    [(401, "인증에 실패"), (403, "쓸 수 없습니다"), (404, "없는 모델"), (429, "사용량 한도"), (400, "오류\\(400\\)")],
)
def test_http_errors(server, make, status, message):
    server.status = status
    server.error = {"code": status, "message": "nope", "status": "X"}
    with pytest.raises(TranslationError, match=message):
        make(server).ask("a", "b")


def test_gemini_invalid_key_is_an_auth_error(server):
    server.status = 400
    server.error = {"code": 400, "message": "API key not valid.", "status": "INVALID_ARGUMENT"}
    with pytest.raises(TranslationError, match="인증에 실패"):
        make_gemini(server).ask("a", "b")


@pytest.mark.parametrize("make", [make_openai, make_gemini])
@pytest.mark.parametrize("cut", [True, False])
def test_stream_that_stops_early(server, make, cut):
    server.cut = cut
    server.events = (openai_events() if make is make_openai else gemini_events())[:1]
    with pytest.raises(TranslationError, match="연결하지 못했습니다"):
        make(server).ask("a", "b")


def test_model_names():
    assert resolve_model("") == "claude-code:claude-opus-5-6"
    assert resolve_model("claude") == "claude-opus-5-6"
    assert resolve_model("OpenAI") == "gpt-6.2-sol"
    assert resolve_model("gemini") == "gemini-3.8-flash"
    assert resolve_model("gpt-6.3-astra") == "gpt-6.3-astra"
    with pytest.raises(PaperError, match="알 수 없는 모델"):
        resolve_model("llama")


def test_missing_keys(monkeypatch):
    for name in ("OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(TranslationError, match="OPENAI_API_KEY"):
        make_llm("openai")
    with pytest.raises(TranslationError, match="GEMINI_API_KEY"):
        make_llm("gemini")
