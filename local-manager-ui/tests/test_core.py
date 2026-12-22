"""Unit tests for the local-manager-ui core helpers."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from llama_manager_ui import core  # noqa: E402


class BuildCommandTests(unittest.TestCase):
    def _opts(self, mode: str = "web", **kwargs):
        model = core.ModelRef(path=Path("model.gguf"))
        return core.LaunchOptions(mode=mode, model=model, bin_dir=Path("/bin"), **kwargs)

    def test_web_adds_ubatch_when_set(self) -> None:
        cmd = core.build_command(self._opts("web", ubatch=256))
        self.assertIn("-ub", cmd)
        self.assertEqual(cmd[cmd.index("-ub") + 1], "256")

    def test_cli_adds_ubatch_when_set(self) -> None:
        cmd = core.build_command(self._opts("cli", ubatch=128))
        self.assertIn("-ub", cmd)
        self.assertEqual(cmd[cmd.index("-ub") + 1], "128")

    def test_ubatch_omitted_when_zero(self) -> None:
        cmd = core.build_command(self._opts("web"))
        self.assertNotIn("-ub", cmd)


class PresetTests(unittest.TestCase):
    def _opts(self):
        return core.LaunchOptions(
            mode="web",
            model=core.ModelRef(path=Path("model.gguf")),
            bin_dir=Path("/bin"),
        )

    def test_preset_sets_ubatch(self) -> None:
        opts = core.apply_preset(self._opts(), {"ubatch": 128})
        self.assertEqual(opts.ubatch, 128)

    def test_reset_restores_default_ubatch(self) -> None:
        opts = self._opts()
        opts.ubatch = 256
        core.reset_preset_fields(opts, {"default_ubatch": 64})
        self.assertEqual(opts.ubatch, 64)

    def test_reset_clears_ubatch_when_default_missing(self) -> None:
        opts = self._opts()
        opts.ubatch = 256
        core.reset_preset_fields(opts, {})
        self.assertEqual(opts.ubatch, 0)

    def test_preset_switch_drops_old_preset_fields(self) -> None:
        opts = self._opts()
        core.apply_preset(opts, {
            "ncmoe": 26,
            "moe_cache_mib": 4200,
            "load_mode": "none",
            "ctx": 32768,
        })
        opts = core.apply_preset_reset(
            opts,
            {
                "ngl": 99,
                "ctx": 65000,
                "ubatch": 256,
                "flash_attn": "on",
                "ctk": "q8_0",
                "ctv": "q8_0",
                "mtp": True,
            },
            {"default_ctx": 32768},
        )
        self.assertEqual(opts.ncmoe, 0)
        self.assertEqual(opts.moe_cache_mib, 0)
        self.assertEqual(opts.load_mode, "")
        self.assertEqual(opts.ctx, 65000)
        self.assertEqual(opts.ubatch, 256)


class ExtraArgsTests(unittest.TestCase):
    def test_web_uses_server_extra_args(self) -> None:
        cfg = {"extra_server_args": ["-ub", "256"], "extra_cli_args": ["--jinja"]}
        self.assertEqual(core.extra_args_for_mode(cfg, "web"), ["-ub", "256"])

    def test_cli_uses_cli_extra_args(self) -> None:
        cfg = {"extra_server_args": ["-ub", "256"], "extra_cli_args": ["--jinja"]}
        self.assertEqual(core.extra_args_for_mode(cfg, "cli"), ["--jinja"])

    def test_missing_extra_args_is_empty(self) -> None:
        self.assertEqual(core.extra_args_for_mode({}, "web"), [])
        self.assertEqual(core.extra_args_for_mode({"extra_server_args": None}, "web"), [])


class ServerLogScanTests(unittest.TestCase):
    def scan(self, *lines: str) -> core.ServerLogFlags:
        flags = core.ServerLogFlags()
        for line in lines:
            core.scan_server_log_line(flags, line)
        return flags

    def test_mtp_startup_info_is_not_an_oom(self) -> None:
        flags = self.scan(
            "common_speculative_init_result: creating MTP draft context "
            "against the target model 'model.gguf'"
        )
        self.assertFalse(flags.oom)
        self.assertFalse(flags.mtp_oom)

    def test_mtp_draft_backtrace_marks_mtp_oom(self) -> None:
        flags = self.scan(
            "CUDA error: out of memory",
            "#14 0x00007dbe2c5caf4d in common_speculative_impl_draft_mtp::process"
            "(common_batch const&) from libllama-common.so.1",
        )
        self.assertTrue(flags.oom)
        self.assertTrue(flags.mtp_oom)

    def test_mtp_context_creation_failure_marks_mtp_oom(self) -> None:
        flags = self.scan(
            "llama_init_from_model: failed to initialize the context: "
            "failed to allocate buffer for kv cache",
            "common_speculative_init_result: failed to create MTP context",
        )
        self.assertTrue(flags.oom)
        self.assertTrue(flags.mtp_oom)

    def test_moe_cache_info_is_not_an_oom(self) -> None:
        flags = self.scan(
            "llama_context: MoE cache size = 4200.00 MiB for 12000.00 MiB of host experts"
        )
        self.assertFalse(flags.oom)
        self.assertFalse(flags.moe_cache_oom)

    def test_moe_cache_alloc_failure_marks_moe_cache_oom(self) -> None:
        flags = self.scan(
            "llama_init_from_model: failed to initialize the context: "
            "failed to allocate buffer for MoE cache"
        )
        self.assertTrue(flags.oom)
        self.assertTrue(flags.moe_cache_oom)

    def test_moe_cache_too_small_marks_moe_cache_oom(self) -> None:
        flags = self.scan(
            "llama_moe_cache: MoE cache is too small to hold the experts of one token"
        )
        self.assertTrue(flags.moe_cache_oom)

    def test_h_nextn_host_fallback_is_not_fatal_oom(self) -> None:
        flags = self.scan(
            "h_nextn_dev_alloc: failed to allocate the h_nextn device buffer, "
            "extracting the h_nextn rows to host memory"
        )
        self.assertFalse(flags.oom)
        self.assertFalse(flags.mtp_oom)

    def test_ngl_blocked_is_detected(self) -> None:
        flags = self.scan(
            "common_fit_params: failed to fit params to free device memory: "
            "n_gpu_layers already set by user to 99, abort"
        )
        self.assertTrue(flags.ngl_blocked)

    def test_kv_cache_oom_is_detected(self) -> None:
        flags = self.scan(
            "ggml_backend_cuda_buffer_type_alloc_buffer: allocating 4064.00 MiB "
            "on device 0: cudaMalloc failed: out of memory",
            "llama_init_from_model: failed to initialize the context: "
            "failed to allocate buffer for kv cache",
        )
        self.assertTrue(flags.oom)
        self.assertFalse(flags.mtp_oom)
        self.assertFalse(flags.moe_cache_oom)


if __name__ == "__main__":
    unittest.main()
