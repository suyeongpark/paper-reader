import pytest
from typer.testing import CliRunner

from paper_reader import cli
from paper_reader.languages import LANGUAGES, detect_language, get_language
from paper_reader.source import PaperError


@pytest.mark.parametrize(
    ("name", "filename"),
    [("", "paper.ko.md"), ("jp", "paper.jp.md"), ("ja", "paper.jp.md"), ("일본어", "paper.jp.md"),
     ("Japanese", "paper.jp.md"), ("en", "paper.en.md"), ("zh_TW", "paper.zh-tw.md")],
)
def test_file_names(name, filename):
    assert get_language(name).filename == filename


def test_unknown_language_lists_choices():
    with pytest.raises(PaperError, match="jp\\(일본어\\)"):
        get_language("xx")
    assert len({language.filename for language in LANGUAGES}) == len(LANGUAGES)


@pytest.mark.parametrize(
    ("code", "text"),
    [
        ("en", "We propose a model (모델) and show that the results are good."),
        ("ko", "이 논문은 Transformer 구조를 제안한다."),
        ("ja", "本論文では、新しい注意機構である Transformer を提案する。"),
        ("zh", "本文提出了一种新的网络结构，这个模型完全基于注意力机制。"),
        ("zh-tw", "本文提出了一種新的網絡結構，這個模型完全基於注意力機制。"),
        ("ru", "Мы предлагаем новую архитектуру."),
        ("uk", "Ми пропонуємо нову архітектуру її моделі."),
        ("fr", "Nous proposons une architecture pour les modèles dans le domaine du langage."),
        ("de", "Wir schlagen eine Architektur vor, die mit der Aufmerksamkeit arbeitet und schnell ist."),
        ("es", "Proponemos una arquitectura para los modelos que se basa en la atención del sistema."),
        ("en", ""),
    ],
)
def test_detect_language(code, text):
    assert detect_language(text).code == code


def test_cli_picks_the_source_and_skips_same_language(tmp_path, monkeypatch):
    monkeypatch.setenv("PAPER_READER_CONFIG", str(tmp_path / "config.toml"))
    (tmp_path / "paper.en.md").write_text("We show that the model is good.\n", encoding="utf-8")
    (tmp_path / "paper.ko.md").write_text("---\ntranslated_by: m\n---\n\n번역이다.\n", encoding="utf-8")
    calls = []
    monkeypatch.setattr(cli, "make_llm", lambda model: "llm")

    def fake_translate(path, llm, language, force, report):
        calls.append((path.name, language.code))
        raise PaperError("stop")

    monkeypatch.setattr(cli, "translate_file", fake_translate)
    run = lambda *args: CliRunner().invoke(cli.app, ["translate", *args])  # noqa: E731
    run(str(tmp_path), "--lang", "jp")
    run(str(tmp_path / "paper.ko.md"), "--lang", "zh")
    assert calls == [("paper.en.md", "ja"), ("paper.en.md", "zh")]
    result = run(str(tmp_path), "--lang", "en")
    assert result.exit_code == 0 and "이미 영어" in result.output
    assert run(str(tmp_path), "--lang", "xx").exit_code == 1

    CliRunner().invoke(cli.app, ["config", "--lang", "jp"])
    run(str(tmp_path))
    assert calls[-1] == ("paper.en.md", "ja")
