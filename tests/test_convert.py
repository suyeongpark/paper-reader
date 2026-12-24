import re

import pytest

from paper_reader import latex
from paper_reader.convert import convert

BASE = "https://arxiv.org/html/2606.19348"


def md(body: str) -> str:
    return convert(f'<article class="ltx_document">{body}</article>', BASE).body.strip()


def math(tex: str, display: str = "inline") -> str:
    return (
        f'<math display="{display}"><semantics><mi>x</mi>'
        f'<annotation encoding="application/x-tex">{tex}</annotation></semantics></math>'
    )


def test_inline_math_and_emphasis():
    html = f'<p class="ltx_p">Let <span class="ltx_text ltx_font_bold">all </span>{math("d_{k}")} be.</p>'
    assert md(html) == "Let **all** $d_{k}$ be."


def test_math_followed_by_digit_stays_math():
    assert md(f"<p>{math('x')}5</p>") == "$x$\u200b5"


def test_bold_next_to_letter_uses_html():
    assert md('<p><b>Note:</b>text</p>') == "<strong>Note:</strong>text"


def test_markdown_characters_are_escaped():
    assert md("<p>a * b, $5, &lt;s&gt; #tag snake_case</p>") == r"a \* b, \$5, \<s> \#tag snake_case"
    assert md("<p>1. not a list</p>") == r"1\. not a list"


def test_numbered_equation_with_link():
    html = (
        '<p>See <a href="#S1.E1" class="ltx_ref">1</a>.</p>'
        '<table id="S1.E1" class="ltx_equation ltx_eqn_table"><tbody><tr class="ltx_eqn_row">'
        f'<td class="ltx_eqn_cell">{math("a=b", "block")}</td>'
        '<td class="ltx_eqn_cell ltx_eqn_eqno"><span class="ltx_tag">(1)</span></td></tr></tbody></table>'
    )
    assert md(html) == "See [1](#^S1-E1).\n\n$$\na=b \\tag{1}\n$$\n\n^S1-E1"


def test_link_to_any_line_of_equation_group_points_to_the_block():
    rows = "".join(
        f'<tbody id="S1.E{n}"><tr class="ltx_eqn_row"><td class="ltx_eqn_cell">{math("a")}</td>'
        f'<td class="ltx_eqn_cell">{math("=b")}</td>'
        f'<td class="ltx_eqn_eqno"><span class="ltx_tag">({n})</span></td></tr></tbody>'
        for n in (1, 2)
    )
    out = md(f'<p><a href="#S1.E2">2</a></p><table id="S1.X" class="ltx_equationgroup ltx_eqn_table">{rows}</table>')
    assert "[2](#^S1-X)" in out
    assert out.endswith("\n\n^S1-X")
    assert "a & =b \\tag{1} \\\\\na & =b \\tag{2}" in out


def test_table_with_spans_and_pipes():
    html = (
        '<table class="ltx_tabular"><tr class="ltx_tr">'
        '<td class="ltx_td" rowspan="2">A</td><td class="ltx_td" colspan="2">B</td></tr>'
        f'<tr class="ltx_tr"><td class="ltx_td">{math("|x|")}</td><td class="ltx_td">a|b</td></tr></table>'
    )
    assert md(html) == "| A | B |  |\n| --- | --- | --- |\n|  | $\\vert x\\vert$ | a\\|b |"


def test_figure_image_caption_and_asset():
    document = convert(
        '<article class="ltx_document"><p><a href="#S1.F1">1</a></p>'
        '<figure id="S1.F1" class="ltx_figure"><img src="2606.19348v1/figs/a b.png">'
        '<figcaption><span class="ltx_tag">Figure 1: </span>Cap.</figcaption></figure></article>',
        BASE,
    )
    assert "![Figure 1](images/a_b.png)\n\n**Figure 1:** Cap. ^S1-F1" in document.body
    assert document.assets[0].url == "https://arxiv.org/html/2606.19348v1/figs/a b.png"


def test_same_image_names_do_not_collide():
    document = convert(
        '<article class="ltx_document"><p><img src="a/x.png"><img src="b/X.png"><img src="a/x.png"></p></article>',
        BASE,
    )
    assert [asset.name for asset in document.assets] == ["x.png", "X-2.png"]


def test_svg_wrapping_an_image_yields_the_image():
    document = convert(
        '<article class="ltx_document"><svg><g><foreignObject><img src="v1/a.png"></foreignObject></g></svg></article>',
        BASE,
    )
    assert document.body.strip() == "![](images/a.png)"


def test_inline_svg_keeps_case_sensitive_names():
    document = convert(
        '<article class="ltx_document"><svg id="p.1" viewBox="0 0 1 1"><path d="M0 0"/></svg></article>', BASE
    )
    assert document.assets[0].name == "p-1.svg"
    assert b"viewBox" in document.assets[0].data
    assert b"http://www.w3.org/2000/svg" in document.assets[0].data


def test_code_listing_and_footnote():
    html = (
        '<p>Text<span class="ltx_note ltx_role_footnote"><sup class="ltx_note_mark">1</sup>'
        '<span class="ltx_note_outer"><span class="ltx_note_content"><sup class="ltx_note_mark">1</sup>'
        "Note body.</span></span></span></p>"
        '<div class="ltx_listing ltx_lstlisting ltx_lst_language_Python">'
        '<div class="ltx_listing_data"><a href="data:text/plain;base64,eCA9IDE="></a></div>'
        '<div class="ltx_listingline">x</div></div>'
    )
    assert md(html) == "Text[^1]\n\n```python\nx = 1\n```\n\n[^1]: Note body."


def test_nested_list():
    html = (
        '<ul><li class="ltx_item"><span class="ltx_tag ltx_tag_item">•</span><p>one</p>'
        "<ul><li><p>two</p></li></ul></li></ul>"
    )
    assert md(html) == "- one\n\n  - two"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("a%\n b", "a b"),
        (r"\bm{x}", r"\boldsymbol{x}"),
        (r"\text{if $x$}", r"\text{if \(x\)}"),
        (r"\color[rgb]{1,0,0}x", "x"),
        (r"A\coloneq B", r"A\mathrel{:=} B"),
        (r"a\penalty\ b", r"a\ b"),
    ],
)
def test_latex_clean(source, expected):
    assert re.sub(r"\s+", " ", latex.clean(source)) == expected
