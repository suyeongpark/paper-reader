import json
import sys

import pytest

from paper_reader.llm import TranslationError, resolve_model
from paper_reader.source import PaperError
from paper_reader.subscription import Antigravity, ClaudeCode, Codex

FAKE = """
import json, os, sys
from pathlib import Path
here = Path(__file__).parent
if sys.argv[1] == "--version":
    sys.exit()
if sys.argv[1:3] == ["auth", "status"]:
    print((here / "status.json").read_text())
    sys.exit()
args = sys.argv[1:]
system = Path(args[args.index("--system-prompt-file") + 1]).read_text(encoding="utf-8")
call = {"args": args, "system": system, "content": sys.stdin.buffer.read().decode("utf-8"), "env": dict(os.environ)}
(here / "call.json").write_text(json.dumps(call))
print((here / "events.jsonl").read_text())
"""


@pytest.fixture
def fake(tmp_path):
    (tmp_path / "claude.py").write_text(FAKE)
    login(tmp_path)
    return tmp_path


def login(folder, method="claude.ai"):
    (folder / "status.json").write_text(json.dumps({"authMethod": method, "apiProvider": "firstParty"}))


def make(*folders):
    return ClaudeCode("claude-opus-5-6", [[sys.executable, str(folder / "claude.py")] for folder in folders])


def events(folder, *items):
    (folder / "events.jsonl").write_text("\n".join(json.dumps(item) for item in items))


def limit(**info):
    return {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", **info}}


def result(text="번역", **extra):
    usage = {"input_tokens": 2, "cache_creation_input_tokens": 10, "output_tokens": 5}
    return {"type": "result", "result": text, "usage": usage, **extra}


def test_ask_uses_subscription_only(fake, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "secret")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "outer")
    windows = {"five_hour": {"utilization": 0.05}, "seven_day": {"utilization": 0.31}}
    events(fake, limit(unifiedWindows=windows), result())
    llm = make(fake)
    assert llm.ask("규칙", "본문 é") == "번역"
    call = json.loads((fake / "call.json").read_text())
    assert (call["system"], call["content"]) == ("규칙", "본문 é")
    assert "--bare" not in call["args"]
    assert "ANTHROPIC_API_KEY" not in call["env"] and "CLAUDE_CODE_SESSION_ID" not in call["env"]
    assert (llm.input_tokens, llm.output_tokens) == (12, 5)
    assert llm.summary() == "구독 한도 사용량: 5시간 5%, 주간 31%"


@pytest.mark.parametrize("method", ["console", "none"])
def test_refuses_without_subscription_login(fake, method):
    login(fake, method)
    with pytest.raises(TranslationError, match="구독 계정"):
        make(fake)


def test_skips_install_without_subscription(fake):
    old = fake / "old"
    old.mkdir()
    (old / "claude.py").write_text(FAKE)
    login(old, "oauth_token")
    assert make(old, fake).command[1] == str(fake / "claude.py")


@pytest.mark.parametrize(
    ("items", "message"),
    [
        ([limit(status="rejected", resetsAt=1798099800), result(is_error=True)], "한도에 걸렸습니다.*풀립니다"),
        ([limit(isUsingOverage=True), result()], "추가 요금"),
        ([result("서버 오류", is_error=True)], "서버 오류"),
        ([], "실패했습니다"),
    ],
)
def test_errors(fake, items, message):
    events(fake, *items)
    with pytest.raises(TranslationError, match=message):
        make(fake).ask("s", "c")


def test_refusal_is_empty(fake):
    events(fake, result("거절", is_error=True, stop_reason="refusal"))
    assert make(fake).ask("s", "c") == ""


FAKE_CODEX = """
import json, os, sys
from pathlib import Path
here = Path(__file__).parent
if sys.argv[1] == "--version":
    print("codex-cli " + (here / "version.txt").read_text())
elif sys.argv[1:3] == ["login", "status"]:
    print((here / "status.txt").read_text(), file=sys.stderr)
else:
    path = next(arg for arg in sys.argv if arg.startswith("model_instructions_file=")).partition("=")[2]
    system = Path(path).read_text(encoding="utf-8")
    call = {"system": system, "content": sys.stdin.buffer.read().decode("utf-8"), "env": dict(os.environ)}
    (here / "call.json").write_text(json.dumps(call))
    print((here / "events.jsonl").read_text())
"""


def codex(folder, version="0.180.0", status="Logged in using ChatGPT"):
    folder.mkdir(exist_ok=True)
    (folder / "codex.py").write_text(FAKE_CODEX)
    (folder / "version.txt").write_text(version)
    (folder / "status.txt").write_text(status)
    return [sys.executable, str(folder / "codex.py")]


def test_codex(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "secret")
    command = codex(tmp_path)
    warning = {"type": "item.completed", "item": {"type": "error", "message": "경고"}}
    message = {"type": "item.completed", "item": {"type": "agent_message", "text": "번역"}}
    events(tmp_path, warning, message, {"type": "turn.completed", "usage": {"input_tokens": 9, "output_tokens": 4}})
    llm = Codex("gpt-6.2-sol", [command])
    assert llm.ask("규칙", "본문 é") == "번역"
    call = json.loads((tmp_path / "call.json").read_text())
    assert (call["system"], call["content"]) == ("규칙", "본문 é")
    assert "OPENAI_API_KEY" not in call["env"]
    assert (llm.input_tokens, llm.output_tokens) == (9, 4)

    events(tmp_path, message, {"type": "turn.failed", "error": {"message": "usage limit"}})
    with pytest.raises(TranslationError, match="usage limit"):
        llm.ask("s", "c")


def test_codex_prefers_newest_subscription_login(tmp_path):
    old = codex(tmp_path / "old", "0.99.0")
    new = codex(tmp_path / "new", "0.180.0-alpha.5")
    api = codex(tmp_path / "api", "0.200.0", "Logged in using an API key")
    assert Codex("gpt-6.2-sol", [old, api, new]).command == new
    with pytest.raises(TranslationError, match="ChatGPT 계정"):
        Codex("gpt-6.2-sol", [api])


FAKE_AGY = """
import json, os, sys
from pathlib import Path
here = Path(__file__).parent
args = sys.argv[1:]
if args[0] == "login":
    print((here / "status.txt").read_text())
elif args[0] == "conversations":
    (here / "cleaned.txt").write_text(" ".join(args))
elif args[0] == "usage":
    print(json.dumps({"command": {"data": {"groups": [{"buckets": [{"remaining_fraction": 0.75}]}]}}}))
else:
    agent = Path(".agents/agents/paper-translator.md").read_text(encoding="utf-8")
    message = json.loads(sys.stdin.buffer.read())
    call = {"args": args, "agent": agent, "content": message["message"]["content"], "env": dict(os.environ)}
    (here / "call.json").write_text(json.dumps(call))
    print((here / "events.jsonl").read_text())
"""


def test_antigravity(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "secret")
    (tmp_path / "agy.py").write_text(FAKE_AGY)
    (tmp_path / "status.txt").write_text("Signed in as someone (Google OAuth).")
    commands = [[sys.executable, str(tmp_path / "agy.py")]]
    usage = {"input_tokens": 9, "output_tokens": 4}
    done = {"status": "SUCCESS", "response": "번역", "conversation_id": "abc", "usage": usage}
    events(tmp_path, {"event": "init"}, {"event": "result", "result": done})
    llm = Antigravity("gemini-helium-low", commands)
    assert llm.ask("규칙", "본문\né") == "번역"
    call = json.loads((tmp_path / "call.json").read_text())
    assert call["agent"].endswith("---\n규칙\n") and call["content"] == "본문\né"
    assert '{"useG1Credits": false}' in call["args"] and "GEMINI_API_KEY" not in call["env"]
    assert (tmp_path / "cleaned.txt").read_text() == "conversations clean --yes abc"
    assert (llm.input_tokens, llm.output_tokens) == (9, 4)
    assert llm.summary() == "구독 한도 사용량: 25%"

    events(tmp_path, {"event": "result", "result": {"status": "ERROR", "error": "quota"}})
    with pytest.raises(TranslationError, match="quota"):
        llm.ask("s", "c")
    (tmp_path / "status.txt").write_text("Signed in with a Gemini API key.")
    with pytest.raises(TranslationError, match="Google 계정"):
        Antigravity("gemini-helium-low", commands)


def test_model_names():
    assert resolve_model("antigravity") == "antigravity:gemini-helium-low"
    assert resolve_model("codex") == "codex:gpt-6.2-sol"
    assert resolve_model(None) == "claude-code:claude-opus-5-6"
    assert resolve_model("claude-code") == "claude-code:claude-opus-5-6"
    assert resolve_model("claude-code:claude-sonnet-5-6") == "claude-code:claude-sonnet-5-6"
    with pytest.raises(PaperError):
        resolve_model("claude-code:gpt-6.2-sol")
