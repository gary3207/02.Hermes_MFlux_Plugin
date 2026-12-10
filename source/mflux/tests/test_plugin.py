"""Unit tests with fake mflux/Ming commands (shell scripts); no model is loaded.

Needs Hermes' own Python (the plugin imports agent.image_gen_provider):
  ~/.hermes/tools/python-3.*/bin/python3 -m unittest discover -s source/mflux/tests
(find the interpreter with: hermes --print-runtime-command python)
"""
import importlib.util
import os
import stat
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

# Hermes' bootstrap puts its site-packages (agent.*, PIL) on sys.path; harmless when already running inside Hermes.
sys.path.insert(0, os.path.expanduser(os.environ.get("HERMES_AGENT_DIR", "~/.hermes/hermes-agent")))
import hermes_bootstrap  # noqa: E402,F401

from PIL import Image  # noqa: E402

spec = importlib.util.spec_from_file_location("mflux_plugin", Path(__file__).parents[1] / "__init__.py")
plugin = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plugin)

# Fake mflux command: records argv, then writes a PNG to the value after --output (exit code from $FAKE_EXIT, sleep from $FAKE_SLEEP).
MFLUX = """#!/bin/bash
echo "$@" > "$(dirname "$0")/argv.txt"
echo "[$PYTHONPATH][$VIRTUAL_ENV][$PYTHONHOME]" > "$(dirname "$0")/env.txt"
[ -n "$FAKE_SLEEP" ] && sleep "$FAKE_SLEEP"
[ -n "$FAKE_EXIT" ] && { echo "boom: out of memory" >&2; exit "$FAKE_EXIT"; }
while [ $# -gt 0 ]; do [ "$1" = "--output" ] && out="$2"; shift; done
printf '\\x89PNG fake' > "$out"
"""
# Fake Ming python: records cwd + argv, writes image_00.png into the value after --output-dir.
MING = """#!/bin/bash
echo "$PWD $@" > "$(dirname "$0")/argv.txt"
while [ $# -gt 0 ]; do [ "$1" = "--output-dir" ] && d="$2"; shift; done
printf '\\x89PNG ming' > "$d/image_00.png"
"""


def script(path: Path, body: str):
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        for cmd in ("mflux-generate-z-image", "mflux-generate-qwen", "mflux-generate-qwen-edit", "mflux-generate-fibo2-edit"):
            script(self.bin / cmd, MFLUX)
        self.ming = self.tmp / "ming"
        self.ming.mkdir()
        script(self.ming / "python", MING)
        self.cfg = {**plugin.DEFAULTS, "bin_dir": str(self.bin), "ming_dir": str(self.ming), "ming_python": str(self.ming / "python")}
        patches = [unittest.mock.patch.object(plugin, "_load", lambda: self.cfg),
                   unittest.mock.patch.dict(os.environ, {"HERMES_HOME": str(self.tmp / "home")})]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.p = plugin.MFluxProvider()

    def argv(self, where=None):
        return ((where or self.bin) / "argv.txt").read_text()

    def photo(self, size=(3000, 2000)):
        path = self.tmp / "photo.png"
        Image.new("RGB", size).save(path)
        return str(path)


class TextToImage(Base):
    def test_default_model_landscape(self):
        r = self.p.generate("a red fox", "landscape")
        self.assertTrue(r["success"], r)
        self.assertEqual((r["model"], r["modality"], r["aspect_ratio"]), ("z-image-turbo", "text", "landscape"))
        self.assertTrue(Path(r["image"]).is_file())
        self.assertIn("home/cache/generated/images/mflux_z-image-turbo_", r["image"])
        a = self.argv()
        for part in ("--model z-image-turbo", "--width 1344", "--height 768", "--steps 9", "--prompt=a red fox"):
            self.assertIn(part, a)

    def test_python_env_of_hermes_is_not_leaked_to_mflux(self):
        leak = {"PYTHONPATH": "/hermes/py314", "VIRTUAL_ENV": "/hermes/venv", "PYTHONHOME": "/hermes/home"}
        with unittest.mock.patch.dict(os.environ, leak):
            self.assertTrue(self.p.generate("x")["success"])
        self.assertEqual((self.bin / "env.txt").read_text().strip(), "[][][]")

    def test_prompt_starting_with_dash_stays_a_value(self):
        self.p.generate("--weird prompt", "square")
        self.assertIn("--prompt=--weird prompt", self.argv())

    def test_configured_model_switch(self):
        self.cfg["model"] = "qwen-image-2512"
        r = self.p.generate("a fox", "portrait")
        self.assertEqual(r["model"], "qwen-image-2512")
        a = self.argv()
        self.assertIn("--model qwen-image ", a + " ")
        self.assertIn("--width 768 --height 1344", a)

    def test_unknown_or_edit_model_falls_back_to_default(self):
        for bad in ("gpt-image-2-medium", "qwen-image-edit-2511"):
            self.cfg["model"] = bad
            self.assertEqual(self.p.generate("x")["model"], "z-image-turbo")

    def test_empty_prompt(self):
        self.assertEqual(self.p.generate("  ")["error_type"], "invalid_argument")

    def test_ming_square_only_runs_in_ming_dir(self):
        self.cfg["model"] = "ming-0.2"
        r = self.p.generate("poster", "landscape")
        self.assertTrue(r["success"], r)
        self.assertEqual(r["aspect_ratio"], "square")
        self.assertTrue(Path(r["image"]).read_bytes().endswith(b"ming"))
        a = self.argv(self.ming)
        self.assertTrue(a.startswith(str(self.ming.resolve())) or a.startswith(str(self.ming)), a)
        self.assertIn("-m ming_mlx.generate", a)
        self.assertIn("--resolution 1024", a)

    def test_ming_not_configured(self):
        self.cfg.update(model="ming-0.2", ming_dir="", ming_python="")
        self.assertEqual(self.p.generate("poster")["error_type"], "missing_dependency")


class Edit(Base):
    def test_attached_image_routes_to_edit_with_capped_size(self):
        r = self.p.generate("make it night", image_url=self.photo())
        self.assertTrue(r["success"], r)
        self.assertEqual((r["model"], r["modality"], r["size"]), ("qwen-image-edit-2511", "image", "1248x832"))
        a = self.argv()
        self.assertIn("--model qwen-image-edit-2511", a)
        self.assertIn("--image-paths " + str(self.tmp / "photo.png"), a)

    def test_small_image_keeps_size_rounded_to_16(self):
        r = self.p.generate("x", image_url=self.photo((517, 301)))
        self.assertEqual(r["size"], "512x288")

    def test_phone_photo_with_exif_rotation_keeps_portrait_shape(self):
        path = self.tmp / "phone.jpg"
        exif = Image.Exif()
        exif[274] = 6  # stored 4000x3000, displayed rotated to portrait
        Image.new("RGB", (4000, 3000)).save(path, exif=exif)
        r = self.p.generate("x", image_url=str(path))
        self.assertEqual((r["size"], r["aspect_ratio"]), ("880x1168", "portrait"))

    def test_edit_model_switch_and_file_url_and_reference(self):
        self.cfg["edit_model"] = "fibo2-edit-turbo"
        r = self.p.generate("x", reference_image_urls=["file://" + self.photo((640, 480))])
        self.assertEqual((r["model"], r["size"]), ("fibo2-edit-turbo", "640x480"))
        self.assertIn("--steps 8", self.argv())

    def test_missing_or_remote_source_is_rejected(self):
        for src in (str(self.tmp / "nope.png"), "https://example.com/a.png"):
            r = self.p.generate("x", image_url=src)
            self.assertEqual((r["success"], r["error_type"]), (False, "invalid_argument"))


class Failures(Base):
    def test_nonzero_exit_reports_stderr(self):
        with unittest.mock.patch.dict(os.environ, {"FAKE_EXIT": "3"}):
            r = self.p.generate("x")
        self.assertFalse(r["success"])
        self.assertIn("exit 3", r["error"])
        self.assertIn("out of memory", r["error"])

    def test_timeout(self):
        self.cfg["timeout_s"] = 1
        with unittest.mock.patch.dict(os.environ, {"FAKE_SLEEP": "5"}):
            r = self.p.generate("x")
        self.assertEqual(r["error_type"], "timeout")

    def test_missing_command(self):
        (self.bin / "mflux-generate-z-image").unlink()
        self.assertEqual(self.p.generate("x")["error_type"], "missing_dependency")


class Surface(Base):
    def test_available_and_models(self):
        self.assertTrue(self.p.is_available())
        self.assertEqual([m["id"] for m in self.p.list_models()], ["z-image-turbo", "qwen-image-2512", "ming-0.2"])
        self.assertEqual(self.p.capabilities(), {"modalities": ["text", "image"], "max_reference_images": 1})

    def test_unavailable_when_nothing_installed(self):
        self.cfg.update(bin_dir=str(self.tmp / "empty"), ming_dir="")
        self.assertFalse(self.p.is_available())

    def test_register(self):
        ctx = unittest.mock.Mock()
        plugin.register(ctx)
        self.assertIsInstance(ctx.register_image_gen_provider.call_args[0][0], plugin.MFluxProvider)


if __name__ == "__main__":
    unittest.main()
