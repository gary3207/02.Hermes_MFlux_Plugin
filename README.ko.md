# 02.Hermes_MFlux_Plugin

[English](README.md) · **한국어**

Hermes Agent 플러그인 **`mflux`**: 채팅에서 프롬프트를 쓰거나 이미지를 첨부해서 이미지를 **로컬로** 생성·수정합니다.
Hermes 내장 `image_generate` 도구의 이미지 생성 백엔드로 등록되어, Apple silicon에서
[mflux](https://github.com/mflux-community/mflux)(MLX)와 Ming 0.2를 실행합니다. 데이터가 맥 밖으로 나가지 않습니다.

테스트 환경: Mac Studio(M5 Ultra, 512GB), Hermes Desktop, mflux 0.24.0(main `004bbae`).

## 동작 방식

```
프롬프트 / 첨부 이미지 ─► Hermes ─► image_generate ─► mflux 플러그인 ─► mflux-generate-* (또는 Ming) ─► PNG ─► 채팅에 표시
```

- 첨부 이미지가 없으면 **텍스트→이미지** 모델이, 첨부 이미지가 있으면(Hermes가 경로를 `image_url`로 전달) **편집** 모델이 실행됩니다.
- 결과는 `$HERMES_HOME/cache/generated/images/`의 PNG이고, Hermes가 채팅에 바로 보여 줍니다.
- 비율: `landscape` 1344×768, `square` 1024×1024, `portrait` 768×1344. 편집은 원본 비율을 유지하고 최대 1MP로 줄입니다.

## 모델

| 용도 | id | 명령 | 테스트 맥 측정 | 비고 |
|---|---|---|---|---|
| 텍스트→이미지 (기본) | `z-image-turbo` | `mflux-generate-z-image` | 9초 (1344×768, 9스텝) | Apache-2.0, 모든 비율 |
| 텍스트→이미지 | `qwen-image-2512` | `mflux-generate-qwen` | 65초 (1280×768, 20스텝) | Apache-2.0, 디테일·긴 글자에 강함 |
| 텍스트→이미지 | `ming-0.2` | `python -m ming_mlx.generate` | 19초 (1024², 12스텝) | MIT, **정사각형만**, 포스터·이미지 속 글자에 강함, `ming_dir`+`ming_python` 필요 |
| 편집 (기본) | `qwen-image-edit-2511` | `mflux-generate-qwen-edit` | 144초 (1344×768, 20스텝) | Apache-2.0 |
| 편집 | `fibo2-edit-turbo` | `mflux-generate-fibo2-edit` | 약 20초 (8스텝) | **비상업 전용 라이선스** (Bria Fibo) |

가중치는 포함되어 있지 않습니다. mflux가 처음 쓸 때 Hugging Face에서 받거나(Z-Image-Turbo 약 33GB, Qwen-Image-2512 약 58GB,
Qwen-Image-Edit-2511 약 54GB, Fibo 2.0 Edit Turbo 약 24GB) `hf download <저장소>`로 미리 받습니다.
Ming은 MLX 변환본 [`amarck/Ming-Image-0.2-Design-MLX`](https://huggingface.co/amarck/Ming-Image-0.2-Design-MLX)(약 30GB)와 별도 venv가 필요합니다.

## 요구 사항

- `mflux-generate-*` 명령이 있도록 [mflux](https://github.com/mflux-community/mflux)가 설치된 Apple silicon macOS (기본 위치 `~/.local/bin`).
- 플러그인을 지원하는 Hermes Agent. 플러그인은 Hermes 자체 Python 안에서 실행되며 Hermes 내부 모듈(`agent.image_gen_provider`)과 Pillow를 사용합니다.

## 설치

```bash
git clone https://github.com/gary3207/02.Hermes_MFlux_Plugin.git
cd 02.Hermes_MFlux_Plugin
mkdir -p ~/.hermes/plugins/image_gen
rsync -a --exclude tests --exclude __pycache__ source/mflux/ ~/.hermes/plugins/image_gen/mflux/
hermes plugins enable image_gen/mflux
hermes config set image_gen.provider mflux
hermes gateway restart        # 데스크톱 앱도 다시 시작
```

Ming을 쓰려면 추가로:

```bash
hermes config set image_gen.mflux.ming_dir /path/to/Ming-Image-0.2-Design-MLX
hermes config set image_gen.mflux.ming_python /path/to/ming-venv/bin/python
```

`image_gen.provider`를 지정하기 전에는 Hermes가 `image_generate` 도구를 숨깁니다.

**플러그인 파일을 갱신할 때:** 실행 중인 Hermes는 처음 읽은 코드를 계속 씁니다. 새 파일을 복사한 뒤
`hermes plugins disable image_gen/mflux && hermes plugins enable image_gen/mflux`(또는 `hermes gateway restart`)를 실행하세요.

## 사용

- *"아늑한 도서관에서 책 읽는 붉은 여우를 가로로 그려 줘."* → 텍스트→이미지
- 사진을 첨부하고 *"책 제목을 MIND로 바꿔 줘."* → 편집

## 설정 (`config.yaml`의 `image_gen.mflux.*`)

| 키 | 기본값 | 의미 |
|---|---|---|
| `model` | `z-image-turbo` | 텍스트→이미지 모델: `z-image-turbo`, `qwen-image-2512`, `ming-0.2`. 없으면 `image_gen.model`, 그다음 기본값. |
| `edit_model` | `qwen-image-edit-2511` | 편집 모델: `qwen-image-edit-2511`, `fibo2-edit-turbo`. |
| `bin_dir` | `~/.local/bin` | `mflux-generate-*` 명령 위치. |
| `ming_dir` / `ming_python` | 빈 값 | Ming 모델 폴더와 그 venv의 Python. 둘 다 지정하기 전에는 Ming을 쓸 수 없습니다. |
| `timeout_s` | `400` | 이 시간이 지나면 실행을 중단합니다 (Hermes는 도구 호출을 약 420초에 끊습니다). |
| `max_edit_pixels` | `1048576` | 편집 시 이 픽셀 수 이하로 줄입니다. |

## 모델 교체

```bash
hermes config set image_gen.mflux.model qwen-image-2512        # 텍스트→이미지
hermes config set image_gen.mflux.edit_model fibo2-edit-turbo  # 편집
```

모델은 요청마다가 아니라 설정으로 고릅니다. Hermes의 `image_generate` 도구가 모델 인자를 모델에게 노출하지 않기 때문입니다.

## 한계

- 비율은 3종류(가로·정사각·세로)만 가능하고, Ming은 항상 정사각형입니다.
- 편집 원본은 1장만 가능합니다. 휴대폰 사진의 EXIF 회전은 반영합니다.
- 원본은 로컬 파일만 가능합니다. `http(s)` URL은 거부합니다.
- 요청마다 프로세스 하나를 실행하고 대기열은 없습니다. 동시에 두 요청이 오면 모델 두 개가 올라갑니다.

## 문제 해결

- **채팅에 `image_generate`가 없음:** `image_gen.provider`가 `mflux`가 아니거나, 플러그인이 꺼져 있거나, Hermes를 다시 시작하지 않은 경우입니다.
- **`ImportError: cannot import name '_imaging'`:** 다른 Python 환경이 mflux에 섞인 경우입니다. 플러그인은 자식 프로세스에서 `PYTHONPATH`, `PYTHONHOME`, `VIRTUAL_ENV`를 제거합니다. 별도 래퍼에서 다시 넣지 마세요.
- **편집 결과가 이전 모델 같음:** `mflux-generate-qwen-edit`의 기본값은 2509 가중치입니다. 플러그인은 항상 `--model qwen-image-edit-2511`을 지정합니다.
- **`... is not set up`:** `bin_dir`에 명령이 없거나, Ming의 `ming_dir` / `ming_python`이 비어 있습니다.

## 테스트

```bash
~/.hermes/tools/python-3.*/bin/python3 -m unittest discover -s source/mflux/tests -v
```

테스트는 가짜 `mflux`·Ming 명령(셸 스크립트)을 써서 모델을 올리지 않습니다. Hermes의 인터프리터는
`hermes --print-runtime-command python`으로 찾습니다.

## 라이선스

이 플러그인은 MIT입니다. 모델은 각자의 라이선스를 따르며, Fibo 2.0 Edit Turbo는 비상업 용도로만 쓸 수 있습니다.
