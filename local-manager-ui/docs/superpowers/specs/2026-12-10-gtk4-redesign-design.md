# local-manager-ui: GTK4 + libadwaita redesign

Date: 2026-12-10
Status: proposed

## Intent

The app is a desktop front-end for a local llama.cpp workflow: pick a GGUF,
launch `llama-server` or `llama-completion`, stream logs, and run
`pull-merge-build.sh`. It works, but the GTK3 layout cannot be resized and looks
unfinished. The user wants a full visual and interaction revamp that fixes
sizing, maximizing and broken tabs, with every existing feature preserved.

## Why

Measured under a virtual display (1280x800 screen):

- The window's minimum size is about 1270x1299. The Server page alone reports a
  minimum height of 1128 px and the Settings page 1063 px.
- Both pages are unscrollable vertical boxes with one row per option, so their
  natural height becomes the window's minimum height. The window cannot shrink
  below a 1440p screen height, so small-window and maximize use is broken.
- The Server and Build splits are fixed `Gtk.Paned` widgets with
  `shrink=False` and hard-coded positions.
- The Models details pane uses a minimum-height hack to avoid clipping.
- Tabs are bare `Gtk.Notebook` pages with no visual hierarchy.

## Goals

- The window can shrink to at least 480x360 and maximize correctly on any screen.
- No control is ever clipped or unreachable. Every long page scrolls.
- Narrow windows stay usable: secondary panes collapse into an on-demand overlay.
- The app looks native and modern. GTK4 + libadwaita, because both are installed
  on the target machine as distro packages (GTK 4.14.5, libadwaita 1.5.0).
- Every feature documented in `README.md` still exists and behaves the same.
- No pip dependencies. Only PyGObject plus distro GI packages.
- `core.py` keeps its behavior; the redesign is a UI rewrite.

## Non-goals

- No new launch features, no new config keys, no new process-management behavior.
- No change to `core.py` command building, GGUF reading, process control, config
  or history formats.
- No packaging, installer or Flatpak work.
- No mobile or touch-specific layout beyond the adaptive collapse.

## Anti-goals

- A theme-only change that leaves the layout's minimum size intact.
- Hiding or removing controls to make the window smaller.
- Rewriting the backend or changing config/history semantics.
- Custom-drawn widgets where a libadwaita widget already exists.

## Approaches considered

A. GTK4 + libadwaita rewrite. Chosen. Modern widgets, adaptive split views,
   preference pages, alert dialogs and toasts. Both packages already present.
   Larger port because GTK4 removed or replaced several GTK3 widgets.
B. Keep GTK3, rebuild the layout and write Adwaita-like CSS. Rejected: fixes
   sizing but has no native adaptive widgets and more hand-written styling.
C. Install a third-party theme such as `adw-gtk3`. Rejected: changes colors only
   and fixes none of the layout defects.

## Design

### Application shell

- `Adw.Application` with the existing application id. `Adw.ApplicationWindow`
  with `Adw.ToolbarView`.
- Header bar: `Adw.ViewSwitcher` bound to a four-page `Adw.ViewStack` (Models,
  Server, Build, Settings), dark-mode toggle on the start side, status pill and
  Stop button on the end side.
- A breakpoint at 760 px switches the page switcher to a compact dropdown,
  hides the status pill text, and collapses every secondary pane so the header
  never overflows.
- A `Adw.ToastOverlay` wraps the stack for non-modal feedback.
- Window content has no large natural minimum height. Default size stays
  1180x760.
- Dark toggle uses `Adw.StyleManager`: on means prefer dark, off means follow
  the system. The icon changes with the active scheme.
- Simple warnings become `Adw.AlertDialog` (non-blocking). Confirmations such as
  "settings saved" and "path copied" become toasts. The information in every
  current warning dialog is preserved.

### Models page

- Content column: toolbar with `Gtk.SearchEntry`, a rescan button and a Details
  toggle; then the model list; then a bottom action bar.
- List is a `Gtk.ColumnView` over a `GListStore` of `ModelItem` GObjects, with
  the same five columns: Name, Quant, Size, Ctx, Est. VRAM. Columns are sortable
  and resizable. Numeric columns sort by value, not by display string.
- Search filters on all five displayed values. The item properties update in
  place when lazy metadata scanning finishes, so sort and filter stay correct.
- Details is an `Adw.OverlaySplitView` sidebar on the end side: monospace,
  read-only `Gtk.TextView` with the same lines (name, path, architecture, quant,
  size, shards, context, embedding length, blocks, RoPE base and scaling,
  experts, mmproj, parse error). Below 700 px it collapses and the Details
  toggle opens it as an overlay.
- Action bar: Load into Server tab, Launch web (suggested), Launch CLI, Copy
  path. Buttons are insensitive when no model is selected. Actions call the
  same option-collection and preset logic as today.
- Empty state: `Adw.StatusPage` showing the scanned directory and a button that
  switches to Settings.
- The "last" marker stays in the Name column.

### Server page

- `Adw.OverlaySplitView`: options sidebar plus log content.
- Options are an `Adw.PreferencesPage` with groups:
  - Model: model combo, mode combo (server/cli).
  - Memory: `-ngl`, `-ncmoe`, `--cpu-moe`, context.
  - Attention and KV: flash attention, K and V cache types. The cache types stay
    free-text `Adw.EntryRow` widgets with a preset menu, so arbitrary values are
    still accepted.
  - Network: host, port, alias, API key (hidden text).
  - Advanced: mmproj, MTP draft, MTP token count, MoE expert cache size, cache
    CPU share, load mode, extra args.
  - Command: live, selectable, wrapped command preview.
  - Recent: the last distinct launches, one activated row each.
- Bottom action bar with Start (suggested) and Start CLI. It stays visible while
  the options scroll.
- Log content: a top status strip with a spinner, the text "Idle" / "Starting
  server... url (status)" / "Ready url" / "Timed out", and an Open web UI button
  enabled when the health probe succeeds. Below it, the shared log widget with
  title, auto-scroll, copy, clear and the same timestamped, colored lines.
- All existing behavior is kept: health probe every second for up to 300 s, open
  the browser on ready when configured, port-in-use fallback, free-VRAM `-ncmoe`
  suggestion, MTP sensitivity by nextn head, preset apply and reset on model
  change, alias placeholder, command preview updates, running-state button
  sensitivity, recent history.
- Below 760 px the options sidebar collapses and a sliders toggle opens it as an
  overlay. Start and Start CLI remain reachable through that toggle.

### Build page

- Same split pattern: options sidebar with a repository info row and upstream
  branch, target branch, CUDA arch, jobs, build dir and clean toggle; bottom
  action bar with Build and Open in terminal; streamed build log as content with
  the same coloring and Stop behavior. Note text about
  `pull-merge-build.sh` stays.
- Git info refreshes on page show, as today.

### Settings page

- `Adw.PreferencesPage` with groups:
  - Paths: models_dir and bin_dir, each with a folder button using `Gtk.FileDialog`.
  - Server defaults: host, port, ngl, ctx, ncmoe, cpu_moe, flash_attn, ctk, ctv,
    mtp, mtp_n_max.
  - MoE cache: mib, cpu share, load mode.
  - Behavior: open_browser, skip_mmproj.
  - Extra arguments: server and CLI.
  - Presets: read-only list of configured `model_presets` names.
  - About: config file path, repo root, build script path.
- Save settings and Reload from disk sit in a sticky page header above the
  scrolling page, with a status label. Save writes the same keys through
  `core.save_config` to the active config path and triggers a model refresh.
  Reload repopulates from disk.
- Reload and Save both use the config path the app was started with, instead of
  always using the default path. This fixes a real defect; behavior for the
  default path is unchanged.

### Shared log widget

- `Gtk.Box` with a toolbar (title, copy, clear, auto-scroll) and a monospace
  `Gtk.TextView` in a `Gtk.ScrolledWindow`.
- Same 6000-line cap, timestamp prefix, severity tags and auto-scroll. Copy uses
  the GTK4 widget clipboard API.
- Because the scrolled view's minimum height is one line, it never forces a large
  window.

### Sizing and adaptivity

- No widget sets a large minimum width or height. Forms live in preference pages
  or scroll windows. Split sidebars collapse instead of enforcing their width.
- Breakpoints: one pair at 760/761 px. Below 760 px the header uses the compact
  page dropdown and the Models details, Server options and Build options panes
  collapse. libadwaita applies one breakpoint per window, so all setters live in
  the same pair.
- Verified target: 420x300, 480x360 and 1920x1080, plus maximize.

### Styling

- libadwaita defaults for widgets and colors, so light and dark follow the
  system. A small CSS layer remains for the status pill, warning/bad/ok colors,
  a monospace class and log tag colors.
- Reuse system symbolic icons. No image assets.

### Threading and backend

- Unchanged: all subprocess work on background threads, all widget updates
  dispatched through `GLib.idle_add`. `core.py` is not modified.
- `__main__.py` and `README.md` update the requirement text to
  `gir1.2-gtk-4.0` and `gir1.2-adw-1`. The `run` launcher is unchanged.

## Feature preservation checklist

- Config load order, `--config`, save target and history read/write.
- Model discovery, split GGUF grouping, sibling mmproj detection, lazy metadata.
- Filter, sort, columns, last-used marker, details content, empty state.
- All model actions and their reuse of Server tab options and presets.
- Every server field and its command mapping.
- Preset apply/reset, `-ncmoe` suggestion, MTP gating, alias default.
- Command preview, Start, Start CLI, Open web UI, recent launches.
- Log streaming, tags, timestamps, cap, auto-scroll, copy, clear.
- Health probe, ready state, browser open behavior, timeout.
- Port-in-use path, missing binary and missing terminal warnings.
- Stop button and process-group termination.
- Build fields, build run, log, success/failure status, git refresh, open terminal.
- Settings: every key, browse buttons, save, reload, model refresh, path display.
- Dark mode toggle.
- Global status text for models count, git branch, server and build states.

## Verification

- Run the app under Xvfb. Capture each page at 1180x760, 900x600, 480x360 and
  1920x1080. Confirm no clipping, no panes stuck open or closed, and no GTK
  minimum-size warnings.
- Programmatic smoke checks with a temporary config: select models, filter,
  sort, inspect details, apply a preset, read the command preview, toggle
  switches, save and reload settings, append and clear logs, enable and disable
  buttons. Do not launch real servers.
- Grep the diff for GTK3-only calls (`set_border_width`, `show_all`,
  `ComboBoxText`, `Gtk.Clipboard.get_default`, `Gtk.MessageDialog`,
  `treeview`, `PackStart` Python binding names) to catch leftovers.
- Confirm `python3 -m compileall` passes.

## Risks

- GTK4 replaces widgets used here. Each mapping must be checked at runtime, not
  just by import. The ColumnView sorting and filtering path is the riskiest.
- `Adw.OverlaySplitView` breakpoint wiring must not leave sidebars stuck hidden
  or visible after resizing.
- Log tag colors must remain readable in both light and dark.
- Distro GI package versions differ. The design uses APIs present in GTK 4.14 and
  libadwaita 1.5, which are the versions on the target machine.

## Calls left to the builder

- Exact spacing and density inside preference groups; keep it compact for a dev
  tool without overriding libadwaita's look.
- Whether to split the UI module into smaller files; one `gtk_ui.py` rewrite is
  acceptable.
- Exact keyboard shortcuts, if any, beyond defaults.
- Whether to persist window size across runs. This is not required.
