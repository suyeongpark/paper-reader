# paper-reader

arXiv나 허깅페이스의 논문을 수식과 이미지를 유지한 채 옵시디언용 마크다운으로 저장하고, 한국어나 다른 언어로 번역하는 CLI입니다. 맥과 윈도우에서 같은 방식으로 씁니다.

## 설치

[uv](https://docs.astral.sh/uv/getting-started/installation/)가 필요합니다. Python은 없으면 uv가 받습니다.

```
uv tool install git+https://github.com/suyeongpark/paper-reader
```

업데이트는 `uv tool upgrade paper-reader`입니다.

## 사용

PC마다 한 번, 옵시디언 vault 경로를 지정합니다.

```
paper-reader config --vault "<vault 경로>"
```

논문 주소나 arXiv ID를 넘기면 저장됩니다.

```
paper-reader https://arxiv.org/abs/2606.19348
paper-reader https://huggingface.co/papers/2609.19969
paper-reader 2606.19348v1
```

```
<vault>/Papers/<논문 제목>/
├── paper.en.md   원문(파일 이름에 원문의 언어가 붙음)
├── paper.ko.md   한국어 번역본
└── images/
```

| 옵션 | 설명 |
|---|---|
| `--output`, `-o` | vault 대신 저장할 폴더 |
| `--no-translate` | 원문만 저장 |
| `--lang`, `-l` | 번역할 언어(기본값: 한국어) |
| `--pdf` | HTML이 있어도 PDF를 변환 |
| `--pdf-tier basic` | 메모리가 16GB보다 적은 PC에서 PDF를 변환할 때 |
| `--model`, `-m` | 번역에 쓸 모델: `claude-code`, `codex`, `antigravity`, `claude`, `openai`, `gemini` 또는 모델 이름 |
| `--force`, `-f` | 이미 저장된 논문을 덮어쓰기(두 md 파일에 직접 쓴 메모도 사라짐) |

vault 안의 폴더 이름은 `paper-reader config --folder <이름>`으로 바꿉니다.

## 번역

기본값인 `claude-code`는 본인의 Claude 구독 한도를, `codex`는 ChatGPT, `antigravity`는 Google AI 구독 한도를 씁니다. Claude, OpenAI, Gemini API도 쓸 수 있으며, 이때는 사용량만큼 비용이 듭니다. 인증은 PC마다 준비합니다.

| `--model` | 기본 모델 | 인증 |
|---|---|---|
| `claude-code` (기본값) | `claude-opus-5-6` | [Claude Code](https://code.claude.com/docs/en/setup)를 설치하고 구독 계정으로 `/login` |
| `codex` | `gpt-6.2-sol` | [Codex](https://github.com/openai/codex)나 ChatGPT 앱을 설치하고 ChatGPT 계정으로 로그인 |
| `antigravity` | `gemini-helium-low` | [Antigravity CLI](https://antigravity.google/docs)를 설치하고 `agy login`으로 Google 계정에 로그인 |
| `claude` | `claude-opus-5-6` | `ant auth login` 또는 환경 변수 `ANTHROPIC_API_KEY` |
| `openai` | `gpt-6.2-sol` | 환경 변수 `OPENAI_API_KEY` |
| `gemini` | `gemini-3.8-flash` | 환경 변수 `GEMINI_API_KEY` |

```
paper-reader 2606.19348 --model gemini             # 이번만
paper-reader config --model openai                 # 이 PC의 기본값으로
paper-reader config --model claude-sonnet-5-6      # 모델을 직접 지정
```

Claude API를 쓸 때(`--model claude`):

```
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

구독으로 번역할 때:

```
paper-reader 2606.19348
paper-reader 2606.19348 --model claude-code:claude-sonnet-5-6
paper-reader 2606.19348 --model codex
paper-reader 2606.19348 --model antigravity
```

- PC에 설치된 Claude Code, Codex, Antigravity CLI를 실행할 뿐, 로그인 정보는 읽거나 저장하지 않습니다. 본인 계정으로만 쓰세요.
- API 키가 설정되어 있어도 구독을 씁니다. 구독 로그인이 아니면 시작하지 않습니다.
- 같은 구독을 쓰는 다른 작업과 한도를 나눠 씁니다. 한도에 걸리면 멈추고, 풀린 뒤 다시 실행하면 이어서 번역합니다.
- ChatGPT 계정에 따로 산 크레딧이 있으면, 한도를 넘었을 때 Codex가 그 크레딧을 자동으로 쓸 수 있습니다.
- Antigravity에 개인 계정으로 보낸 내용은 Google의 제품 개선에 쓰일 수 있습니다. `agy`의 `/config`에서 끌 수 있습니다.

다른 언어로 번역하려면 `--lang`을 붙입니다. 한 논문에 여러 언어의 번역본을 둘 수 있습니다.

```
paper-reader 2606.19348 --lang jp                  # paper.jp.md
paper-reader translate 2606.19348 --lang zh        # 저장된 논문에 paper.zh.md 추가
paper-reader config --lang jp                      # 이 PC의 기본값으로
```

쓸 수 있는 언어: `ko` `en` `jp` `zh`(간체) `zh-tw`(번체) `es` `fr` `de` `it` `pt` `ru` `uk` `pl` `nl` `tr` `vi` `th` `id` `hi` `ar`

이미 저장한 논문은 번역만 따로 할 수 있습니다.

```
paper-reader translate 2606.19348
paper-reader translate "<논문 폴더>"
```

- Gemini 무료 등급으로 보낸 내용은 Google의 제품 개선에 쓰일 수 있습니다.
- 용어집을 먼저 만든 뒤 여러 부분을 동시에 번역합니다. 수식, 링크, 코드, 표 구조가 원문과 다르면 다시 번역하고, 그래도 다르면 그 부분은 원문으로 남기고 알려 줍니다.
- 중간에 끊기면 다시 실행할 때 끝난 부분은 건너뜁니다.
- 참고문헌, 저자 이름, 코드 블록은 번역하지 않습니다. 원문이 이미 번역할 언어이면 건너뜁니다.
- 예전 버전이 `paper.md`로 저장한 원문도 그대로 번역할 수 있습니다.

## 변환 방식

- arXiv 공식 HTML을 쓰고, 없으면 ar5iv 변환본을 씁니다. 둘 다 없으면 PDF를 변환합니다.
- 수식은 원문의 LaTeX를 그대로 가져와 옵시디언(MathJax)이 모르는 명령만 바꿉니다.
- 참고문헌, 그림, 표, 수식 번호는 옵시디언 블록 링크가 됩니다.
- 마크다운 표는 셀 병합을 지원하지 않아, 병합된 셀은 첫 칸에만 내용을 적고 나머지는 비웁니다.
- 의사 코드는 수식을 살리려고 코드 블록이 아닌 본문으로 저장합니다.

## PDF만 있는 논문

HTML이 없으면 자동으로 PDF를 받아 [MinerU](https://github.com/opendatalab/MinerU)로 변환합니다. 따로 설치할 것은 없고 `uv`가 별도 환경에서 실행합니다. PDF는 외부로 보내지 않고 PC 안에서 처리합니다.

- 처음 한 번은 프로그램과 모델을 합쳐 수 GB를 내려받습니다. 모델은 홈 폴더의 `.mineru`에 저장됩니다.
- 기본 등급(`standard`)은 메모리 16GB를 권장합니다. 부족하면 `--pdf-tier basic`을 쓰세요.
- 수식과 표를 이미지에서 인식하므로 HTML 변환보다 부정확할 수 있습니다.
- 참고문헌, 그림, 수식 번호는 링크가 아닌 일반 글자로 남습니다.

## 개발

```
uv run pytest
uv run paper-reader 2606.19348 -o ./out
```

## 진행 상황

- [x] arXiv HTML → 원문 마크다운과 이미지
- [x] 번역본(기본값 한국어, `paper.ko.md`)
- [x] PDF만 있는 논문
