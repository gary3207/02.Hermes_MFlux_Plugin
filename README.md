# 02.Hermes_MFlux_Plugin

**English** · [한국어](README.ko.md)

Hermes Agent plugin **`mflux`**: generate and edit images **locally** from the chat, by prompt or by attaching an image.
It registers as an image-generation backend for Hermes' built-in `image_generate` tool and runs
[mflux](https://github.com/mflux-community/mflux) (MLX) and Ming 0.2 on Apple silicon. Nothing leaves the machine.

Tested on a Mac Studio (M5 Ultra, 512 GB), Hermes Desktop, mflux 0.24.0 (main `004bbae`).

## How it works

```
chat prompt ─► Hermes ─► image_generate ─► mflux plugin ─► text-to-image model ─► PNG ─► shown in chat
attached image ─────────────────────────────────────────────► edit model ───────┘
```

- **No image attached:** the text-to-image model in `image_gen.mflux.model` runs.
- **Image attached:** Hermes passes the file path as `image_url` and the **edit model** in `image_gen.mflux.edit_model` runs. The text-to-image setting is not used for attached images.
- Each request starts a new process that loads the model and exits, so memory is released after every image. There is no resident server.
- Results are PNG files under `$HERMES_HOME/cache/generated/images/`; Hermes shows them inline.
- Aspect ratios: `landscape` 1344×768, `square` 1024×1024, `portrait` 768×1344. Edits keep the source's shape (EXIF rotation from phone photos is applied) and are scaled to at most 1 MP.

## Models

| Role | id | Command | Measured in Hermes Desktop (1344×768 unless noted) | Peak memory | Notes |
|---|---|---|---|---|---|
| text → image (default) | `z-image-turbo` | `mflux-generate-z-image` | 8.8 s (9 steps) | ~26 GB | Apache-2.0, any aspect ratio |
| text → image | `qwen-image-2512` | `mflux-generate-qwen` | 65.4 s (20 steps) | ~57 GB | Apache-2.0, most detail, long text |
| text → image | `ming-0.2` | `python -m ming_mlx.generate` | 9.6 s (1024², 12 steps) | ~20 GB | MIT, **square only**, good at posters and in-image text, **no input image**, needs `ming_dir` + `ming_python` |
| edit (default) | `qwen-image-edit-2511` | `mflux-generate-qwen-edit` | 144–156 s (20 steps) | ~59 GB | Apache-2.0, verified on a real phone photo |
| edit | `fibo2-edit-turbo` | `mflux-generate-fibo2-edit` | about 21 s (8 steps, 1280×768, command line) | ~18 GB | **Non-commercial licence** (Bria Fibo); not yet run through Hermes |

Weights are not included. mflux downloads them from Hugging Face on first use (Z-Image-Turbo about 33 GB, Qwen-Image-2512 about 58 GB,
Qwen-Image-Edit-2511 about 54 GB, Fibo 2.0 Edit Turbo about 24 GB), or fetch them with `hf download <repo>`.
Ming needs the MLX port [`amarck/Ming-Image-0.2-Design-MLX`](https://huggingface.co/amarck/Ming-Image-0.2-Design-MLX) (about 30 GB) and its own venv.

## Requirements

- Apple silicon macOS with [mflux](https://github.com/mflux-community/mflux) installed so that `mflux-generate-*` exist (default location `~/.local/bin`).
- Hermes Agent with plugin support. The plugin runs inside Hermes' own Python and uses Hermes' modules (`agent.image_gen_provider`) and Pillow.

## Install

```bash
git clone https://github.com/gary3207/02.Hermes_MFlux_Plugin.git
cd 02.Hermes_MFlux_Plugin
mkdir -p ~/.hermes/plugins/image_gen
rsync -a --exclude tests --exclude __pycache__ source/mflux/ ~/.hermes/plugins/image_gen/mflux/
hermes plugins enable image_gen/mflux
hermes config set image_gen.provider mflux
hermes gateway restart        # and restart the desktop app
```

Optional, for Ming:

```bash
hermes config set image_gen.mflux.ming_dir /path/to/Ming-Image-0.2-Design-MLX
hermes config set image_gen.mflux.ming_python /path/to/ming-venv/bin/python
```

Until `image_gen.provider` is set, Hermes hides the `image_generate` tool.

**Updating the plugin files:** the running Hermes keeps the code it loaded. After copying new files, run
`hermes plugins disable image_gen/mflux && hermes plugins enable image_gen/mflux` (or `hermes gateway restart`).

## Using it

- *"Draw a red fox on a wooden porch in a hanok courtyard at dusk, cinematic lighting."* → text-to-image.
- Attach a photo and write *"Put a small red scarf on the dog. Keep everything else the same."* → edit (uses `edit_model`).

## Settings (`image_gen.mflux.*` in `config.yaml`)

| Key | Default | Meaning |
|---|---|---|
| `model` | `z-image-turbo` | Text-to-image model: `z-image-turbo`, `qwen-image-2512`, `ming-0.2`. Falls back to `image_gen.model`, then the default. |
| `edit_model` | `qwen-image-edit-2511` | Edit model for attached images: `qwen-image-edit-2511`, `fibo2-edit-turbo`. |
| `bin_dir` | `~/.local/bin` | Where the `mflux-generate-*` commands are. |
| `ming_dir` / `ming_python` | empty | Ming model directory and the Python of its venv. Ming is unavailable until both are set. |
| `timeout_s` | `400` | Kill a run after this many seconds (Hermes cuts a tool call at about 420 s). |
| `max_edit_pixels` | `1048576` | Edits are scaled down to at most this many pixels. |

## Switching models

```bash
hermes config set image_gen.mflux.model qwen-image-2512        # text-to-image
hermes config set image_gen.mflux.edit_model fibo2-edit-turbo  # editing
```

Changes to `config.yaml` apply to the next request without a restart (verified with `model`). A model is chosen by configuration, not per request: Hermes' `image_generate` tool does not expose a model argument.

## Limits

- Only three aspect ratios (landscape, square, portrait). Ming is always square.
- **Ming cannot use an attached image.** Its MLX port is text-to-image only, and attached images always go to `edit_model`.
- **Qwen-Image-2512 cannot edit through this plugin.** Its `mflux-generate-qwen --image-path` (image-to-image, strength 0.4 by default) is not wired in; it was tested only from the command line.
- One source image per edit. Sources must be local files; `http(s)` URLs are rejected.
- Runs one process per request and does not queue. Two requests at once load two models, so peak memory adds up.

## Troubleshooting

- **`image_generate` is missing in chat:** `image_gen.provider` is not `mflux`, the plugin is not enabled, or Hermes was not restarted.
- **`ImportError: cannot import name '_imaging'`:** a Python environment leaked into mflux. The plugin removes `PYTHONPATH`, `PYTHONHOME` and `VIRTUAL_ENV` for the child process; do not re-add them in a wrapper.
- **Edit looks like the older model:** `mflux-generate-qwen-edit` defaults to the 2509 weights. The plugin always passes `--model qwen-image-edit-2511`.
- **Phone photo comes out stretched:** update to v0.1.1 or later, which applies the EXIF rotation.
- **`... is not set up`:** the command is not in `bin_dir`, or Ming's `ming_dir` / `ming_python` is empty.

## Tests

```bash
~/.hermes/tools/python-3.*/bin/python3 -m unittest discover -s source/mflux/tests -v
```

The 19 tests use fake `mflux` and Ming commands (shell scripts), so no model is loaded. They cover command arguments, aspect ratios,
EXIF rotation, timeouts, missing commands, and the environment handed to mflux. Find Hermes' interpreter with
`hermes --print-runtime-command python`.

## Verification log (2026-12-10)

- Unit tests: 19 passed.
- Hermes Desktop, text-to-image: Z-Image-Turbo (8.8 s), Qwen-Image-2512 (65.4 s, via setting change, no restart), Ming 0.2 (9.6 s).
- Hermes Desktop, edit: Qwen-Image-Edit-2511 on a 4000×3000 phone photo with EXIF rotation (portrait output 880×1168, 156 s, checked by eye).
- Command line: Fibo 2.0 Edit Turbo edit (21 s, title changed to "MIND").

## License

MIT for this plugin. The models keep their own licences; Fibo 2.0 Edit Turbo is for non-commercial use only.
