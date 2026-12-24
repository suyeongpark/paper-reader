"""명령줄 인터페이스."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Annotated, Optional

import typer
from typer.core import TyperGroup

from . import config as settings
from .save import save_paper
from .source import PaperError, make_client, parse_paper_id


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
) -> None:
    """논문 하나를 저장합니다(명령 이름 생략 가능)."""
    try:
        paper_id = parse_paper_id(paper)
        parent = output.expanduser() if output else _vault_folder()
        with make_client() as client:
            result = save_paper(client, paper_id, parent, force, report=lambda m: typer.echo(m, err=True))
    except (PaperError, OSError) as error:
        raise _fail(error)
    typer.echo(f"저장했습니다: {result.path} (이미지 {result.images}개)")
    if "ar5iv" in result.source_url:
        typer.secho("arXiv 공식 HTML이 없어 ar5iv 변환본을 썼습니다. 최신 버전과 다를 수 있습니다.", fg="yellow", err=True)
    for url in result.failed_images:
        typer.secho(f"받지 못한 이미지(원격 링크로 남김): {url}", fg="yellow", err=True)


@app.command()
def config(
    vault: Annotated[Optional[Path], typer.Option(help="옵시디언 vault 경로")] = None,
    folder: Annotated[Optional[str], typer.Option(help="vault 안에서 논문을 저장할 폴더")] = None,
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
        if vault is not None or folder is not None:
            settings.save(current)
    except (PaperError, OSError) as error:
        raise _fail(error)
    typer.echo(f"설정 파일: {settings.config_path()}")
    typer.echo(f"vault: {current.vault or '(없음)'}")
    typer.echo(f"folder: {current.folder}")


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
