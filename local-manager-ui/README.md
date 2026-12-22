# local-manager-ui

GTK4 + libadwaita desktop front-end for [`local-manager`](../local-manager). It wraps the two
things the CLI does by hand:

- **`local-manager/run`** - pick a local GGUF, launch `llama-server` (web) or
  `llama-completion` (cli), with live logs and server status.
- **`local-manager/pull-merge-build.sh`** - pull upstream, merge, CUDA build,
  with streamed output and a Stop button.

Everything runs asynchronously: subprocess output is streamed from a worker
thread and dispatched to the UI through `GLib.idle_add`, so the window never
blocks. No pip dependencies - only PyGObject, GTK4 and libadwaita from the
distro.

## Requirements

```bash
sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1
```

## Quick start

```bash
cd /home/tjhexa/development/llama.cpp/llama.cpp/local-manager-ui
./run
```

or:

```bash
PYTHONPATH=local-manager-ui python3 -m llama_manager_ui
```

## Tabs

| Tab | What it does |
| --- | ----------- |
| **Models** | Filterable list of `.gguf` files with quant/size/context/est. VRAM. Split models (`-00001-of-00002`) are listed once and sized by their total. Details pane shows arch, RoPE, MoE, shard count, mmproj. Buttons: load into Server tab, launch web, launch CLI, copy path. The launch buttons use the current Server tab options (`-ngl`, `-ncmoe`, `-c`, `-fa`, KV types), so tune once there. |
| **Server** | Launch options (model, mode, `-ngl`, `-ncmoe`, `--cpu-moe`, `--moe-cache-mib`, `--moe-cache-cpu-share`, `--load-mode`, `-c`, `-ub`, `-fa`, `-ctk`/`-ctv`, mmproj, MTP draft, host, port, alias, API key, extra args) with a live command preview. `-ncmoe` is prefilled from free VRAM when a MoE model does not fit, the MTP checkbox is enabled only for models that carry a nextn head, and a `model_presets` entry is applied when its model is selected. Start streams logs; health probe flips to **Ready** and enables **Open web UI**. Recent launches are one click away. |
| **Build** | Controls for `pull-merge-build.sh` (upstream/target branch, CUDA arch, jobs, build dir, `--clean`). Streamed build log, Stop button, or **Open in terminal**. |
| **Settings** | Edits `config.json`: `models_dir`, `bin_dir`, launch defaults (`default_ngl`, `default_ncmoe`, `default_cpu_moe`, `default_flash_attn`, `default_ctk`, `default_ctv`, `default_mtp`, `default_mtp_n_max`, `default_moe_cache_mib`, `default_moe_cache_cpu_share`, `default_load_mode`, `default_ctx`, `default_ubatch`), the configured `model_presets`, browser, extra args. Saved to the active config file (`local-manager-ui/config.json` unless `--config` was given). |

The header shows the page switcher, the current git branch/status, the active
job with a **Stop** button (sends `SIGTERM` to the whole process group), and a
sun/moon button that toggles the dark theme.

At narrow window sizes the page switcher becomes a dropdown, the Models details
pane and the Server/Build option panes collapse into an overlay, and the
**Details** / **Options** button opens them. Every page scrolls, so the window
can be resized down to 420x300 or maximized without clipping controls.

## Model presets and the MoE cache

`model_presets` maps a GGUF file name (or a case-insensitive substring) to
launch options applied when that model is selected in the Server tab or
launched from the Models tab. Keys: `ngl`, `ncmoe`, `cpu_moe`, `ctx`, `ubatch`,
`flash_attn`, `ctk`, `ctv`, `mtp`, `mtp_n_max`, `moe_cache_mib`,
`moe_cache_cpu_share`, `load_mode`. Switching to a model without a preset
resets those fields to the configured defaults.

`--moe-cache-mib` keeps a VRAM cache of the experts that live in RAM. It needs
pinned host experts (`--load-mode none` or `mlock`): with mmap the same
settings measured 78.5 t/s instead of 97.5 t/s on a Qwen4-35B-A3B IQ4_XS.
Leave `--moe-cache-cpu-share` at 0.

When a launch barely fits, `-ub` lowers the compute buffer size. Set it to 256
(or 128) if the model loads but the first request runs out of VRAM.

`extra_server_args` / `extra_cli_args` from Settings are applied before the
Server tab Extra args field on every launch from either the Server or Models
tab.

## Config and history

`config.json` and `history.json` are machine-local and git-ignored.

- On first run, config is loaded from `local-manager/config.json` if present, so
  the UI starts with the same paths as the CLI. Saving writes to the active
  config file, `local-manager-ui/config.json` by default or the path passed with
  `--config` (the CLI config is left untouched).
- History is read from `local-manager/history.json` and written to
  `local-manager-ui/history.json`.
- Copy `config.example.json` to `config.json` to start from a template.

## Layout

```
local-manager-ui/
  run                      launcher (no install)
  config.example.json      template config
  llama_manager_ui/
    __main__.py            argparse entry point
    core.py                config, GGUF reader, command build, async process control
    gtk_ui.py              GTK4/libadwaita window, adaptive pages, live log view
```

## Notes

- **Web mode** streams `llama-server` logs, polls `/health`, then opens the
  browser when ready. Stopping kills the server process group.
- **CLI mode** launches an interactive session in a terminal emulator
  (`gnome-terminal`, `konsole`, ...), since GTK cannot host an interactive TTY.
  If no terminal is found you get a warning.
- **Build Stop** sends `SIGTERM` and escalates to `SIGKILL` after 5s. The build
  script uses `set -euo pipefail`, so a cancelled build can leave a partially
  built tree; re-run or use `--clean`.
- GGUF headers are read lazily a few files at a time so the window appears
  instantly even with many large models.
