"""API 대신 이 PC에 로그인된 Claude Code, Codex, Antigravity를 불러 구독 한도로 번역한다."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from abc import abstractmethod
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

from .llm import LLM, MAX_OUTPUT_TOKENS, TranslationError

TIMEOUT = 30 * 60
_USE_API = "API를 쓰려면 --model claude, openai, gemini 중 하나를 붙이세요."


class _Tool(LLM):
    """구독 계정으로 로그인된 명령줄 도구. 로그인 정보는 도구만 다루고 여기서는 읽지 않는다."""

    program: str
    bundled: tuple[str, ...]  # 앱이나 VS Code 확장에 든 실행 파일의 폴더(홈 폴더 기준)
    env_prefixes: tuple[str, ...]  # API 키가 구독보다 먼저 쓰이지 않게 지울 환경 변수
    env_keep: str  # 설정 폴더의 위치는 남긴다.
    login: str
    setup_url: str

    def __init__(self, model: str, commands: list[list[str]] | None = None) -> None:
        super().__init__(model)
        commands = commands or self._find()
        if len(commands) > 1:
            # 여러 벌 설치되어 있으면 로그인 상태와 지원 모델이 다를 수 있어 새 버전부터 본다.
            commands = sorted(commands, key=self._version, reverse=True)
        for self.command in commands:
            if self._uses_subscription():
                return
        raise TranslationError(
            f"{self.name}: 구독 계정으로 로그인되어 있지 않습니다.\n최신 버전으로 올리고 {self.login}\n{_USE_API}"
        )

    @abstractmethod
    def _uses_subscription(self) -> bool:
        """구독이 아닌 로그인이면 API 요금이 나갈 수 있어 쓰지 않는다."""

    def _find(self) -> list[list[str]]:
        name = f"{self.program}.exe" if sys.platform == "win32" else self.program
        found = [shutil.which(self.program), Path.home() / ".local" / "bin" / name]
        for folder in self.bundled:
            found += Path.home().glob(f"{folder}/{name}")
        if sys.platform == "darwin" and self.program == "codex":
            found.append(Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex"))
        commands = [[path] for path in dict.fromkeys(str(path) for path in found if path and Path(path).is_file())]
        if not commands:
            raise TranslationError(f"{self.name}: 설치된 프로그램을 찾지 못했습니다. {self.setup_url}\n{_USE_API}")
        return commands

    def _version(self, command: list[str]) -> tuple[int, ...]:
        self.command = command
        match = re.search(r"(\d+)\.(\d+)\.(\d+)", self._run(["--version"]).stdout)
        return tuple(map(int, match.groups())) if match else (0,)

    def _environment(self) -> dict[str, str]:
        return {
            key: value
            for key, value in os.environ.items()
            if key.upper() == self.env_keep or not key.upper().startswith(self.env_prefixes)
        }

    def _run(self, args: list[str], content: str = "", cwd: str | None = None) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(
                [*self.command, *args],
                input=content,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                env=self._environment(),
                cwd=cwd,
                timeout=TIMEOUT,
            )
        except subprocess.TimeoutExpired as error:
            raise TranslationError(f"{self.name}: 응답이 없습니다.") from error
        except OSError as error:
            raise TranslationError(f"{self.name}: 실행하지 못했습니다. {error}") from error


def _events(output: str) -> Iterator[dict[str, Any]]:
    for line in output.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            yield event


class ClaudeCode(_Tool):
    name = "Claude Code"
    program = "claude"
    bundled = (".vscode/extensions/anthropic.claude-code-*/resources/native-binary",)
    # 다른 Claude Code 세션의 변수도 물려주지 않는다.
    env_prefixes = ("ANTHROPIC_", "CLAUDE")
    env_keep = "CLAUDE_CONFIG_DIR"
    login = "/login으로 Claude 구독 계정에 로그인하세요."
    setup_url = "https://code.claude.com/docs/en/setup"

    def __init__(self, model: str, commands: list[list[str]] | None = None) -> None:
        self.usage: dict[str, float] = {}
        super().__init__(model, commands)

    def _environment(self) -> dict[str, str]:
        return super()._environment() | {"CLAUDE_CODE_MAX_OUTPUT_TOKENS": str(MAX_OUTPUT_TOKENS)}

    def _uses_subscription(self) -> bool:
        try:
            status = json.loads(self._run(["auth", "status"]).stdout)
        except ValueError:
            return False
        return status.get("authMethod") == "claude.ai" and status.get("apiProvider") == "firstParty"

    def ask(self, system: str, content: str) -> str:
        # 작업 폴더의 CLAUDE.md나 설정이 섞이지 않게 빈 폴더에서 도구 없이 실행한다.
        with tempfile.TemporaryDirectory() as folder:
            rules = Path(folder, "system.txt")
            rules.write_text(system, encoding="utf-8", newline="\n")
            done = self._run(
                [
                    "-p",
                    "--model", self.model,
                    "--effort", "low",
                    "--system-prompt-file", str(rules),
                    "--tools", "",
                    "--setting-sources", "",
                    "--strict-mcp-config",
                    "--disable-slash-commands",
                    "--no-session-persistence",
                    "--output-format", "stream-json",
                    "--verbose",
                ],
                content,
                folder,
            )  # fmt: skip
        result: dict[str, Any] | None = None
        limit: dict[str, Any] = {}
        for event in _events(done.stdout):
            if event.get("type") == "rate_limit_event":
                limit = event.get("rate_limit_info") or {}
            elif event.get("type") == "result":
                result = event
        with self._lock:
            for name, window in (limit.get("unifiedWindows") or {}).items():
                if window.get("utilization") is not None:
                    self.usage[name] = max(window["utilization"], self.usage.get(name, 0))
        if result:
            usage = result.get("usage") or {}
            self._count(
                sum(usage.get(key) or 0 for key in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")),
                usage.get("output_tokens"),
            )
        if limit.get("status") == "rejected":
            resets = limit.get("resetsAt")
            when = f" {datetime.fromtimestamp(resets):%m월 %d일 %H:%M}에 풀립니다." if resets else ""
            raise TranslationError(f"Claude 구독 한도에 걸렸습니다.{when}")
        if limit.get("isUsingOverage"):
            raise TranslationError("Claude 구독 한도를 다 써서 추가 요금이 나가는 상태이므로 멈췄습니다.")
        if result is None:
            raise TranslationError(f"Claude Code가 실패했습니다: {(done.stderr or done.stdout).strip()[-500:]}")
        if result.get("stop_reason") == "refusal":
            return ""
        if result.get("is_error"):
            raise TranslationError(f"Claude Code 오류: {result.get('result') or result.get('subtype')}")
        return result.get("result") or ""

    def summary(self) -> str:
        names = {"five_hour": "5시간", "seven_day": "주간"}
        parts = [f"{label} {self.usage[key]:.0%}" for key, label in names.items() if key in self.usage]
        return f"구독 한도 사용량: {', '.join(parts)}" if parts else ""


class Codex(_Tool):
    name = "Codex"
    program = "codex"
    bundled = (".vscode/extensions/openai.chatgpt-*/bin/*",)
    env_prefixes = ("OPENAI_", "CODEX_")
    env_keep = "CODEX_HOME"
    login = "codex login으로 ChatGPT 계정에 로그인하세요."
    setup_url = "https://github.com/openai/codex"

    def _uses_subscription(self) -> bool:
        done = self._run(["login", "status"])
        return "using ChatGPT" in done.stdout + done.stderr

    def ask(self, system: str, content: str) -> str:
        with tempfile.TemporaryDirectory() as folder:
            rules = Path(folder, "system.txt")
            rules.write_text(system, encoding="utf-8", newline="\n")
            settings = {
                "model_instructions_file": rules,
                "model_reasoning_effort": "low",
                "approval_policy": "never",
                "web_search": "disabled",
                "project_doc_max_bytes": 0,
                "features.shell_tool": "false",
                "features.view_image": "false",
                "features.apps": "false",
                "features.multi_agent": "false",
            }
            done = self._run(
                [
                    "exec",
                    "--json",
                    "--ephemeral",
                    "--skip-git-repo-check",
                    "--ignore-user-config",
                    "--ignore-rules",
                    "--sandbox", "read-only",
                    "--model", self.model,
                    *(part for key, value in settings.items() for part in ("-c", f"{key}={value}")),
                    "-",
                ],
                content,
                folder,
            )  # fmt: skip
        text = ""
        completed = False
        problem = ""
        for event in _events(done.stdout):
            kind = event.get("type")
            if kind == "item.completed" and event["item"].get("type") == "agent_message":
                text = event["item"].get("text") or ""
            elif kind == "turn.completed":
                completed = True
                usage = event.get("usage") or {}
                self._count(usage.get("input_tokens"), usage.get("output_tokens"))
            elif kind == "turn.failed":
                problem = (event.get("error") or {}).get("message") or ""
        if not completed:
            problem = problem or (done.stderr or done.stdout).strip()[-500:]
            raise TranslationError(f"Codex 오류(구독 한도나 모델 이름을 확인하세요): {problem}")
        return text


class Antigravity(_Tool):
    """Google AI 구독. 개인 계정은 Gemini CLI 대신 Antigravity CLI(agy)를 써야 한다."""

    name = "Antigravity"
    program = "agy"
    bundled = ()
    env_prefixes = ("GEMINI_", "GOOGLE_", "AGY_")
    env_keep = ""
    login = "agy login으로 Google 계정에 로그인하세요."
    setup_url = "https://antigravity.google/docs"

    def _uses_subscription(self) -> bool:
        done = self._run(["login", "--status"])
        return done.returncode == 0 and "Google OAuth" in done.stdout + done.stderr

    def ask(self, system: str, content: str) -> str:
        with tempfile.TemporaryDirectory() as folder:
            # 기본 지침과 도구를 뺀 에이전트를 작업 폴더에 두고 고른다.
            agent = Path(folder, ".agents", "agents", "paper-translator.md")
            agent.parent.mkdir(parents=True)
            agent.write_text(
                "---\nname: paper-translator\ndescription: Translates papers.\n"
                f"tools: []\nexcludeDefaultComponents: true\n---\n{system}\n",
                encoding="utf-8",
                newline="\n",
            )
            done = self._run(
                [
                    "--agent", "paper-translator",
                    "--model", self.model,
                    # 한도를 넘어도 따로 산 크레딧은 쓰지 않는다.
                    "--settings", json.dumps({"useG1Credits": False}),
                    "--input-format", "stream-json",
                    "--output-format", "stream-json",
                    "--disable-slash-commands",
                    "--no-server",
                ],
                json.dumps({"event": "user", "message": {"content": content}}) + "\n",
                folder,
            )  # fmt: skip
        result = next((event["result"] for event in _events(done.stdout) if event.get("event") == "result"), {})
        if conversation := result.get("conversation_id"):
            # 번역 조각마다 대화 기록이 쌓이므로 방금 만든 것만 지운다.
            self._run(["conversations", "clean", "--yes", conversation])
        usage = result.get("usage") or {}
        self._count(usage.get("input_tokens"), usage.get("output_tokens"))
        if result.get("status") != "SUCCESS":
            problem = result.get("error") or (done.stderr or done.stdout).strip()[-500:]
            raise TranslationError(f"Antigravity 오류(구독 한도나 모델 이름을 확인하세요): {problem}")
        return result.get("response") or ""

    def summary(self) -> str:
        try:
            groups = json.loads(self._run(["usage", "--json"]).stdout)["command"]["data"]["groups"]
            used = [1 - bucket["remaining_fraction"] for group in groups for bucket in group["buckets"]]
        except (ValueError, KeyError, TypeError):
            return ""
        return f"구독 한도 사용량: {max(used):.0%}" if used else ""
