"""PC마다 다른 설정(vault 경로 등)."""

from __future__ import annotations

import json
import os
import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path

from platformdirs import user_config_path

from .source import PaperError


@dataclass
class Config:
    vault: str = ""
    folder: str = "Papers"
    model: str = ""
    lang: str = ""


def config_path() -> Path:
    if override := os.environ.get("PAPER_READER_CONFIG"):
        return Path(override)
    return user_config_path("paper-reader", appauthor=False) / "config.toml"


def load() -> Config:
    path = config_path()
    if not path.exists():
        return Config()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        raise PaperError(f"설정 파일을 읽을 수 없습니다: {path} ({error})") from error
    return Config(**{key: str(data[key]) for key in ("vault", "folder", "model", "lang") if key in data})


def save(config: Config) -> Path:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    # JSON 문자열은 TOML 기본 문자열로도 유효하다.
    lines = [f"{key} = {json.dumps(value, ensure_ascii=False)}" for key, value in asdict(config).items()]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return path
