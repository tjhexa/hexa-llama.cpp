# local-manager

Interactive CLI to pick a local GGUF model, inspect metadata (context window, arch, size, quant), show RAM/VRAM, then launch:

- **web** - `llama-server` (browser UI + OpenAI-compatible `/v1` API)  
  This is what `run-gpt-oss-server.sh` does.
- **cli** - terminal chat via `llama-completion` (text) or `llama-cli` when an `mmproj` is attached  
  (`llama-completion` does not support `--mmproj`; newer `llama-cli` does not support `-cnv`)

Self-contained under `local-manager/` (stdlib Python only, no pip deps).

## Quick start

```bash
cd /home/tjhexa/development/llama.cpp/llama.cpp/local-manager
chmod +x run
./run
```

Or:

```bash
python3 -m llama_manager
```

(from inside `local-manager/`, or set `PYTHONPATH=local-manager`)

## What you get

1. System banner: total/used/available **RAM**, per-GPU **VRAM** (via `nvidia-smi`)
2. Recursive scan of `models_dir` for `*.gguf` (skips `mmproj-*` as primary models)
3. Per-model summary: path, name, arch, quant hint, file size, **max context**, optional mmproj
4. Details view (`d` / `d2`) with RoPE/YaRN, MoE, layers, rough VRAM fit hint
5. Split GGUF support: `model-00001-of-00002.gguf` groups are listed once, with the summed size used for the fit hint
6. Choose **web** or **cli**
7. Tune `-ngl`, `-ncmoe` / `--cpu-moe`, `--moe-cache-mib` / `--moe-cache-cpu-share`, `--load-mode`, `-c`, `-fa`, `-ctk` / `-ctv`, MTP draft, host/port, API alias, API key, mmproj attach
8. Remembers last model/mode in `history.json`

## Examples

```bash
# Interactive
./run

# List only
./run --list

# Non-interactive web launch
./run --model gpt-oss-20b-MXFP4.gguf --mode web -y

# CLI chat
./run --model LFM2.5-1.2B-Instruct-Q8_0.gguf --mode cli -y

# One-shot prompt
./run --model LFM2.5-1.2B-Instruct-Q8_0.gguf --mode cli \
  --prompt "Write a haiku about GPUs" -y

# Dry-run (print command)
./run --model gpt-oss-20b-MXFP4.gguf --mode web --dry-run -y

# Custom port / GPU layers / context
./run --model gpt-oss-20b-MXFP4.gguf --mode web \
  --port 9898 --ngl 99 --ctx 8192 --alias gpt-oss -y

# MoE model larger than VRAM: keep the first 22 layers of experts in RAM
./run --model Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf --mode web \
  --ngl 99 --ncmoe 22 --ctx 32768 -y

# Quantized KV cache (needs flash attention)
./run --model gpt-oss-20b-MXFP4.gguf --mode web \
  --fa on --ctk q8_0 --ctv q8_0 --ctx 32768 -y

# MTP speculative decoding (model with a built-in nextn head)
./run --model Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf --mode web \
  --ngl 99 --ncmoe 16 --ctx 32768 --mtp -y
```

## Speed tuning (MoE models on a small GPU)

`-ncmoe` is the main speed knob: every layer kept on the CPU costs generation
speed, so use the lowest value that still loads. Measured on RTX 5060 Ti 16 GB
with Qwen4-35B-A3B IQ4_XS, 128 tokens, 32k context:

| Flags | VRAM | t/s |
| --- | ---: | ---: |
| `-ncmoe 24` | 9.9 GiB | 49 |
| `-ncmoe 16` | 13.1 GiB | 57 |
| `-ncmoe 13` | 14.8 GiB | 60 |
| `-ncmoe 16 --spec-type draft-mtp --spec-draft-n-max 2` | 14.0 GiB | 70 |
| `-ncmoe 13 --spec-type draft-mtp --spec-draft-n-max 2` | 15.2 GiB | 75 |

`draft-mtp` uses the model's own MTP head as the draft model, so output is
unchanged (speculative decoding is verified) and no second file is needed.

### MoE expert cache (`--moe-cache-mib`)

With `-ncmoe`, keep a VRAM cache for the experts that live in RAM:

| Flags | prefill | decode |
| --- | ---: | ---: |
| `-ncmoe 13` | 715 t/s | 73.9 t/s |
| `-ncmoe 26 --moe-cache-mib 5000 --load-mode none` | 616 t/s | 97.5 t/s |

`--load-mode none` (or `mlock`) keeps the host experts pinned, which the
in-graph cache needs; with mmap the same command drops to 78.5 t/s. Keep
`--moe-cache-cpu-share` at 0 (0.5 measured 80.4 t/s). Size the cache from the
free VRAM after the static layers: ask `scripts/moe-cache-tune.py` or start
from the values above and lower it if the server runs out of VRAM.

### Model presets

`model_presets` in `config.json` maps a GGUF file name (or a case-insensitive
substring of it) to launch options that are applied when that model is
selected. CLI flags still win over the preset:

```json
"model_presets": {
  "Qwen4-35B-A3B": {
    "ncmoe": 26, "moe_cache_mib": 4200, "moe_cache_cpu_share": 0.0,
    "load_mode": "none", "ctx": 32768,
    "mtp": true, "mtp_n_max": 2, "flash_attn": "on"
  }
}
```

Supported keys: `ngl`, `ncmoe`, `cpu_moe`, `ctx`, `flash_attn`, `ctk`, `ctv`,
`mtp`, `mtp_n_max`, `moe_cache_mib`, `moe_cache_cpu_share`, `load_mode`.
`--no-preset` ignores the entry for one run.
Longer contexts need fewer GPU layers: 128k fits at about `-ncmoe 20`, 256k at
about `-ncmoe 28` with `-ub 256`.

## Config

Edit `config.json` (created from `config.example.json`):

| Key | Meaning |
| --- | ------- |
| `models_dir` | Folder to scan for GGUF files |
| `bin_dir` | Where `llama-server` / `llama-completion` live |
| `default_port` / `default_host` | Web server bind |
| `default_ngl` | Default GPU layers |
| `default_ncmoe` | Default MoE layers kept in RAM (`-ncmoe`); `0` = experts on GPU |
| `default_cpu_moe` | Keep all MoE experts in RAM (`--cpu-moe`) |
| `default_flash_attn` | `-fa` value: `auto`, `on` or `off` |
| `default_mtp` / `default_mtp_n_max` | Use the built-in MTP head as draft (`--spec-type draft-mtp`) and its draft token budget |
| `default_moe_cache_mib` / `default_moe_cache_cpu_share` | Default MoE expert cache (`--moe-cache-mib`) and its CPU share |
| `default_load_mode` | Default `--load-mode` (`none`, `mmap`, `mlock`, `dio`); empty = llama.cpp default |
| `model_presets` | Per-model launch options applied on selection (see above) |
| `default_ctk` / `default_ctv` | KV cache types (`-ctk` / `-ctv`), e.g. `q8_0`; empty = llama.cpp default |
| `default_ctx` | `0` = let llama.cpp decide / model default |
| `open_browser` | Auto `xdg-open` when server is up |
| `api_key` | Optional `--api-key` for `/v1` |
| `extra_server_args` / `extra_cli_args` | Extra CLI flags as JSON string arrays |

## Web mode vs your old script

`run-gpt-oss-server.sh` always loads one fixed model and starts the web server.

`local-manager` does the same web path when you choose **web**, but lets you pick any model first, and optionally run **cli** instead.

OpenAI-compatible base URL after web start:

```text
http://127.0.0.1:9898/v1
```

## Suggested extra features (nice to add next)

Already partially covered or easy follow-ups:

1. **Presets** - save named profiles (`coding-8k`, `chat-32k`, `cpu-only`) with ngl/ctx/temp/host
2. **KV cache shortcuts** - menu toggles for `-ctk q8_0 -ctv q8_0`, flash-attn `-fa on` (done)
3. **Better VRAM estimator** - use layer count + head dims from GGUF for KV math
4. **Multi-GPU helper** - prompt for `-sm` / `-ts` when >1 GPU
5. **Server status** - detect running server, show `/props`, offer restart/kill by port
6. **Model filter** - search by name/quant/min-ctx, hide models larger than free VRAM
7. **Sharded GGUF** - detect `model-00001-of-00002.gguf` groups and load the first shard (done)
8. **Download assist** - wrap `llama-server -hf repo:quant` into the menu
9. **Bench mode** - one-click `llama-bench` on selected model
10. **OpenAI smoke test** - after web start, `curl /v1/models` + tiny chat completion
11. **tmux/systemd templates** - generate a unit file or tmux session for always-on server
12. **Per-model overrides** - remember last ngl/ctx per GGUF path in `history.json`

If you want any of these implemented next, say which numbers matter most.
