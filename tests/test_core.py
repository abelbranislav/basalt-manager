"""Core unit tests for Basalt Manager (pure stdlib unittest, pytest-compatible)."""
from __future__ import annotations

import copy
import ctypes
import importlib.machinery
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import basalt_manager
from basalt_manager.core import calibration, catalog, hardware, state, updater


def _load_shim():
    src = ROOT / "basalt_manager.pyw"
    loader = importlib.machinery.SourceFileLoader("bm_shim_test", str(src))
    spec = importlib.util.spec_from_loader("bm_shim_test", loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestVersionAndState(unittest.TestCase):
    def test_version_sync(self) -> None:
        version_file = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
        self.assertEqual(version_file, "1.3.0")
        self.assertEqual(state.APP_VERSION, version_file)
        self.assertEqual(basalt_manager.APP_VERSION, version_file)
        shim = _load_shim()
        self.assertEqual(shim.APP_VERSION, version_file)

    def test_parse_semver(self) -> None:
        self.assertEqual(state._parse_semver("v0.12.0"), (0, 12, 0))
        self.assertEqual(state._parse_semver("v0.11.0 (14a54d7236)"), (0, 11, 0))
        self.assertEqual(state._parse_semver("1.3.0"), (1, 3, 0))
        self.assertIsNone(state._parse_semver("unknown"))
        self.assertIsNone(state._parse_semver(""))
        self.assertGreater(state._parse_semver("v0.12.0"), state._parse_semver("v0.11.0 (14a54d7236)"))

    def test_manager_settings_preserve_unknown_keys(self) -> None:
        orig_dir = state.APP_DIR
        try:
            with tempfile.TemporaryDirectory() as td:
                tp = Path(td)
                state.set_app_dir(tp, persist=False)
                (tp / "manager_settings.json").write_text(
                    json.dumps({"basalt_dir": r"D:\ExampleBasalt", "weights_dir": r"D:\ExampleModels"}),
                    encoding="utf-8",
                )
                state.save_manager_settings({
                    "minimize_to_tray": True,
                    "auto_start_last_profile": False,
                    "last_profile": "basalt_config_demo.json",
                })
                raw = json.loads((tp / "manager_settings.json").read_text(encoding="utf-8"))
                self.assertEqual(raw["basalt_dir"], r"D:\ExampleBasalt")
                self.assertEqual(raw["weights_dir"], r"D:\ExampleModels")
                self.assertIs(raw["minimize_to_tray"], True)
                self.assertIs(raw["auto_start_last_profile"], False)
                self.assertEqual(raw["last_profile"], "basalt_config_demo.json")
                loaded = state.load_manager_settings()
                self.assertIs(loaded["minimize_to_tray"], True)
                self.assertIs(loaded["auto_start_last_profile"], False)
                self.assertEqual(loaded["last_profile"], "basalt_config_demo.json")
        finally:
            state.set_app_dir(orig_dir, persist=False)

    def test_set_app_dir_updates_all_modules(self) -> None:
        orig_dir = state.APP_DIR
        shim = _load_shim()
        try:
            with tempfile.TemporaryDirectory() as td:
                tp = Path(td).resolve()
                state.set_app_dir(tp, persist=False)
                self.assertEqual(state.APP_DIR, tp)
                self.assertEqual(state.MODELS_DIR, tp / "models")
                self.assertEqual(state.SPEED_CALIBRATION_FILE, tp / "speed_calibration.json")
                self.assertEqual(shim.APP_DIR, tp)
                self.assertEqual(shim.MODELS_DIR, tp / "models")
                self.assertEqual(shim.SPEED_CALIBRATION_FILE, tp / "speed_calibration.json")
        finally:
            state.set_app_dir(orig_dir, persist=False)


class TestCatalogAndModels(unittest.TestCase):
    def test_find_installed_model_path_single_and_split(self) -> None:
        orig_dir = state.APP_DIR
        try:
            with tempfile.TemporaryDirectory() as td:
                tp = Path(td).resolve()
                models_dir = tp / "models"
                models_dir.mkdir()
                state.set_app_dir(tp, persist=False)

                single = models_dir / "Demo-Model.basalt"
                single.write_bytes(b"demo")
                split_p1 = models_dir / "Big-Split-Pack-01.basalt"
                split_p1.write_bytes(b"part1")

                self.assertEqual(catalog.find_installed_model_path("Demo-Model.basalt"), single)
                self.assertEqual(catalog.find_installed_model_path("Big-Split-Pack.basalt"), split_p1)
                self.assertIsNone(catalog.find_installed_model_path("Missing-Model.basalt"))
        finally:
            state.set_app_dir(orig_dir, persist=False)


class TestMemoryAndCalibration(unittest.TestCase):
    def test_memory_and_speed_estimator_and_calibration(self) -> None:
        orig_dir = state.APP_DIR
        try:
            with tempfile.TemporaryDirectory() as td:
                tp = Path(td).resolve()
                state.set_app_dir(tp, persist=False)
                cfg = {
                    "version": 2,
                    "models": [{
                        "model": "models/test.basalt",
                        "gpu": "0,1",
                        "gpu-mode": "peer",
                        "max-context": 65536,
                        "kv": "int8",
                        "max-running": 1,
                    }],
                    "engine": {
                        "ram-reserve-mib": 2048,
                        "vram-reserve-mib": 900,
                        "peer-reserve-mib": 600,
                    },
                }
                fake_hw = {
                    "gpus": {
                        0: {"name": "Test GPU A", "total_gib": 16.0, "free_gib": 15.0},
                        1: {"name": "Test GPU B", "total_gib": 16.0, "free_gib": 15.0},
                    },
                    "ram_total_gib": 64.0,
                    "ram_avail_gib": 48.0,
                    "disk_free_gib": 200.0,
                }
                mem = hardware.estimate_profile_memory(cfg, fake_hw)
                self.assertIn(mem["status"], ("ok", "warn", "error"))

                mem_ok = {"status": "ok", "vram_expert_pct": 100.0}
                pre = calibration.estimate_profile_speed(cfg, fake_hw, mem_ok, cfg_name="basalt_config_test.json")
                self.assertFalse(pre["calibrated"])

                calibration.save_speed_calibration(
                    "basalt_config_test.json", cfg, tg_tps=123.4, pp_tps=1450.2, ttft_s=0.42, model_id="test"
                )
                post = calibration.estimate_profile_speed(cfg, fake_hw, mem_ok, cfg_name="basalt_config_test.json")
                self.assertTrue(post["calibrated"])
                self.assertIn("123.4", post["headline"])
                self.assertIn("1450", post["headline"])

                fp_base = calibration._profile_speed_fingerprint(cfg)
                for section, key, val in (
                    ("engine", "vram-reserve-mib", 4096),
                    ("engine", "peer-reserve-mib", 2048),
                    ("models", "max-context", 131072),
                    ("models", "kv-resident", 32768),
                    ("models", "ple-io", "ram"),
                    ("engine", "resident-experts", True),
                ):
                    mut = copy.deepcopy(cfg)
                    if section == "engine":
                        mut["engine"][key] = val
                    else:
                        mut["models"][0][key] = val
                    self.assertNotEqual(calibration._profile_speed_fingerprint(mut), fp_base)
                    res = calibration.estimate_profile_speed(mut, fake_hw, mem_ok, cfg_name="basalt_config_test.json")
                    self.assertFalse(res["calibrated"])
        finally:
            state.set_app_dir(orig_dir, persist=False)

    def test_quick_test_sse_and_metrics_matcher(self) -> None:
        bad_streams = [
            [b'data: {"error":{"message":"OOM"}}\n', b'data: [DONE]\n'],
            [b'event: error\n', b'data: {"message":"boom"}\n'],
            [b'data: [DONE]\n'],
            [b'data: {"choices":[{"delta":{"content":"hi"},"finish_reason":"error"}]}\n'],
            [b'data: {"choices":[{"delta":{"content":"1,2,3"}}]}\n'],
        ]
        for lines in bad_streams:
            with self.assertRaises(RuntimeError):
                calibration._parse_quick_test_sse(lines, 100.0, now_fn=lambda: 100.5)

        times = iter([100.1, 100.3, 100.6])
        ok = calibration._parse_quick_test_sse(
            [
                b'data: {"choices":[{"delta":{"content":"1, 2, 3, 4"}}]}\n',
                b'data: {"choices":[{"delta":{"content":", 5, 6, 7, 8"},"finish_reason":"stop"}]}\n',
                b'data: [DONE]\n',
            ],
            100.0,
            now_fn=lambda: next(times),
        )
        self.assertEqual(ok["out_chunks"], 2)
        self.assertAlmostEqual(ok["ttft_s"], 0.1, places=6)
        self.assertGreater(ok["tg_tps"], 0.0)

        stale = {"id": "r_0001", "time": 1000, "path": "/v1/chat/completions", "finish": "stop", "decode_tok_s": 7.0}
        before_keys = {calibration._metrics_req_key(stale)}
        self.assertIsNone(calibration._select_new_metrics_entry([stale], before_keys, before_ok=True))
        self.assertIsNone(calibration._select_new_metrics_entry([
            {"id": "r_0002", "time": 1005, "path": "/v1/chat/completions", "finish": "stop", "decode_tok_s": 50.0}
        ], before_keys, before_ok=False))
        self.assertIsNone(calibration._select_new_metrics_entry([
            {"id": "r_0002", "time": 1005, "path": "/v1/completions", "finish": "stop", "decode_tok_s": 50.0}
        ], before_keys, before_ok=True))
        self.assertIsNone(calibration._select_new_metrics_entry([
            {"id": "r_0002", "time": 1005, "path": "/v1/chat/completions", "finish": "error", "decode_tok_s": 50.0}
        ], before_keys, before_ok=True))

        fresh = {
            "id": "r_0002",
            "time": 1005,
            "path": "/v1/chat/completions",
            "finish": "stop",
            "decode_tok_s": 52.3,
            "prompt_tokens": 100,
            "prompt_ms": 50.0,
        }
        sel = calibration._select_new_metrics_entry([fresh, stale], before_keys, before_ok=True)
        self.assertIs(sel, fresh)
        tg, pp = calibration._extract_metrics_speeds(sel)
        self.assertEqual(tg, 52.3)
        self.assertAlmostEqual(pp, 2000.0, places=6)


class TestUpdaterAndAssets(unittest.TestCase):
    def test_parse_uv_lock_requirements(self) -> None:
        sample = '''
[[package]]
name = "pillow"
version = "13.0.0"

[[package]]
name = "huggingface-hub"
version = "1.2.3"

[[package]]
name = "basalt"
version = "0.12.0"

[package.metadata]
requires-dist = [
    { name = "pillow", specifier = ">=13.0.0" },
    { name = "huggingface-hub" },
]
'''
        reqs = updater.parse_uv_lock_requirements(sample)
        self.assertEqual(reqs, ["pillow>=13.0.0", "huggingface-hub==1.2.3"])
        self.assertEqual(updater.parse_uv_lock_requirements("not [valid toml"), [])
        self.assertEqual(updater.parse_uv_lock_requirements(""), [])

    def test_self_updater_helpers(self) -> None:
        h = "a" * 64
        sums = updater.parse_sha256sums(f"# comment\n{h}  BasaltManager-v1.3.1-win64-portable.exe\n")
        self.assertEqual(sums["BasaltManager-v1.3.1-win64-portable.exe"], h)

        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "demo.bin"
            f.write_bytes(b"basalt-manager")
            ok, actual = updater.verify_file_sha256(f, "0" * 64)
            self.assertFalse(ok)
            ok2, actual2 = updater.verify_file_sha256(f, actual.upper())
            self.assertTrue(ok2)
            self.assertEqual(actual, actual2)

        self.assertTrue(updater.is_trusted_release_url("https://github.com/abelbranislav/basalt-manager/releases/download/v1.3.1/a.exe"))
        self.assertTrue(updater.is_trusted_release_url("https://objects.githubusercontent.com/some/asset.exe"))
        self.assertFalse(updater.is_trusted_release_url("http://github.com/a/b.exe"))
        self.assertFalse(updater.is_trusted_release_url("https://example.com/evil.exe"))

        cmd = updater.build_self_update_cmd(
            current_pid=12345,
            downloaded_exe=Path(r"C:\tmp\new.exe.download"),
            target_exe=Path(r"C:\tmp\BasaltManager-v1.3.1-win64-portable.exe"),
            old_exe_to_remove=Path(r"C:\tmp\BasaltManager-v1.3.0-win64-portable.exe"),
            relaunch_args=["--dir", r"C:\Basalt"],
        )
        self.assertIn("set PID=12345", cmd)
        self.assertIn("move /Y", cmd)
        self.assertIn("del /F /Q", cmd)
        self.assertIn("--dir", cmd)

    def test_icon_asset_valid(self) -> None:
        ico = state.resolve_asset_path("basalt_manager.ico")
        self.assertIsNotNone(ico)
        data = ico.read_bytes()
        self.assertEqual(data[:6], bytes([0, 0, 1, 0, 7, 0]))
        self.assertGreater(len(data), 10000)

    @unittest.skipUnless(sys.platform == "win32", "Windows-only ctypes checks")
    def test_hardware_and_tray_win32(self) -> None:
        from basalt_manager.ui import tray

        used, total, avail = hardware.probe_system_ram_gib()
        self.assertGreater(total, 1.0)
        self.assertGreater(used, 0.0)
        self.assertGreater(avail, 0.0)

        live = hardware.probe_live_hardware_stats()
        self.assertIn("gpus", live)
        self.assertGreater(live["ram_total_gib"], 1.0)

        self.assertGreater(ctypes.sizeof(tray._NOTIFYICONDATAW), 900)
        icon = tray.Win32TrayIcon(
            tooltip="Basalt Manager Test",
            dispatch_cb=lambda fn: None,
            on_show=lambda: None,
            on_start=lambda: None,
            on_stop=lambda: None,
            on_restart=lambda: None,
            on_sleep_wake=lambda: None,
            on_webui=lambda: None,
            on_quit=lambda: None,
            is_asleep_cb=lambda: False,
        )
        self.assertIsNotNone(icon)

    def test_probe_hardware_no_fake_gpus(self) -> None:
        from unittest import mock

        with mock.patch("subprocess.check_output", side_effect=FileNotFoundError("nvidia-smi missing")):
            hw = hardware.probe_hardware_memory()
        self.assertEqual(hw["gpus"], {})
        self.assertEqual(hardware.format_gpu_banner(hw), "No NVIDIA GPU detected")

        cfg = {
            "version": 2,
            "models": [{"model": "models/test.basalt", "gpu": "0", "max-context": 32768, "kv": "int8", "max-running": 1}],
            "engine": {"vram-reserve-mib": 900, "ram-reserve-mib": 2048},
        }
        mem = hardware.estimate_profile_memory(cfg, hw)
        self.assertEqual(mem["status"], "warn")
        self.assertEqual(mem["vram_usable_gib"], 0.0)
        self.assertIn("NO NVIDIA GPU DETECTED", mem["headline"])

    def test_estimate_memory_missing_gpu_index(self) -> None:
        cfg = {
            "version": 2,
            "models": [{
                "model": "models/test.basalt",
                "gpu": "0,1",
                "gpu-mode": "peer",
                "max-context": 32768,
                "kv": "int8",
                "max-running": 1,
            }],
            "engine": {"vram-reserve-mib": 900, "peer-reserve-mib": 600, "ram-reserve-mib": 2048},
        }
        hw = {
            "gpus": {0: {"name": "Test GPU 0", "total_gib": 16.0, "free_gib": 15.0}},
            "ram_total_gib": 64.0,
            "ram_avail_gib": 48.0,
            "disk_free_gib": 200.0,
        }
        mem = hardware.estimate_profile_memory(cfg, hw)
        self.assertEqual(mem["status"], "error")
        self.assertTrue(any("Peer GPU 1 not detected" in e for e in mem["errors"]), mem["errors"])

    def test_force_quit_bypasses_prompts(self) -> None:
        from types import SimpleNamespace
        from unittest import mock

        from basalt_manager import app as app_mod

        events: list[str] = []
        dummy = SimpleNamespace(
            minimize_to_tray_var=SimpleNamespace(get=lambda: True),
            in_tray=True,
            proc=SimpleNamespace(poll=lambda: None),
            stopping=False,
            tray_icon=SimpleNamespace(stop=lambda: events.append("tray_stop")),
            root=SimpleNamespace(destroy=lambda: events.append("root_destroy")),
            _hide_to_tray=lambda: events.append("hide_to_tray"),
            _show_from_tray=lambda: events.append("show_from_tray"),
            _stop_server=lambda: events.append("stop_server"),
        )
        with mock.patch.object(app_mod.messagebox, "askyesnocancel", side_effect=AssertionError("prompt must not be shown")):
            app_mod.BasaltManagerApp._on_close(dummy, force_quit=True)

        self.assertTrue(dummy.stopping)
        self.assertIsNone(dummy.tray_icon)
        self.assertEqual(events, ["tray_stop", "root_destroy"])


if __name__ == "__main__":
    unittest.main()
