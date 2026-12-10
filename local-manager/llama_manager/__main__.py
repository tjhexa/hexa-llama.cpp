"""llama local-manager entrypoint.

Interactive launcher for llama.cpp web server or CLI inference.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .config import load_config, load_history, model_preset, save_history
from .launcher import LaunchOptions, build_command, command_to_shell, record_launch, run_launch
from .models import discover_models, find_by_path
from .system_info import collect_system_info, suggest_ncmoe
from .ui import (
    print_header,
    print_model_details,
    print_model_list,
    print_system,
    prompt_choice,
    prompt_int,
    prompt_str,
    prompt_yn,
    select_model_index,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="llama-manager",
        description=(
            "Scan local GGUF models, show RAM/VRAM + metadata, "
            "then launch llama-server (web) or llama-completion (cli)."
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"llama-manager {__version__}",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Path to config.json (default: local-manager/config.json)",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="List models with details and exit",
    )
    parser.add_argument(
        "--model",
        type=str,
        default="",
        help="Model path or filename (skip interactive select)",
    )
    parser.add_argument(
        "--mode",
        choices=("web", "cli"),
        default="",
        help="Launch mode: web=llama-server, cli=llama-completion",
    )
    parser.add_argument("--host", default="", help="Server bind host")
    parser.add_argument("--port", type=int, default=-1, help="Server port")
    parser.add_argument(
        "--ngl",
        type=int,
        default=-1,
        help="GPU layers (-ngl). 0=CPU",
    )
    parser.add_argument(
        "--ctx",
        type=int,
        default=-1,
        help="Context size (-c). 0=model/default",
    )
    parser.add_argument(
        "--ncmoe",
        type=int,
        default=-1,
        help="Keep MoE expert weights of the first N layers in RAM (-ncmoe)",
    )
    parser.add_argument(
        "--cpu-moe",
        action="store_true",
        help="Keep all MoE expert weights in RAM (--cpu-moe)",
    )
    parser.add_argument(
        "--fa",
        choices=("auto", "on", "off"),
        default="",
        help="Flash attention (-fa). Empty keeps config/default",
    )
    parser.add_argument(
        "--ctk",
        default=None,
        help="KV cache type for K (-ctk), e.g. f16, q8_0, q4_0",
    )
    parser.add_argument(
        "--ctv",
        default=None,
        help="KV cache type for V (-ctv), e.g. f16, q8_0, q4_0",
    )
    parser.add_argument(
        "--mtp",
        action="store_true",
        help="Use the model's built-in MTP head as draft (--spec-type draft-mtp)",
    )
    parser.add_argument(
        "--mtp-n-max",
        type=int,
        default=-1,
        help="Draft tokens per step for MTP (--spec-draft-n-max, default 2)",
    )
    parser.add_argument(
        "--moe-cache-mib",
        type=int,
        default=-1,
        help="GPU cache in MiB for MoE experts kept in the CPU (--moe-cache-mib)",
    )
    parser.add_argument(
        "--moe-cache-cpu-share",
        type=float,
        default=-1.0,
        help="Share of cache misses computed on the CPU (--moe-cache-cpu-share)",
    )
    parser.add_argument(
        "--load-mode",
        default=None,
        choices=("auto", "none", "mmap", "mlock", "dio"),
        help="Model loading mode (--load-mode)",
    )
    parser.add_argument(
        "--no-preset",
        action="store_true",
        help="Ignore the model_presets entry for this model",
    )
    parser.add_argument("--alias", default="", help="API model alias (-a)")
    parser.add_argument("--api-key", default="", help="Optional API key")
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Do not open browser for web mode",
    )
    parser.add_argument(
        "--no-mmproj",
        action="store_true",
        help="Do not attach sibling mmproj",
    )
    parser.add_argument(
        "--prompt",
        default="",
        help="CLI one-shot prompt (implies non-conversation if set)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print command only",
    )
    parser.add_argument(
        "--yes",
        "-y",
        action="store_true",
        help="Skip final confirmation",
    )

    args = parser.parse_args(argv)
    cfg = load_config(args.config)
    hist = load_history(cfg)
    sysinfo = collect_system_info()

    models_dir = Path(cfg["models_dir"]).expanduser()
    bin_dir = Path(cfg["bin_dir"]).expanduser()

    print_header(f"llama-manager {__version__}")
    print(f"models_dir : {models_dir}")
    print(f"bin_dir    : {bin_dir}")
    print_system(sysinfo)

    print("\nScanning models...")
    entries = discover_models(models_dir)
    print(f"Found {len(entries)} model(s)\n")
    print_model_list(entries, last_model=hist.get("last_model", ""))

    if args.list:
        if entries:
            print()
            for e in entries:
                print_model_details(
                    e,
                    sysinfo,
                    ctx_for_hint=cfg.get("default_ctx") or None,
                )
        return 0

    # Resolve model
    if args.model:
        entry = find_by_path(entries, args.model)
        if entry is None:
            # Allow absolute path not under models_dir
            p = Path(args.model).expanduser()
            if p.is_file():
                from .gguf_meta import read_gguf_info
                from .models import ModelEntry

                entry = ModelEntry(info=read_gguf_info(p))
            else:
                print(f"ERROR: model not found: {args.model}")
                return 1
        model_idx = None
    else:
        model_idx = select_model_index(
            entries, last_model=hist.get("last_model", "")
        )
        entry = entries[model_idx - 1]

    print_model_details(
        entry,
        sysinfo,
        ctx_for_hint=cfg.get("default_ctx") or entry.info.context_length,
    )

    preset = {} if args.no_preset else model_preset(cfg, entry.path)
    if preset:
        print(f"\nPreset: {preset.pop('_name', '') or 'model_presets entry'}"
              f" ({', '.join(sorted(k for k in preset))})")

    # Mode
    mode = args.mode
    if not mode:
        default_mode = hist.get("last_mode") or "web"
        print()
        print("Launch mode:")
        print("  [1] web  - llama-server (browser UI + OpenAI /v1 API)")
        print("  [2] cli  - llama-completion (terminal chat / prompt)")
        choice = prompt_choice(
            "Choose 1 or 2",
            {"1", "2", "web", "cli"},
            "1" if default_mode == "web" else "2",
        )
        mode = "web" if choice in ("1", "web") else "cli"

    def pick(cli_value, preset_key, cfg_key, fallback, cast):
        """CLI beats preset beats config default."""
        if cli_value is not None:
            return cast(cli_value)
        if preset_key in preset:
            return cast(preset[preset_key])
        value = cfg.get(cfg_key)
        return cast(value) if value not in (None, "") else fallback

    host = args.host or str(cfg.get("default_host") or "127.0.0.1")
    port = args.port if args.port >= 0 else int(cfg.get("default_port") or 9898)
    ngl = pick(args.ngl if args.ngl >= 0 else None, "ngl", "default_ngl", 99, int)
    ncmoe = pick(args.ncmoe if args.ncmoe >= 0 else None, "ncmoe", "default_ncmoe", 0, int)
    cpu_moe = bool(args.cpu_moe or preset.get("cpu_moe", cfg.get("default_cpu_moe", False)))
    flash_attn = pick(args.fa or None, "flash_attn", "default_flash_attn", "auto", str)
    ctk = pick(args.ctk, "ctk", "default_ctk", "", str)
    ctx = pick(args.ctx if args.ctx >= 0 else None, "ctx", "default_ctx", 0, int)
    ctv = pick(args.ctv, "ctv", "default_ctv", "", str)
    mtp = bool(args.mtp or preset.get("mtp", cfg.get("default_mtp", False)))
    mtp_n_max = pick(
        args.mtp_n_max if args.mtp_n_max > 0 else None,
        "mtp_n_max", "default_mtp_n_max", 2, int,
    )
    moe_cache_mib = pick(
        args.moe_cache_mib if args.moe_cache_mib >= 0 else None,
        "moe_cache_mib", "default_moe_cache_mib", 0, int,
    )
    moe_cache_cpu_share = pick(
        args.moe_cache_cpu_share if args.moe_cache_cpu_share >= 0 else None,
        "moe_cache_cpu_share", "default_moe_cache_cpu_share", 0.0, float,
    )
    load_mode = pick(
        None if args.load_mode in (None, "auto") else args.load_mode,
        "load_mode", "default_load_mode", "", str,
    )
    alias = args.alias or str(cfg.get("alias") or "")
    api_key = args.api_key or str(cfg.get("api_key") or "")
    open_browser = bool(cfg.get("open_browser", True)) and not args.no_browser
    use_mmproj = not args.no_mmproj and not bool(cfg.get("skip_mmproj", False))

    # Interactive tuning unless fully specified non-interactively with -y
    interactive = not args.yes or not args.mode or not args.model
    if interactive and sys.stdin.isatty():
        print()
        print("Runtime options (press Enter to keep defaults):")
        ngl = prompt_int("GPU layers -ngl (0=CPU)", ngl, minimum=0)
        if entry.info.expert_count:
            mmproj_mib = 0.0
            if entry.mmproj and use_mmproj:
                try:
                    mmproj_mib = entry.mmproj.stat().st_size / (1024.0 * 1024.0)
                except OSError:
                    mmproj_mib = 0.0
            suggested = suggest_ncmoe(
                entry.total_size_bytes or entry.info.size_bytes,
                entry.info.block_count,
                sysinfo.vram_free_mib,
                extra_mib=mmproj_mib,
            )
            ncmoe = prompt_int(
                "MoE layers on CPU -ncmoe (0=experts on GPU)",
                ncmoe or suggested,
                minimum=0,
                maximum=entry.info.block_count,
            )
            if ncmoe > 0 or cpu_moe:
                moe_cache_mib = prompt_int(
                    "MoE expert cache in VRAM MiB -moe-cache-mib (0=off)",
                    moe_cache_mib,
                    minimum=0,
                )
        max_ctx = entry.info.context_length
        ctx = prompt_int(
            "Context -c (0=auto/model default"
            + (f", model max={max_ctx}" if max_ctx else "")
            + ")",
            ctx,
            minimum=0,
        )
        flash_attn = prompt_choice(
            "Flash attention -fa",
            {"auto", "on", "off"},
            flash_attn,
        )
        ctk = prompt_str(
            "KV cache type K -ctk (empty=default, e.g. q8_0)", ctk
        )
        ctv = prompt_str(
            "KV cache type V -ctv (empty=default, e.g. q8_0)", ctv
        )
        if ctk or ctv:
            # Flash attention is required by most non-f16 KV cache types
            if flash_attn == "off":
                print("  NOTE: most quantized KV cache types need -fa on")
            elif flash_attn == "auto":
                flash_attn = "on"
        if entry.info.nextn_layers:
            mtp = prompt_yn(
                "MTP draft - draft-mtp (faster, same output, needs ~0.3 GiB VRAM)",
                mtp,
            )
            if mtp:
                mtp_n_max = prompt_int(
                    "MTP draft tokens -spec-draft-n-max",
                    mtp_n_max,
                    minimum=1,
                    maximum=8,
                )
        if mode == "web":
            host = prompt_str("Host", host)
            port = prompt_int("Port", port, minimum=1, maximum=65535)
            alias = prompt_str(
                "API alias (-a)",
                alias or entry.path.stem,
            )
            if not api_key:
                api_key = prompt_str("API key (empty=disabled)", "")
            open_browser = prompt_yn("Open browser when ready", open_browser)
        else:
            if not args.prompt:
                if prompt_yn("One-shot prompt instead of interactive chat", False):
                    args.prompt = prompt_str("Prompt text", "Hello")
        if entry.mmproj and use_mmproj:
            use_mmproj = prompt_yn(
                f"Attach mmproj ({entry.mmproj.name})", True
            )

    extra = list(
        cfg.get("extra_server_args")
        if mode == "web"
        else cfg.get("extra_cli_args")
        or []
    )

    opts = LaunchOptions(
        mode=mode,
        model=entry,
        bin_dir=bin_dir,
        server_bin=str(cfg.get("server_bin") or "llama-server"),
        cli_bin=str(cfg.get("cli_bin") or "llama-completion"),
        host=host,
        port=port,
        ngl=ngl,
        ncmoe=ncmoe,
        cpu_moe=cpu_moe,
        ctx=ctx,
        flash_attn=flash_attn,
        ctk=ctk,
        ctv=ctv,
        mtp=mtp,
        mtp_n_max=mtp_n_max,
        moe_cache_mib=moe_cache_mib,
        moe_cache_cpu_share=moe_cache_cpu_share,
        load_mode=load_mode,
        alias=alias,
        api_key=api_key,
        open_browser=open_browser,
        use_mmproj=use_mmproj,
        extra_args=[str(x) for x in extra],
        cli_prompt=args.prompt,
        dry_run=args.dry_run,
    )

    print_header("Ready to launch")
    print(f"  mode   : {opts.mode}")
    print(f"  model  : {opts.model.path}")
    print(f"  ngl    : {opts.ngl}")
    if opts.cpu_moe:
        print("  moe    : all experts on CPU (--cpu-moe)")
    elif opts.ncmoe > 0:
        print(f"  moe    : first {opts.ncmoe} layers on CPU (-ncmoe)")
    print(f"  ctx    : {opts.ctx if opts.ctx else 'auto'}")
    attn = f"  attn   : -fa {opts.flash_attn}"
    if opts.ctk or opts.ctv:
        attn += f"  -ctk {opts.ctk or 'default'}  -ctv {opts.ctv or 'default'}"
    print(attn)
    if opts.mtp:
        print(f"  draft  : draft-mtp (n_max={opts.mtp_n_max})")
    if opts.moe_cache_mib > 0:
        share = opts.moe_cache_cpu_share
        print(f"  cache  : {opts.moe_cache_mib} MiB MoE expert cache (cpu share {share:.2f})")
    if opts.load_mode:
        print(f"  load   : --load-mode {opts.load_mode}")
    if opts.mode == "web":
        print(f"  listen : {opts.host}:{opts.port}")
        print(f"  alias  : {opts.alias or opts.model.path.stem}")
        print(f"  openai : http://127.0.0.1:{opts.port}/v1")
    print(f"  cmd    : {command_to_shell(build_command(opts))}")

    if not args.yes and sys.stdin.isatty():
        if not prompt_yn("Start now", True):
            print("Aborted.")
            return 0

    hist = record_launch(hist, opts)
    save_history(cfg, hist)
    return run_launch(opts)


if __name__ == "__main__":
    raise SystemExit(main())
