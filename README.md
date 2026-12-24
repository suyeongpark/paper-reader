# paper-reader

arXiv나 허깅페이스의 논문을 수식과 이미지를 유지한 채 옵시디언용 마크다운으로 저장하는 CLI입니다. 맥과 윈도우에서 같은 방식으로 씁니다.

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
├── paper.md
└── images/
```

| 옵션 | 설명 |
|---|---|
| `--output`, `-o` | vault 대신 저장할 폴더 |
| `--force`, `-f` | 이미 저장된 논문을 덮어쓰기(`paper.md`에 직접 쓴 메모도 사라짐) |

vault 안의 폴더 이름은 `paper-reader config --folder <이름>`으로 바꿉니다.

## 변환 방식

- arXiv 공식 HTML을 쓰고, 없으면 ar5iv 변환본을 씁니다. 둘 다 없는 논문은 아직 지원하지 않습니다.
- 수식은 원문의 LaTeX를 그대로 가져와 옵시디언(MathJax)이 모르는 명령만 바꿉니다.
- 참고문헌, 그림, 표, 수식 번호는 옵시디언 블록 링크가 됩니다.
- 마크다운 표는 셀 병합을 지원하지 않아, 병합된 셀은 첫 칸에만 내용을 적고 나머지는 비웁니다.
- 의사 코드는 수식을 살리려고 코드 블록이 아닌 본문으로 저장합니다.

## 개발

```
uv run pytest
uv run paper-reader 2606.19348 -o ./out
```

## 진행 상황

- [x] arXiv HTML → 원문 마크다운과 이미지
- [ ] 한국어 번역본(`paper.ko.md`)
- [ ] PDF만 있는 논문
