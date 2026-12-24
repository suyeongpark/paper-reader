"""지원하는 언어와 원문 언어 감지."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from .source import PaperError


@dataclass(frozen=True)
class Language:
    code: str  # ISO 639 코드. 옵시디언 속성의 lang 값
    name: str  # 한국어 이름
    native: str  # 그 언어로 쓴 이름
    aliases: tuple[str, ...] = ()
    suffix: str = ""  # 파일 이름에 쓸 표기. 비어 있으면 code

    @property
    def filename(self) -> str:
        return f"paper.{self.suffix or self.code}.md"


LANGUAGES = (
    Language("ko", "한국어", "한국어", ("kr", "korean")),
    Language("en", "영어", "English", ("english",)),
    Language("ja", "일본어", "日本語", ("jp", "japanese"), suffix="jp"),
    Language("zh", "중국어(간체)", "简体中文", ("cn", "zh-cn", "zh-hans", "chinese", "중국어")),
    Language("zh-tw", "중국어(번체)", "繁體中文", ("tw", "zh-hant")),
    Language("es", "스페인어", "Español", ("spanish",)),
    Language("fr", "프랑스어", "Français", ("french",)),
    Language("de", "독일어", "Deutsch", ("german",)),
    Language("it", "이탈리아어", "Italiano", ("italian",)),
    Language("pt", "포르투갈어", "Português", ("portuguese",)),
    Language("ru", "러시아어", "Русский", ("russian",)),
    Language("uk", "우크라이나어", "Українська", ("ukrainian",)),
    Language("pl", "폴란드어", "Polski", ("polish",)),
    Language("nl", "네덜란드어", "Nederlands", ("dutch",)),
    Language("tr", "튀르키예어", "Türkçe", ("turkish", "터키어")),
    Language("vi", "베트남어", "Tiếng Việt", ("vn", "vietnamese")),
    Language("th", "태국어", "ไทย", ("thai",)),
    Language("id", "인도네시아어", "Bahasa Indonesia", ("indonesian",)),
    Language("hi", "힌디어", "हिन्दी", ("hindi",)),
    Language("ar", "아랍어", "العربية", ("arabic",)),
)
DEFAULT_LANGUAGE = "ko"

_BY_NAME = {
    name.lower(): language
    for language in LANGUAGES
    for name in (language.code, language.name, language.native, *language.aliases)
}


def get_language(name: str | None) -> Language:
    key = (name or DEFAULT_LANGUAGE).strip().lower().replace("_", "-")
    if language := _BY_NAME.get(key):
        return language
    supported = ", ".join(f"{(item.suffix or item.code)}({item.name})" for item in LANGUAGES)
    raise PaperError(f"지원하지 않는 언어입니다: {name}\n쓸 수 있는 언어: {supported}")


# 라틴 문자를 쓰는 언어는 자주 나오는 기능어로 구분한다.
_COMMON_WORDS = {
    "en": "the of and is that with this are for we",
    "fr": "le les des est une dans que pour nous du",
    "de": "der die und das ist mit von den wir ein",
    "es": "el los las del una que para con por se",
    "it": "il di che della per una sono con gli nel",
    "pt": "os das uma que para com não em por são",
    "nl": "de het een van en dat met voor zijn op",
    "pl": "w z na do jest że się nie oraz dla",
    "tr": "ve bir bu için ile olarak olan da de çok",
    "vi": "và của là các trong cho với được một không",
    "id": "yang dan di dengan untuk ini dari pada adalah dalam",
}


def detect_language(text: str) -> Language:
    """수식과 코드를 뺀 본문의 언어를 추정한다. 알 수 없으면 영어로 본다."""

    def count(pattern: str) -> int:
        return len(re.findall(pattern, text))

    latin = count(r"[A-Za-zÀ-ɏḀ-ỿ]")
    scripts = {
        "ko": count(r"[가-힣]"),
        "ja": count(r"[ぁ-ゖァ-ヺ]"),
        "zh": count(r"[一-鿿]"),
        "ru": count(r"[Ѐ-ӿ]"),
        "th": count(r"[ก-๛]"),
        "hi": count(r"[ऀ-ॿ]"),
        "ar": count(r"[؀-ۿ]"),
    }
    # 일본어 글은 가나와 한자를 섞어 쓴다.
    if scripts["ja"] > 0.1 * scripts["zh"]:
        scripts["ja"] += scripts["zh"]
        scripts["zh"] = 0
    code = max(scripts, key=scripts.__getitem__)
    # 영어 용어를 섞어 쓴 글도 많으므로 절반에 못 미쳐도 그 언어로 본다.
    if scripts[code] > 0.3 * (scripts[code] + latin):
        if code == "ru" and count(r"[іїєґІЇЄҐ]") > 0.01 * scripts["ru"]:
            code = "uk"
        if code == "zh" and count(r"[這個們為與對學習說網絡]") > count(r"[这个们为与对学习说网络]"):
            code = "zh-tw"
        return get_language(code)
    words = Counter(re.findall(r"[^\W\d_]+", text.lower()))
    scores = {code: sum(words[word] for word in common.split()) for code, common in _COMMON_WORDS.items()}
    best = max(scores, key=scores.__getitem__)
    return get_language(best if scores[best] > scores["en"] else "en")
