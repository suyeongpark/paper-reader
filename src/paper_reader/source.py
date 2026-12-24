"""논문 주소 해석과 다운로드."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup


class PaperError(Exception):
    """사용자에게 그대로 보여 줄 수 있는 오류."""


_NEW_ID = r"\d{4}\.\d{4,5}"
_OLD_ID = r"[a-z][a-z-]*(?:\.[A-Z]{2})?/\d{7}"
_ID = re.compile(rf"(?P<id>{_NEW_ID}|{_OLD_ID})(?P<version>v\d+)?(?:\.pdf)?")
_ARXIV_HOSTS = {"arxiv.org", "export.arxiv.org", "ar5iv.org", "ar5iv.labs.arxiv.org"}
_HF_HOSTS = {"huggingface.co", "hf.co"}


class NoHtmlError(PaperError):
    """HTML 버전이 없는 논문."""


@dataclass(frozen=True)
class PaperId:
    id: str
    version: str = ""

    def __str__(self) -> str:
        return self.id + self.version


@dataclass
class Metadata:
    title: str = ""
    authors: list[str] = field(default_factory=list)
    published: str = ""


@dataclass
class PaperHtml:
    html: str
    url: str  # 상대 경로 이미지를 해석할 기준 주소


@dataclass
class PaperPdf:
    data: bytes
    url: str


def parse_paper_id(text: str) -> PaperId:
    """arXiv ID, arXiv 주소, 허깅페이스 논문 주소에서 arXiv ID를 뽑는다."""
    value = re.sub(r"^arxiv:", "", text.strip(), flags=re.I)
    if match := _ID.fullmatch(value):
        return PaperId(match["id"], match["version"] or "")

    parsed = urlparse(value if "://" in value else f"https://{value}")
    host = (parsed.hostname or "").removeprefix("www.")
    path = parsed.path.strip("/")
    if host in _ARXIV_HOSTS:
        path = re.sub(r"^(abs|pdf|html)/", "", path)
    elif host in _HF_HOSTS and path.startswith("papers/"):
        path = path.removeprefix("papers/")
    else:
        raise PaperError(f"arXiv 또는 허깅페이스 논문 주소가 아닙니다: {text}")
    if match := _ID.fullmatch(path):
        return PaperId(match["id"], match["version"] or "")
    raise PaperError(f"주소에서 arXiv ID를 찾을 수 없습니다: {text}")


def make_client() -> httpx.Client:
    return httpx.Client(follow_redirects=True, timeout=60)


def fetch(client: httpx.Client, url: str, attempts: int = 3) -> httpx.Response:
    """일시적인 오류는 재시도하고, 그 외 응답은 상태 코드와 관계없이 돌려준다."""
    for attempt in range(attempts):
        last = attempt == attempts - 1
        try:
            response = client.get(url)
        except httpx.TransportError as error:
            if last:
                raise PaperError(f"연결하지 못했습니다: {url} ({error})") from error
        else:
            if last or response.status_code not in (429, 500, 502, 503, 504):
                return response
        time.sleep(2 * 2**attempt)
    raise AssertionError("unreachable")


def fetch_metadata(client: httpx.Client, paper: PaperId) -> Metadata:
    response = fetch(client, f"https://arxiv.org/abs/{paper}")
    if response.status_code == 404:
        raise PaperError(f"arXiv에 없는 논문입니다: {paper}")
    if response.status_code != 200:
        raise PaperError(f"논문 정보를 받지 못했습니다 (HTTP {response.status_code}): {paper}")
    return parse_metadata(response.text)


def parse_metadata(html: str) -> Metadata:
    soup = BeautifulSoup(html, "html.parser")

    def values(name: str) -> list[str]:
        return [
            " ".join(tag.get("content", "").split())
            for tag in soup.find_all("meta", attrs={"name": name})
        ]

    authors = []
    for name in values("citation_author"):
        family, _, given = name.partition(", ")
        full = f"{given} {family}".strip()
        if any(char.isalpha() for char in full):  # ":" 같은 구분 기호가 섞여 있을 때가 있다.
            authors.append(full)
    return Metadata(
        title=next(iter(values("citation_title")), ""),
        authors=authors,
        published=next(iter(values("citation_date")), "").replace("/", "-"),
    )


def fetch_html(client: httpx.Client, paper: PaperId) -> PaperHtml:
    """arXiv 공식 HTML을 먼저 찾고, 없으면 ar5iv를 쓴다."""
    failures = []
    for url in (
        f"https://arxiv.org/html/{paper}",
        f"https://ar5iv.labs.arxiv.org/html/{paper.id}",
    ):
        response = fetch(client, url)
        # ar5iv는 변환본이 없으면 200으로 arXiv 초록 페이지로 넘긴다.
        if response.status_code == 200 and "ltx_document" in response.text:
            return PaperHtml(response.text, str(response.url))
        failures.append(response.status_code)
    if any(code == 429 or code >= 500 for code in failures):
        raise PaperError("서버가 일시적으로 응답하지 않습니다. 잠시 후 다시 시도하세요.")
    raise NoHtmlError(f"{paper}: HTML 버전이 없는 논문입니다.")


def fetch_pdf(client: httpx.Client, paper: PaperId) -> PaperPdf:
    url = f"https://arxiv.org/pdf/{paper}"
    response = fetch(client, url)
    if response.status_code != 200:
        raise PaperError(f"PDF를 받지 못했습니다 (HTTP {response.status_code}): {url}")
    return PaperPdf(response.content, url)
