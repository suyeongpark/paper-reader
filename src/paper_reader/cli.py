"""명령줄 인터페이스."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Annotated, Optional

import typer
from typer.core import TyperGroup

from . import config as settings
from .blocks import language_of, split_front_matter
from .languages import Language, get_language
from .llm import make_llm, resolve_model
from .pdf import DEFAULT_TIER, TIERS
from .save import find_saved, find_source, is_translation, save_paper
from .source import PaperError, make_client, parse_paper_id
from .translate import translate_file


class _DefaultGet(TyperGroup):
    """`paper-reader <주소>`를 `paper-reader get <주소>`로 해석한다."""

    def parse_args(self, ctx, args):
        if args and args[0] not in self.commands and args[0] != "--help":
            args = ["get", *args]
        return super().parse_args(ctx, args)


app = typer.Typer(
    cls=_DefaultGet,
    no_args_is_help=True,
    add_completion=False,
    help="논문을 옵시디언용 마크다운으로 저장합니다. 예: paper-reader https://arxiv.org/abs/1706.03762",
)


ModelOption = Annotated[
    Optional[str], typer.Option("--model", "-m", help="번역에 쓸 모델: 구독은 claude-code(기본값), codex, antigravity. API는 claude, openai, gemini 또는 모델 이름")
]


LangOption = Annotated[
    Optional[str], typer.Option("--lang", "-l", help="번역할 언어: ko(기본값), jp, zh, en, fr 등")
]


def _fail(error: Exception) -> typer.Exit:
    typer.secho(str(error), fg="red", err=True)
    return typer.Exit(1)


@app.command()
def get(
    paper: Annotated[str, typer.Argument(help="arXiv/허깅페이스 논문 주소 또는 arXiv ID")],
    output: Annotated[
        Optional[Path], typer.Option("--output", "-o", help="vault 대신 저장할 폴더")
    ] = None,
    force: Annotated[bool, typer.Option("--force", "-f", help="이미 있으면 덮어쓰기")] = False,
    translate: Annotated[
        bool, typer.Option("--translate/--no-translate", help="번역본도 저장")
    ] = True,
    lang: LangOption = None,
    model: ModelOption = None,
    pdf: Annotated[bool, typer.Option("--pdf", help="HTML이 있어도 PDF를 변환")] = False,
    pdf_tier: Annotated[
        str, typer.Option(help="PDF 변환 품질: standard 또는 basic(메모리가 적은 PC용)")
    ] = DEFAULT_TIER,
) -> None:
    """논문의 원문과 번역본을 저장합니다(명령 이름 생략 가능)."""
    try:
        if pdf_tier not in TIERS:
            raise PaperError(f"--pdf-tier는 {' 또는 '.join(TIERS)}이어야 합니다: {pdf_tier}")
        language = _language(lang)
        paper_id = parse_paper_id(paper)
        parent = output.expanduser() if output else _vault_folder()
        with make_client() as client:
            result = save_paper(
                client,
                paper_id,
                parent,
                force,
                report=lambda message: typer.echo(message, err=True),
                pdf=pdf,
                pdf_tier=pdf_tier,
            )
    except (PaperError, OSError) as error:
        raise _fail(error)
    typer.echo(f"저장했습니다: {result.path} (이미지 {result.images}개)")
    if "ar5iv" in result.source_url:
        typer.secho("arXiv 공식 HTML이 없어 ar5iv 변환본을 썼습니다. 최신 버전과 다를 수 있습니다.", fg="yellow", err=True)
    if "/pdf/" in result.source_url:
        typer.secho("PDF를 인식해 변환했습니다. 수식과 표에 오류가 있을 수 있으니 원문과 비교하세요.", fg="yellow", err=True)
    for url in result.failed_images:
        typer.secho(f"받지 못한 이미지(원격 링크로 남김): {url}", fg="yellow", err=True)
    if translate:
        try:
            _translate(result.path, language, model, force)
        except (PaperError, OSError) as error:
            typer.secho("원문은 저장했지만 번역하지 못했습니다.", fg="yellow", err=True)
            raise _fail(error)


@app.command(name="translate")
def translate_command(
    paper: Annotated[str, typer.Argument(help="저장된 논문의 폴더나 원문 md 경로, 또는 arXiv ID나 주소")],
    output: Annotated[
        Optional[Path], typer.Option("--output", "-o", help="vault 대신 논문을 찾을 폴더")
    ] = None,
    force: Annotated[bool, typer.Option("--force", "-f", help="번역본이 있으면 덮어쓰기")] = False,
    lang: LangOption = None,
    model: ModelOption = None,
) -> None:
    """이미 저장한 논문의 번역본을 만듭니다."""
    try:
        language = _language(lang)
        path = Path(paper).expanduser()
        if path.exists():
            if path.is_dir() or is_translation(path):
                folder = path if path.is_dir() else path.parent
                path = find_source(folder)
                if path is None:
                    raise PaperError(f"폴더에 원문이 없습니다: {folder}")
        else:
            parent = output.expanduser() if output else _vault_folder()
            path = find_saved(parent, parse_paper_id(paper))
        _translate(path, language, model, force)
    except (PaperError, OSError) as error:
        raise _fail(error)


def _language(name: str | None) -> Language:
    return get_language(name or settings.load().lang)


def _translate(path: Path, language: Language, model: str | None, force: bool) -> None:
    _, body = split_front_matter(path.read_text(encoding="utf-8"))
    if language_of(body) == language:
        typer.echo(f"원문이 이미 {language.name}라서 번역하지 않았습니다.")
        return
    llm = make_llm(model or settings.load().model)
    result = translate_file(
        path,
        llm,
        language,
        force,
        report=lambda message: typer.echo(message, err=True),
    )
    typer.echo(f"번역했습니다: {result.path} (토큰: 입력 {result.input_tokens:,}, 출력 {result.output_tokens:,})")
    if summary := llm.summary():
        typer.echo(summary)
    for problem in result.untranslated:
        typer.secho(f"원문으로 남긴 부분: {problem}", fg="yellow", err=True)
    if result.untranslated:
        typer.secho("--force로 다시 실행하면 남은 부분만 다시 번역합니다.", fg="yellow", err=True)


@app.command()
def config(
    vault: Annotated[Optional[Path], typer.Option(help="옵시디언 vault 경로")] = None,
    folder: Annotated[Optional[str], typer.Option(help="vault 안에서 논문을 저장할 폴더")] = None,
    model: ModelOption = None,
    lang: LangOption = None,
) -> None:
    """이 PC의 설정을 보거나 바꿉니다."""
    try:
        current = settings.load()
        if vault is not None:
            vault = vault.expanduser().resolve()
            if not vault.is_dir():
                raise PaperError(f"폴더가 없습니다: {vault}")
            current.vault = str(vault)
        if folder is not None:
            current.folder = folder
        if model is not None:
            resolve_model(model)  # 잘못된 이름이면 저장하지 않는다.
            current.model = model
        if lang is not None:
            current.lang = get_language(lang).code
        if any(value is not None for value in (vault, folder, model, lang)):
            settings.save(current)
    except (PaperError, OSError) as error:
        raise _fail(error)
    typer.echo(f"설정 파일: {settings.config_path()}")
    typer.echo(f"vault: {current.vault or '(없음)'}")
    typer.echo(f"folder: {current.folder}")
    typer.echo(f"model: {resolve_model(current.model)}")
    typer.echo(f"lang: {get_language(current.lang).code} ({get_language(current.lang).name})")


def _vault_folder() -> Path:
    current = settings.load()
    if not current.vault:
        raise PaperError(
            "vault 경로가 설정되지 않았습니다.\n"
            '먼저 실행하세요: paper-reader config --vault "<vault 경로>"\n'
            "또는 --output으로 저장할 폴더를 지정하세요."
        )
    vault = Path(current.vault)
    if not vault.is_dir():
        raise PaperError(f"설정된 vault 폴더가 없습니다: {vault}")
    return vault / current.folder


def main() -> None:
    # 윈도우 콘솔 인코딩으로 표현할 수 없는 글자 때문에 멈추지 않게 한다.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    app()
