"""GTK4 + libadwaita user interface for local-manager-ui.

Threading model: all subprocess work runs on background threads. Every
callback that touches a widget is dispatched through GLib.idle_add so only
the main thread builds UI.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any, Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Pango", "1.0")

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango  # noqa: E402

from . import core  # noqa: E402

APP_ID = "org.llamacpp.LocalManagerUI"
MAX_LOG_LINES = 6000


def idle(fn: Callable[[], None]) -> None:
    GLib.idle_add(lambda: (fn(), False)[1])


# --------------------------------------------------------------------------
# small widget helpers
# --------------------------------------------------------------------------

class DropdownRow(Adw.ActionRow):
    """Dropdown row that shows full item text in both the row and its popup."""

    __gtype_name__ = "LMDropdownRow"

    selected = GObject.Property(type=int, default=-1)

    def __init__(self, title: str) -> None:
        super().__init__(title=title)
        self._values: list[str] = []
        self._model = Gtk.StringList.new([])
        self._item_rows: list[Gtk.ListBoxRow] = []
        self._item_checks: list[Gtk.Image] = []
        self.set_activatable(True)
        self.connect("activated", lambda *_: self._popover.popup())

        self._popover = Gtk.Popover()
        self._popover.set_parent(self)
        self._popover.connect("closed", self._on_popover_closed)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        outer.set_margin_top(6)
        outer.set_margin_bottom(6)
        outer.set_margin_start(6)
        outer.set_margin_end(6)

        self._search = Gtk.SearchEntry()
        self._search.set_placeholder_text("Filter")
        self._search.connect("search-changed", self._on_search)
        outer.append(self._search)

        self._list = Gtk.ListBox()
        self._list.set_selection_mode(Gtk.SelectionMode.NONE)
        self._list.set_show_separators(True)
        self._list.connect("row-activated", self._on_row_activated)
        self._scroll = Gtk.ScrolledWindow()
        self._scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._scroll.set_max_content_height(420)
        self._scroll.set_propagate_natural_height(True)
        self._scroll.set_child(self._list)
        outer.append(self._scroll)
        self._popover.set_child(outer)

        arrow = Gtk.Image(icon_name="pan-down-symbolic")
        arrow.add_css_class("dim-label")
        self.add_suffix(arrow)

    def get_model(self) -> Gtk.StringList:
        return self._model

    def set_values(self, values: list[str]) -> None:
        self._values = list(values)
        self._model = Gtk.StringList.new(self._values)
        self._search.set_text("")
        for row in list(self._list):
            self._list.remove(row)
        self._item_rows = []
        self._item_checks = []

        layout = self.create_pango_layout("")
        widest = 0
        for index, value in enumerate(self._values):
            layout.set_text(value, -1)
            widest = max(widest, layout.get_pixel_size()[0])
            row = Gtk.ListBoxRow()
            row.set_activatable(True)
            row.set_name(str(index))
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            box.set_margin_start(6)
            box.set_margin_end(6)
            box.set_margin_top(3)
            box.set_margin_bottom(3)
            label = Gtk.Label(label=value or "(default)", xalign=0.0)
            label.set_ellipsize(Pango.EllipsizeMode.NONE)
            label.set_wrap(True)
            label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
            label.set_hexpand(True)
            label.set_tooltip_text(value)
            box.append(label)
            check = Gtk.Image(icon_name="object-select-symbolic")
            check.set_visible(False)
            box.append(check)
            row.set_child(box)
            self._list.append(row)
            self._item_rows.append(row)
            self._item_checks.append(check)

        self._search.set_visible(len(self._values) > 6)
        self._scroll.set_size_request(min(900, max(200, widest + 100)), -1)
        self._sync_selected()

    def get_selected(self) -> int:
        return self.selected

    def set_selected(self, index: int) -> None:
        if index != self.selected:
            self.selected = index
        self._sync_selected()

    def _sync_selected(self) -> None:
        index = self.selected
        text = self._values[index] if 0 <= index < len(self._values) else ""
        self.set_subtitle(text or "(none)")
        if len(text) > 40:
            self.set_tooltip_text(text)
            self._tooltip_owned = True
        elif getattr(self, "_tooltip_owned", False):
            self.set_tooltip_text(None)
            self._tooltip_owned = False
        for i, check in enumerate(self._item_checks):
            check.set_visible(i == index)

    def _on_row_activated(self, _list: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
        self.set_selected(int(row.get_name()))
        self._popover.popdown()

    def _on_search(self, _entry: Gtk.SearchEntry) -> None:
        query = self._search.get_text().casefold()
        for row, value in zip(self._item_rows, self._values):
            row.set_visible(not query or query in value.casefold())

    def _on_popover_closed(self, _popover: Gtk.Popover) -> None:
        self._search.set_text("")


def _combo_values(row: DropdownRow) -> str:
    model = row.get_model()
    index = row.get_selected()
    if model is None or index < 0 or index >= model.get_n_items():
        return ""
    return model.get_string(index)


def _set_combo_values(row: DropdownRow, values: list[str], value: str = "") -> None:
    row.set_values(values)
    selected = values.index(value) if value in values else 0
    row.set_selected(selected)


def _spin_row(title: str, low: float, high: float, step: float,
              tooltip: str = "", digits: int = 0) -> Adw.SpinRow:
    row = Adw.SpinRow.new_with_range(low, high, step)
    row.set_title(title)
    row.set_digits(digits)
    if tooltip:
        row.set_tooltip_text(tooltip)
    return row


def _switch_row(title: str, tooltip: str = "") -> Adw.SwitchRow:
    row = Adw.SwitchRow(title=title)
    if tooltip:
        row.set_tooltip_text(tooltip)
    return row


def _entry_row(title: str, tooltip: str = "") -> Adw.EntryRow:
    row = Adw.EntryRow(title=title)
    if tooltip:
        row.set_tooltip_text(tooltip)
    return row


def _add_suggestion_menu(row: Adw.EntryRow, values: list[str]) -> None:
    """Attach a small menu of common values to a free-text entry row."""
    popover = Gtk.Popover()
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    box.set_margin_top(6)
    box.set_margin_bottom(6)
    for value in values:
        btn = Gtk.Button(label=value or "(default)")
        btn.add_css_class("flat")
        btn.set_tooltip_text(value or "(default)")
        label = btn.get_child()
        if isinstance(label, Gtk.Label):
            label.set_ellipsize(Pango.EllipsizeMode.NONE)
            label.set_wrap(True)
        btn.connect("clicked", lambda _b, v=value: (row.set_text(v), popover.popdown()))
        box.append(btn)
    popover.set_child(box)
    menu = Gtk.MenuButton(icon_name="pan-down-symbolic")
    menu.add_css_class("flat")
    menu.set_tooltip_text("Preset values")
    menu.set_popover(popover)
    row.add_suffix(menu)


# --------------------------------------------------------------------------
# log view
# --------------------------------------------------------------------------

class LogView(Gtk.Box):
    def __init__(self, title: str = "Log") -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.set_margin_start(6)
        self.set_margin_end(6)
        self.set_margin_top(4)
        self.set_margin_bottom(6)

        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.title = Gtk.Label(label=title, xalign=0.0)
        self.title.add_css_class("dim-label")
        self.title.set_hexpand(True)
        bar.append(self.title)

        self.autoscroll = Gtk.CheckButton(label="Auto-scroll")
        self.autoscroll.set_active(True)
        bar.append(self.autoscroll)

        copy_btn = Gtk.Button(icon_name="edit-copy-symbolic")
        copy_btn.add_css_class("flat")
        copy_btn.set_tooltip_text("Copy all")
        copy_btn.connect("clicked", self._on_copy)
        bar.append(copy_btn)

        clear_btn = Gtk.Button(icon_name="edit-clear-symbolic")
        clear_btn.add_css_class("flat")
        clear_btn.set_tooltip_text("Clear")
        clear_btn.connect("clicked", lambda *_: self.clear())
        bar.append(clear_btn)
        self.append(bar)

        self.buffer = Gtk.TextBuffer()
        self.buffer.create_tag("ts", foreground="#888888")
        self.buffer.create_tag("err", foreground="#e01b24")
        self.buffer.create_tag("ok", foreground="#2ec27e")
        self.buffer.create_tag("sys", foreground="#1c71d8")
        self.buffer.create_tag("warn", foreground="#e5a50a")

        self.view = Gtk.TextView(buffer=self.buffer)
        self.view.set_editable(False)
        self.view.set_cursor_visible(False)
        self.view.set_monospace(True)
        self.view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.view.set_top_margin(6)
        self.view.set_bottom_margin(6)
        self.view.set_left_margin(8)
        self.view.set_right_margin(8)

        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.scroll.set_child(self.view)
        self.scroll.set_vexpand(True)
        self.append(self.scroll)

    def append_line(self, text: str, tag: str = "") -> None:
        end = self.buffer.get_end_iter()
        if tag:
            self.buffer.insert_with_tags_by_name(end, text + "\n", tag)
        else:
            self.buffer.insert(end, text + "\n")
        if self.buffer.get_line_count() > MAX_LOG_LINES:
            start = self.buffer.get_start_iter()
            cut = self.buffer.get_iter_at_line(self.buffer.get_line_count() - MAX_LOG_LINES)
            self.buffer.delete(start, cut)
        if self.autoscroll.get_active():
            GLib.idle_add(self._scroll_to_end)

    def line(self, text: str, tag: str = "") -> None:
        stamp = time.strftime("%H:%M:%S")
        end = self.buffer.get_end_iter()
        self.buffer.insert_with_tags_by_name(end, f"[{stamp}] ", "ts")
        self.append_line(text, tag)

    def clear(self) -> None:
        self.buffer.set_text("")

    def _scroll_to_end(self) -> bool:
        adj = self.scroll.get_vadjustment()
        adj.set_value(adj.get_upper())
        return False

    def _on_copy(self, *_: Any) -> None:
        start, end = self.buffer.get_bounds()
        cb = self.get_clipboard()
        if cb is not None:
            cb.set(self.buffer.get_text(start, end, False))


# --------------------------------------------------------------------------
# model list items
# --------------------------------------------------------------------------

class ModelItem(GObject.Object):
    __gtype_name__ = "LMModelItem"

    name = GObject.Property(type=str, default="")
    quant = GObject.Property(type=str, default="")
    size_text = GObject.Property(type=str, default="")
    ctx_text = GObject.Property(type=str, default="")
    vram_text = GObject.Property(type=str, default="")
    size_value = GObject.Property(type=float, default=0.0)
    ctx_value = GObject.Property(type=float, default=0.0)
    vram_value = GObject.Property(type=float, default=0.0)

    def __init__(self, model: core.ModelRef, last_path: str = "") -> None:
        super().__init__()
        self.model = model
        self.path = str(model.path)
        self.name = model.name + ("  (last)" if self.path == last_path else "")


# --------------------------------------------------------------------------
# applications
# --------------------------------------------------------------------------

class LocalManagerApp(Adw.Application):
    def __init__(self, config_path: Path | None = None) -> None:
        super().__init__(application_id=APP_ID)
        self.cfg, self.cfg_path = core.load_config(config_path)
        self.hist = core.load_history()
        self.job: core.SpawnedJob | None = None
        self.job_kind = ""
        self.last_opts: core.LaunchOptions | None = None
        self.win: MainWindow | None = None

    def do_activate(self) -> None:  # noqa: N802
        if self.win is None:
            self.win = MainWindow(self)
        self.win.present()

    def is_busy(self) -> bool:
        return self.job is not None and self.job.running

    def start_server(self, opts: core.LaunchOptions) -> None:
        if self.win:
            self.win.start_server(opts)

    def start_build(self) -> None:
        if self.win:
            self.win.start_build()


class MainWindow(Adw.ApplicationWindow):
    PAGE_TITLES = {
        "models": "Models",
        "server": "Server",
        "build": "Build",
        "settings": "Settings",
    }

    def __init__(self, app: LocalManagerApp) -> None:
        super().__init__(application=app, title="llama.cpp local manager")
        self.app = app
        self.cfg = app.cfg
        self.set_default_size(1180, 760)
        self.set_size_request(420, 300)

        self._load_css()
        self.ai = 0  # idle-load cursor for model metadata
        self._models: list[core.ModelRef] = []
        self._log_flags = core.ServerLogFlags()

        self.stack = Adw.ViewStack()
        self.stack.set_vexpand(True)
        self.stack.set_hexpand(True)

        self.models_view = ModelsView(self)
        self.server_view = ServerView(self)
        self.build_view = BuildView(self)
        self.settings_view = SettingsView(self)

        self.stack.add_titled_with_icon(self.models_view, "models", "Models", "view-grid-symbolic")
        self.stack.add_titled_with_icon(self.server_view, "server", "Server", "network-server-symbolic")
        self.stack.add_titled_with_icon(self.build_view, "build", "Build", "applications-engineering-symbolic")
        self.stack.add_titled_with_icon(self.settings_view, "settings", "Settings", "preferences-system-symbolic")

        self.view_switcher = Adw.ViewSwitcher(stack=self.stack, policy=Adw.ViewSwitcherPolicy.WIDE)

        self.nav_popover = Gtk.Popover()
        nav_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        nav_box.set_margin_top(6)
        nav_box.set_margin_bottom(6)
        for name, title in self.PAGE_TITLES.items():
            btn = Gtk.Button(label=title)
            btn.add_css_class("flat")
            btn.set_halign(Gtk.Align.START)
            btn.connect(
                "clicked",
                lambda _b, n=name: (self.stack.set_visible_child_name(n), self.nav_popover.popdown()),
            )
            nav_box.append(btn)
        self.nav_popover.set_child(nav_box)
        self.nav_button = Gtk.MenuButton(label="Models")
        self.nav_button.add_css_class("flat")
        self.nav_button.set_popover(self.nav_popover)
        self.nav_button.set_tooltip_text("Switch page")
        self.nav_button.set_visible(False)

        nav_area = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        nav_area.append(self.view_switcher)
        nav_area.append(self.nav_button)
        self.stack.connect("notify::visible-child-name", self._on_page_changed)

        header = Adw.HeaderBar()
        header.set_title_widget(nav_area)

        self.dark_btn = Gtk.ToggleButton(icon_name="weather-clear-night-symbolic")
        self.dark_btn.add_css_class("flat")
        self.dark_btn.set_tooltip_text("Toggle dark theme")
        self.dark_btn.connect("toggled", self._on_dark_toggled)
        header.pack_start(self.dark_btn)

        self.status_label = Gtk.Label(label="idle")
        self.status_label.add_css_class("lm-status")
        self.status_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.status_label.set_max_width_chars(40)
        header.pack_end(self.status_label)

        self.stop_btn = Gtk.Button(label="Stop")
        self.stop_btn.add_css_class("destructive-action")
        self.stop_btn.set_visible(False)
        self.stop_btn.set_sensitive(False)
        self.stop_btn.connect("clicked", self._on_stop)
        header.pack_end(self.stop_btn)

        self.toast_overlay = Adw.ToastOverlay()
        self.toast_overlay.set_child(self.stack)

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)
        toolbar.set_content(self.toast_overlay)
        self.set_content(toolbar)

        self._install_breakpoints()

        self.refresh_models()
        self.refresh_git()
        self.stack.set_visible_child_name("models")

    # -- styling ---------------------------------------------------------

    def _load_css(self) -> None:
        css = """
        .lm-status {
            background: alpha(currentColor, 0.08);
            border-radius: 999px;
            padding: 2px 10px;
            font-weight: bold;
        }
        .lm-ok { color: #2ec27e; }
        .lm-bad { color: #e01b24; }
        .lm-warn { color: #e5a50a; }
        .lm-mono { font-family: monospace; }
        """
        try:
            provider = Gtk.CssProvider()
            provider.load_from_data(css.encode("utf-8"))
            display = Gdk.Display.get_default()
            if display is not None:
                Gtk.StyleContext.add_provider_for_display(
                    display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
                )
        except Exception:  # noqa: BLE001 - CSS is cosmetic
            pass

    def _install_breakpoints(self) -> None:
        # libadwaita applies one breakpoint per window, so group all setters
        # under a single narrow/wide pair at the same width.
        splits = (
            (self.models_view.split, self.models_view.sidebar_toggle),
            (self.server_view.split, self.server_view.sidebar_toggle),
            (self.build_view.split, self.build_view.sidebar_toggle),
        )

        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 760px"))
        for split, toggle in splits:
            narrow.add_setter(split, "collapsed", True)
            narrow.add_setter(split, "show-sidebar", False)
            narrow.add_setter(toggle, "visible", True)
        narrow.add_setter(self.status_label, "visible", False)
        narrow.add_setter(self.view_switcher, "visible", False)
        narrow.add_setter(self.nav_button, "visible", True)
        self.add_breakpoint(narrow)

        wide = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("min-width: 761px"))
        for split, toggle in splits:
            wide.add_setter(split, "collapsed", False)
            wide.add_setter(split, "show-sidebar", True)
            wide.add_setter(toggle, "visible", False)
        wide.add_setter(self.status_label, "visible", True)
        wide.add_setter(self.view_switcher, "visible", True)
        wide.add_setter(self.nav_button, "visible", False)
        self.add_breakpoint(wide)

    def _on_dark_toggled(self, btn: Gtk.ToggleButton) -> None:
        active = btn.get_active()
        manager = Adw.StyleManager.get_default()
        if manager is not None:
            manager.set_color_scheme(
                Adw.ColorScheme.FORCE_DARK if active else Adw.ColorScheme.DEFAULT
            )
        btn.set_icon_name(
            "weather-clear-symbolic" if active else "weather-clear-night-symbolic"
        )

    # -- status ----------------------------------------------------------

    def show_page(self, name: str) -> None:
        self.stack.set_visible_child_name(name)

    def set_status(self, text: str, kind: str = "") -> None:
        self.status_label.set_text(text)
        ctx = self.status_label.get_style_context()
        for cls in ("lm-ok", "lm-bad", "lm-warn"):
            ctx.remove_class(cls)
        if kind:
            ctx.add_class(kind)

    def toast(self, text: str) -> None:
        self.toast_overlay.add_toast(Adw.Toast.new(text))

    def _refresh_stop_visibility(self) -> None:
        busy = self.app.is_busy()
        self.stop_btn.set_sensitive(busy)
        self.stop_btn.set_visible(busy)

    def _begin_job(self, kind: str) -> bool:
        if self.app.is_busy():
            self._warn("Another job is already running. Stop it first.")
            return False
        self.app.job_kind = kind
        self._refresh_stop_visibility()
        return True

    def _warn(self, msg: str) -> None:
        dialog = Adw.AlertDialog(heading="Warning", body=msg)
        dialog.add_response("ok", "OK")
        dialog.set_default_response("ok")
        dialog.set_close_response("ok")
        dialog.present(self)

    def _on_stop(self, *_: Any) -> None:
        if self.app.job and self.app.job.running:
            self.set_status("stopping...", "lm-warn")
            target = self.app.job
            threading.Thread(target=target.stop, daemon=True).start()

    # -- model list ------------------------------------------------------

    def refresh_models(self) -> None:
        models_dir = Path(self.cfg.get("models_dir", "")).expanduser()
        self._models = core.discover_models(models_dir)
        self.app.ai = 0
        self.models_view.set_models(self._models, last_model=self.app.hist.get("last_model", ""))
        self.server_view.set_models(self._models, last_model=self.app.hist.get("last_model", ""))
        self.set_status(f"{len(self._models)} models", "")
        if not self._models:
            self.models_view.show_empty(str(models_dir))
        GLib.idle_add(self._tick_idle_scan)

    def _tick_idle_scan(self) -> bool:
        """Lazily read GGUF headers a few at a time so the UI stays instant."""
        if self.app.ai < len(self._models):
            end = min(self.app.ai + 3, len(self._models))
            for i in range(self.app.ai, end):
                self.models_view.load_row_metadata(i)
            self.app.ai = end
            return True
        return False

    def refresh_git(self) -> None:
        info = core.git_info()
        branch = info.get("branch", "?")
        head = info.get("head", "?")
        dirty = " *" if info.get("dirty") else ""
        self.build_view.set_git_info(f"{branch} @{head}{dirty}")
        if self.app.job is None:
            self.set_status(f"{branch}{dirty}", "")

    # -- launch ----------------------------------------------------------

    def start_server(self, opts: core.LaunchOptions) -> None:
        if not self._begin_job("server"):
            return
        url = core.server_url(opts)
        if core.port_in_use(opts.host, opts.port):
            self.server_view.log.line(f"Port {opts.port} already in use -> {url}", "warn")
            self.server_view.log.line("Opening the existing server instead.", "sys")
            core.open_in_browser(url)
            return

        cmd = core.build_command(opts)
        exe = Path(cmd[0])
        if not exe.exists():
            self._warn(f"Binary not found:\n{exe}\n\nBuild llama.cpp or fix bin_dir in Settings.")
            return

        self.last_opts = opts
        self.app.hist = core.record_launch(self.app.hist, opts)
        try:
            core.save_history(self.app.hist)
        except OSError:
            pass
        self.server_view.refresh_recent()

        log = self.server_view.log
        log.line(f"$ {core.command_to_shell(cmd)}", "sys")
        self.set_status("server starting...", "lm-warn")
        self.server_view.set_running(True, url)
        self._log_flags = core.ServerLogFlags()

        self.app.job = core.spawn_job(
            cmd, mode="server", label="llama-server", cwd=core.REPO_ROOT,
            on_line=lambda line: self._on_server_line(line),
            on_done=self._on_server_done,
            idle_scheduler=idle,
        )
        self._refresh_stop_visibility()
        self.server_view.start_health_probe(url, open_browser=bool(self.cfg.get("open_browser", True)))

    def _on_server_line(self, line: str) -> None:
        text = core.strip_ansi(line)
        core.scan_server_log_line(self._log_flags, text)
        self.server_view.log.append_line(text)

    def _on_server_done(self, code: int) -> None:
        self.app.job = None
        self._refresh_stop_visibility()
        self.server_view.set_running(False, "")
        if code == 0:
            self.server_view.log.line("server exited cleanly", "ok")
            self.set_status("idle", "")
        else:
            self.server_view.log.line(f"server exited with code {code}", "err")
            opts = self.last_opts
            flags = self._log_flags
            if flags.moe_cache_oom:
                cache = opts.moe_cache_mib if opts else 0
                self.server_view.log.line(
                    f"MoE expert cache did not fit: lower -moe-cache-mib (currently {cache} MiB) "
                    f"or raise -ncmoe (currently {opts.ncmoe if opts else '?'})",
                    "warn",
                )
            elif flags.mtp_oom and flags.oom:
                self.server_view.log.line(
                    "MTP draft context did not fit: disable MTP draft, lower -c, "
                    "or lower -moe-cache-mib",
                    "warn",
                )
            elif flags.oom:
                self.server_view.log.line(
                    "out of VRAM: raise -ncmoe, lower -c, lower -moe-cache-mib, "
                    "or disable the mmproj",
                    "warn",
                )
            if flags.ngl_blocked:
                self.server_view.log.line(
                    "llama.cpp could not auto-fit because -ngl is set explicitly; "
                    "lower -ngl to free VRAM",
                    "warn",
                )
            self.set_status(f"server exit {code}", "lm-bad")

    # -- CLI -------------------------------------------------------------

    def run_cli(self, opts: core.LaunchOptions) -> None:
        binary = core.find_cli_bin(opts.bin_dir, mmproj=bool(opts.model.mmproj and opts.use_mmproj),
                                   preferred=opts.cli_bin)
        if binary is None:
            self._warn(f"No CLI binary found in {opts.bin_dir}.")
            return
        opts.cli_bin = binary.name
        cmd = core.build_command(opts)
        if not binary.exists():
            self._warn(f"Binary not found:\n{binary}")
            return

        self.app.hist = core.record_launch(self.app.hist, opts)
        try:
            core.save_history(self.app.hist)
        except OSError:
            pass

        term = core.find_terminal()
        log = self.server_view.log
        if term is None:
            self._warn("No terminal emulator found (gnome-terminal, konsole, ...).")
            log.line("CLI launch needs a terminal emulator.", "err")
            return
        name, base = term
        log.line(f"$ {core.command_to_shell(cmd)}", "sys")
        log.line(f"launching in {name}...", "sys")
        core.spawn_job(base + cmd, mode="cli", label=opts.model.name, cwd=core.REPO_ROOT,
                       on_line=lambda line: log.append_line(core.strip_ansi(line)),
                       idle_scheduler=idle)

    # -- build -----------------------------------------------------------

    def start_build(self) -> None:
        if not self._begin_job("build"):
            return
        spec = self.build_view.build_spec()
        if not core.BUILD_SCRIPT.exists():
            self._warn(f"Build script not found:\n{core.BUILD_SCRIPT}")
            return
        cmd, env = core.build_script_cmd(**spec)
        log = self.build_view.log
        log.clear()
        log.line(f"$ {core.command_to_shell(cmd)}", "sys")
        if env:
            log.line("env: " + " ".join(f"{k}={v}" for k, v in env.items()), "sys")
        self.set_status("building...", "lm-warn")
        self.build_view.set_running(True)

        def on_line(line: str) -> None:
            clean = core.strip_ansi(line)
            low = clean.lower()
            tag = ""
            if " error" in low or "error:" in low or clean.startswith("!!") or "failed" in low:
                tag = "err"
            elif clean.startswith("==>") or clean.startswith("-->"):
                tag = "sys"
            log.append_line(clean, tag)

        self.app.job = core.spawn_job(
            cmd, mode="build", label="pull-merge-build.sh", cwd=core.REPO_ROOT, env=env,
            on_line=on_line, on_done=self._on_build_done, idle_scheduler=idle,
        )
        self._refresh_stop_visibility()

    def _on_build_done(self, code: int) -> None:
        self.app.job = None
        self._refresh_stop_visibility()
        self.build_view.set_running(False)
        if code == 0:
            self.build_view.log.line("build finished OK", "ok")
            self.set_status("build OK", "lm-ok")
        else:
            self.build_view.log.line(f"build failed (exit {code})", "err")
            self.set_status(f"build exit {code}", "lm-bad")
        self.refresh_git()

    # -- misc ------------------------------------------------------------

    def _on_page_changed(self, _stack: Adw.ViewStack, _pspec: Any) -> None:
        name = self.stack.get_visible_child_name() or ""
        self.nav_button.set_label(self.PAGE_TITLES.get(name, name))
        if name == "build":
            self.refresh_git()

    def open_url(self, url: str) -> None:
        if not core.open_in_browser(url):
            self._warn(f"Could not open a browser. URL:\n{url}")


# --------------------------------------------------------------------------
# models tab
# --------------------------------------------------------------------------

class ModelsView(Gtk.Box):
    COLUMNS = (
        ("Name", "name", "name", False, True),
        ("Quant", "quant", "quant", False, False),
        ("Size", "size_text", "size_value", True, False),
        ("Ctx", "ctx_text", "ctx_value", True, False),
        ("Est. VRAM", "vram_text", "vram_value", True, False),
    )

    def __init__(self, win: MainWindow) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.win = win
        self._models: list[core.ModelRef] = []
        self._last_model = ""
        self._selected_model: core.ModelRef | None = None

        tools = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        tools.set_margin_start(12)
        tools.set_margin_end(12)
        tools.set_margin_top(8)
        tools.set_margin_bottom(6)
        self.filter = Gtk.SearchEntry()
        self.filter.set_placeholder_text("Filter models (name, quant, arch)")
        self.filter.set_hexpand(True)
        self.filter.connect("search-changed", self._on_filter)
        tools.append(self.filter)

        refresh = Gtk.Button(icon_name="view-refresh-symbolic")
        refresh.add_css_class("flat")
        refresh.set_tooltip_text("Rescan models_dir")
        refresh.connect("clicked", lambda *_: self.win.refresh_models())
        tools.append(refresh)

        self.sidebar_toggle = Gtk.ToggleButton(label="Details")
        self.sidebar_toggle.add_css_class("flat")
        self.sidebar_toggle.set_tooltip_text("Show model details")
        self.sidebar_toggle.set_visible(False)
        tools.append(self.sidebar_toggle)
        self.append(tools)

        self.items = Gio.ListStore.new(ModelItem)
        self.custom_filter = Gtk.CustomFilter.new(self._match_item)
        self.filter_model = Gtk.FilterListModel(model=self.items, filter=self.custom_filter)
        self.column_view = Gtk.ColumnView()
        self.sort_model = Gtk.SortListModel(
            model=self.filter_model, sorter=self.column_view.get_sorter()
        )
        self.selection = Gtk.SingleSelection(model=self.sort_model, autoselect=False)
        self.selection.connect("notify::selected-item", self._on_select)
        self.column_view.set_model(self.selection)
        self.column_view.set_show_column_separators(True)
        self.column_view.set_show_row_separators(True)

        for title, text_prop, sort_prop, numeric, expand in self.COLUMNS:
            factory = Gtk.SignalListItemFactory()
            factory.connect("setup", lambda _f, li, n=numeric: self._setup_cell(li, n))
            factory.connect("bind", lambda _f, li, p=text_prop: self._bind_cell(li, p))
            factory.connect("unbind", self._unbind_cell)
            column = Gtk.ColumnViewColumn(title=title, factory=factory)
            column.set_resizable(True)
            column.set_expand(expand)
            column.set_sorter(Gtk.CustomSorter.new(self._sort_items, sort_prop))
            self.column_view.append_column(column)

        list_scroll = Gtk.ScrolledWindow()
        list_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        list_scroll.set_child(self.column_view)
        list_scroll.set_vexpand(True)

        self.empty_page = Adw.StatusPage()
        self.empty_page.set_icon_name("folder-open-symbolic")
        self.empty_page.set_title("No models found")
        empty_btn = Gtk.Button(label="Open Settings")
        empty_btn.add_css_class("suggested-action")
        empty_btn.set_halign(Gtk.Align.CENTER)
        empty_btn.connect("clicked", lambda *_: self.win.show_page("settings"))
        self.empty_page.set_child(empty_btn)

        self.list_stack = Gtk.Stack()
        self.list_stack.set_vexpand(True)
        self.list_stack.add_named(list_scroll, "list")
        self.list_stack.add_named(self.empty_page, "empty")

        details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        details_head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        details_head.set_margin_start(12)
        details_head.set_margin_end(12)
        details_head.set_margin_top(10)
        details_head.set_margin_bottom(4)
        details_title = Gtk.Label(label="Model details", xalign=0.0)
        details_title.add_css_class("heading")
        details_head.append(details_title)
        details.append(details_head)

        self.detail_buf = Gtk.TextBuffer()
        self.detail = Gtk.TextView(buffer=self.detail_buf)
        self.detail.set_editable(False)
        self.detail.set_cursor_visible(False)
        self.detail.set_monospace(True)
        self.detail.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.detail.set_top_margin(6)
        self.detail.set_bottom_margin(6)
        self.detail.set_left_margin(8)
        self.detail.set_right_margin(8)
        detail_scroll = Gtk.ScrolledWindow()
        detail_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        detail_scroll.set_child(self.detail)
        detail_scroll.set_vexpand(True)
        details.append(detail_scroll)

        self.split = Adw.OverlaySplitView(sidebar=details, content=self.list_stack)
        self.split.set_sidebar_position(Gtk.PackType.END)
        self.split.set_show_sidebar(True)
        self.split.set_min_sidebar_width(280)
        self.split.set_max_sidebar_width(420)
        self.split.set_vexpand(True)
        self.sidebar_toggle.bind_property(
            "active", self.split, "show-sidebar",
            GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE,
        )
        self.append(self.split)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        actions.set_margin_start(12)
        actions.set_margin_end(12)
        actions.set_margin_top(6)
        actions.set_margin_bottom(10)
        self.load_btn = Gtk.Button(label="Load")
        self.load_btn.set_tooltip_text("Load into the Server tab")
        self.load_btn.connect("clicked", self._on_load_into_server)
        actions.append(self.load_btn)

        self.web_btn = Gtk.Button(label="Launch web")
        self.web_btn.set_tooltip_text("Start llama-server and open the web UI")
        self.web_btn.add_css_class("suggested-action")
        self.web_btn.connect("clicked", self._on_launch_web)
        actions.append(self.web_btn)

        self.cli_btn = Gtk.Button(label="Launch CLI")
        self.cli_btn.set_tooltip_text("Start llama-completion in a terminal")
        self.cli_btn.connect("clicked", self._on_launch_cli)
        actions.append(self.cli_btn)

        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        actions.append(spacer)

        self.copy_btn = Gtk.Button(label="Copy")
        self.copy_btn.set_tooltip_text("Copy the model path")
        self.copy_btn.connect("clicked", self._on_copy_path)
        actions.append(self.copy_btn)
        self.append(actions)

        self._set_actions_sensitive(False)
        self.empty_page.set_description("Set models_dir in the Settings tab.")

    # -- list wiring -----------------------------------------------------

    def _setup_cell(self, list_item: Gtk.ListItem, numeric: bool) -> None:
        label = Gtk.Label(xalign=1.0 if numeric else 0.0)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        label.set_width_chars(1)
        list_item.set_child(label)

    def _bind_cell(self, list_item: Gtk.ListItem, prop: str) -> None:
        item = list_item.get_item()
        label = list_item.get_child()
        old = getattr(list_item, "_binding", None)
        if old is not None:
            old.unbind()
        list_item._binding = item.bind_property(
            prop, label, "label", GObject.BindingFlags.SYNC_CREATE
        )
        label.set_tooltip_text(getattr(item, "path", ""))

    def _unbind_cell(self, _factory: Gtk.SignalListItemFactory,
                     list_item: Gtk.ListItem) -> None:
        binding = getattr(list_item, "_binding", None)
        if binding is not None:
            binding.unbind()
            list_item._binding = None

    def _sort_items(self, a: ModelItem, b: ModelItem, prop: str = "name") -> int:
        va = a.get_property(prop)
        vb = b.get_property(prop)
        if isinstance(va, str):
            va = va.casefold()
            vb = vb.casefold()
        return (va > vb) - (va < vb)

    def _match_item(self, item: ModelItem, _data: Any = None) -> bool:
        text = self.filter.get_text().strip().casefold()
        if not text:
            return True
        hay = " ".join((
            item.name, item.quant, item.size_text, item.ctx_text, item.vram_text,
        )).casefold()
        return text in hay

    def _on_filter(self, *_: Any) -> None:
        self.custom_filter.changed(Gtk.FilterChange.DIFFERENT)

    def set_models(self, models: list[core.ModelRef], last_model: str = "") -> None:
        self._models = models
        self._last_model = last_model
        self.items.remove_all()
        for model in models:
            self.items.append(ModelItem(model, last_model))
        self.list_stack.set_visible_child_name("list" if models else "empty")
        if models:
            self.selection.set_selected(0)

    def load_row_metadata(self, index: int) -> None:
        item = self.items.get_item(index)
        if item is None or item.quant:
            return
        model = item.model
        info = core.read_gguf_info(model.path)
        model._info = info
        ctx = info.context_length or 0
        size_bytes = model.total_size_bytes or info.size_bytes
        est = core.estimate_vram_mib(size_bytes, info.context_length, info.block_count)
        item.quant = info.quant
        item.size_text = model.total_size_human if model.is_split else info.size_human
        item.ctx_text = str(ctx) if ctx else "-"
        item.vram_text = f"{est / 1024.0:.1f} GiB"
        item.size_value = float(size_bytes)
        item.ctx_value = float(ctx)
        item.vram_value = float(est)
        if self._selected_model is model:
            self._show_details(model)

    def show_empty(self, models_dir: str) -> None:
        self.empty_page.set_description(
            f"No .gguf files found under:\n{models_dir}\n\nSet models_dir in the Settings tab."
        )
        self.list_stack.set_visible_child_name("empty")
        self.detail_buf.set_text("")
        self._selected_model = None
        self._set_actions_sensitive(False)

    def _selected_model_by_path(self, path: str) -> core.ModelRef | None:
        for model in self._models:
            if str(model.path) == path:
                return model
        return None

    # -- selection -------------------------------------------------------

    def _on_select(self, selection: Gtk.SingleSelection, _pspec: Any) -> None:
        item = selection.get_selected_item()
        if item is None:
            self._selected_model = None
            self._set_actions_sensitive(False)
            return
        self._selected_model = item.model
        self._set_actions_sensitive(True)
        self._show_details(item.model)

    def _set_actions_sensitive(self, sensitive: bool) -> None:
        for btn in (self.load_btn, self.web_btn, self.cli_btn, self.copy_btn):
            btn.set_sensitive(sensitive)

    def _show_details(self, model: core.ModelRef) -> None:
        info = getattr(model, "_info", None)
        if info is None:
            self.detail_buf.set_text("Reading GGUF metadata...")
            return
        lines = [
            f"name        : {info.display_name}",
            f"path        : {model.path}",
            f"architecture: {info.architecture or '?'}",
            f"quant       : {info.quant}",
            f"size        : {info.size_human}",
        ]
        if model.is_split:
            lines.append(
                f"shards      : {model.shard_count} (total {model.total_size_human})"
            )
        lines += [
            f"max context : {info.context_length or '?'}",
            f"emb. length : {info.embedding_length or '?'}",
            f"blocks      : {info.block_count or '?'}",
            f"rope base   : {info.rope_freq_base or '?'}",
            f"rope scaling: {info.rope_scaling_type or '-'} "
            f"(factor {info.rope_scaling_factor or '-'}, orig ctx {info.original_context_length or '-'})",
            f"experts     : {info.expert_used_count or '-'}/{info.expert_count or '-'}",
            f"mmproj      : {model.mmproj or '-'}",
        ]
        if info.error:
            lines.append(f"error       : {info.error}")
        self.detail_buf.set_text("\n".join(lines))

    # -- actions ---------------------------------------------------------

    def _opts_from_form(self, mode: str) -> core.LaunchOptions:
        model = self._selected_model
        if model is None:
            raise ValueError("no model selected")
        # Reuse the tuned Server tab values (ncmoe, fa, ctk/ctv, ...) for this model
        opts = self.win.server_view._collect_opts(mode)
        if opts is not None:
            server_model = opts.model
            opts.model = model
            if opts.alias and opts.alias == server_model.stem:
                opts.alias = ""
            preset = core.model_preset(self.win.cfg, model.path)
            if preset:
                if server_model is not model and self.win.server_view._preset_keys:
                    return core.apply_preset_reset(opts, preset, self.win.cfg)
                return core.apply_preset(opts, preset)
            if server_model is not model and self.win.server_view._preset_keys:
                # the Server tab still holds another model's preset values
                return core.reset_preset_fields(opts, self.win.cfg)
            return opts
        return core.LaunchOptions(
            mode=mode,
            model=model,
            bin_dir=Path(self.win.cfg.get("bin_dir", "")).expanduser(),
            server_bin=str(self.win.cfg.get("server_bin", "llama-server")),
            cli_bin=str(self.win.cfg.get("cli_bin", "llama-completion")),
            host=str(self.win.cfg.get("default_host", "127.0.0.1")),
            port=int(self.win.cfg.get("default_port", 9898) or 9898),
            ngl=int(self.win.cfg.get("default_ngl", 99) or 99),
            ncmoe=int(self.win.cfg.get("default_ncmoe", 0) or 0),
            cpu_moe=bool(self.win.cfg.get("default_cpu_moe", False)),
            ctx=int(self.win.cfg.get("default_ctx", 0) or 0),
            flash_attn=str(self.win.cfg.get("default_flash_attn") or "auto"),
            ctk=str(self.win.cfg.get("default_ctk") or ""),
            ctv=str(self.win.cfg.get("default_ctv") or ""),
            mtp=bool(self.win.cfg.get("default_mtp", False)),
            mtp_n_max=int(self.win.cfg.get("default_mtp_n_max", 2) or 2),
            moe_cache_mib=int(self.win.cfg.get("default_moe_cache_mib", 0) or 0),
            moe_cache_cpu_share=float(self.win.cfg.get("default_moe_cache_cpu_share", 0.0) or 0.0),
            load_mode=str(self.win.cfg.get("default_load_mode") or ""),
            alias=str(self.win.cfg.get("alias", "")),
            api_key=str(self.win.cfg.get("api_key", "")),
            use_mmproj=not bool(self.win.cfg.get("skip_mmproj", False)),
            extra_args=core.extra_args_for_mode(self.win.cfg, mode),
        )

    def _on_launch_web(self, *_: Any) -> None:
        try:
            opts = self._opts_from_form("web")
        except ValueError:
            self.win._warn("Select a model first.")
            return
        self.win.server_view.apply_options(opts)
        self.win.show_page("server")
        self.win.start_server(opts)

    def _on_launch_cli(self, *_: Any) -> None:
        try:
            opts = self._opts_from_form("cli")
        except ValueError:
            self.win._warn("Select a model first.")
            return
        self.win.show_page("server")
        self.win.run_cli(opts)

    def _on_load_into_server(self, *_: Any) -> None:
        model = self._selected_model
        if model is None:
            self.win._warn("Select a model first.")
            return
        self.win.server_view.select_model_path(str(model.path))
        self.win.show_page("server")

    def _on_copy_path(self, *_: Any) -> None:
        model = self._selected_model
        if model is None:
            return
        cb = self.get_clipboard()
        if cb is not None:
            cb.set(str(model.path))
        self.win.toast("Model path copied")


# --------------------------------------------------------------------------
# server tab
# --------------------------------------------------------------------------

class ServerView(Gtk.Box):
    def __init__(self, win: MainWindow) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.win = win
        self._probe_source: int | None = None
        self._preset_keys: set[str] = set()
        self._paths: list[str] = []
        self._url = ""
        self._loading_models = False

        prefs = Adw.PreferencesPage()
        prefs.set_vexpand(True)

        model_group = Adw.PreferencesGroup(title="Model")
        self.model_row = DropdownRow(title="Model")
        self.model_row.connect("notify::selected", self._on_model_changed)
        model_group.add(self.model_row)

        self.mode_row = DropdownRow(title="Mode")
        _set_combo_values(self.mode_row, ["server", "cli"], "server")
        self.mode_row.connect("notify::selected", lambda *_: self._update_preview())
        model_group.add(self.mode_row)
        prefs.add(model_group)

        memory_group = Adw.PreferencesGroup(title="Memory")
        self.ngl = _spin_row("GPU layers (-ngl)", 0, 999, 1, "0 = CPU only")
        self.ncmoe = _spin_row("MoE layers on CPU (-ncmoe)", 0, 999, 1, "0 = experts on GPU")
        self.cpu_moe = _switch_row("All MoE experts on CPU (--cpu-moe)")
        self.ctx = _spin_row("Context (-c)", 0, 10_000_000, 512, "0 = model default")
        self.ubatch = _spin_row(
            "Micro-batch (-ub)", 0, 8192, 32,
            "0 = default (512); lower it to reduce VRAM use",
        )
        for row in (self.ngl, self.ncmoe, self.cpu_moe, self.ctx, self.ubatch):
            memory_group.add(row)
        prefs.add(memory_group)

        attn_group = Adw.PreferencesGroup(title="Attention and KV cache")
        self.flash_attn = DropdownRow(title="Flash attention (-fa)")
        _set_combo_values(self.flash_attn, ["auto", "on", "off"], "auto")
        attn_group.add(self.flash_attn)

        self.ctk = _entry_row("KV cache type K (-ctk)", "empty = default")
        _add_suggestion_menu(self.ctk, ["", "f16", "bf16", "q8_0", "q4_0"])
        attn_group.add(self.ctk)

        self.ctv = _entry_row("KV cache type V (-ctv)", "empty = default")
        _add_suggestion_menu(self.ctv, ["", "f16", "bf16", "q8_0", "q4_0"])
        attn_group.add(self.ctv)
        prefs.add(attn_group)

        network_group = Adw.PreferencesGroup(title="Network")
        self.host = _entry_row("Host")
        network_group.add(self.host)
        self.port = _spin_row("Port", 1, 65535, 1)
        network_group.add(self.port)
        self.alias = _entry_row("API alias (-a)")
        network_group.add(self.alias)

        key_row = Adw.ActionRow(title="API key")
        self.api_key = Gtk.PasswordEntry()
        self.api_key.set_show_peek_icon(True)
        self.api_key.set_property("placeholder-text", "optional")
        self.api_key.set_width_chars(18)
        key_row.add_suffix(self.api_key)
        network_group.add(key_row)
        prefs.add(network_group)

        advanced_group = Adw.PreferencesGroup(title="Advanced")
        self.mmproj = _switch_row("Attach sibling mmproj")
        advanced_group.add(self.mmproj)

        self.mtp = _switch_row(
            "MTP draft (--spec-type draft-mtp)",
            "Use the model's built-in MTP head as draft model (faster, same output)",
        )
        advanced_group.add(self.mtp)

        self.mtp_n_max = _spin_row("MTP draft tokens (-spec-draft-n-max)", 1, 8, 1, "2 works well")
        advanced_group.add(self.mtp_n_max)

        self.moe_cache_mib = _spin_row(
            "MoE expert cache (-moe-cache-mib)", 0, 200_000, 256,
            "VRAM cache for CPU-resident experts; 0 = off. Lower it if the server runs out of VRAM",
        )
        advanced_group.add(self.moe_cache_mib)

        self.moe_cache_cpu_share = _spin_row(
            "Cache CPU share (-moe-cache-cpu-share)", 0.0, 1.0, 0.05,
            "share of cache misses computed on the CPU; 0 is usually fastest with pinned experts",
            digits=2,
        )
        advanced_group.add(self.moe_cache_cpu_share)

        self.load_mode = DropdownRow(title="Load mode (--load-mode)")
        self.load_mode.set_tooltip_text(
            "none/mlock keep host experts pinned, which the in-graph MoE cache needs"
        )
        _set_combo_values(self.load_mode, ["default", "none", "mmap", "mlock", "dio"], "default")
        advanced_group.add(self.load_mode)

        self.extra = _entry_row(
            "Extra args",
            "extra args, space separated (appended after extra_server_args/extra_cli_args)",
        )
        advanced_group.add(self.extra)
        prefs.add(advanced_group)

        command_group = Adw.PreferencesGroup(title="Command")
        command_row = Adw.PreferencesRow()
        self.cmd_preview = Gtk.Label(xalign=0.0)
        self.cmd_preview.set_wrap(True)
        self.cmd_preview.set_selectable(True)
        self.cmd_preview.add_css_class("lm-mono")
        self.cmd_preview.add_css_class("dim-label")
        self.cmd_preview.set_margin_start(6)
        self.cmd_preview.set_margin_end(6)
        self.cmd_preview.set_margin_top(6)
        self.cmd_preview.set_margin_bottom(6)
        command_row.set_child(self.cmd_preview)
        command_group.add(command_row)
        prefs.add(command_group)

        self.recent_group = Adw.PreferencesGroup(title="Recent")
        self.recent_group.set_description("Last launches")
        prefs.add(self.recent_group)

        sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        sidebar_title = Gtk.Label(label="Launch options", xalign=0.0)
        sidebar_title.add_css_class("title-4")
        sidebar_title.set_margin_start(18)
        sidebar_title.set_margin_end(18)
        sidebar_title.set_margin_top(12)
        sidebar_title.set_margin_bottom(2)
        sidebar.append(sidebar_title)
        sidebar.append(prefs)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        buttons.set_margin_start(12)
        buttons.set_margin_end(12)
        buttons.set_margin_top(6)
        buttons.set_margin_bottom(10)
        self.start_btn = Gtk.Button(label="Start")
        self.start_btn.add_css_class("suggested-action")
        self.start_btn.set_hexpand(True)
        self.start_btn.connect("clicked", self._on_start)
        buttons.append(self.start_btn)
        self.start_cli_btn = Gtk.Button(label="Start CLI")
        self.start_cli_btn.set_hexpand(True)
        self.start_cli_btn.connect("clicked", self._on_start_cli)
        buttons.append(self.start_cli_btn)
        sidebar.append(buttons)

        strip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        strip.set_margin_start(10)
        strip.set_margin_end(10)
        strip.set_margin_top(8)
        strip.set_margin_bottom(2)
        self.sidebar_toggle = Gtk.ToggleButton(label="Options")
        self.sidebar_toggle.add_css_class("flat")
        self.sidebar_toggle.set_tooltip_text("Show launch options")
        self.sidebar_toggle.set_visible(False)
        strip.append(self.sidebar_toggle)

        self.status_spinner = Gtk.Spinner()
        strip.append(self.status_spinner)

        self.status_text = Gtk.Label(label="Idle. Press Start to launch llama-server.", xalign=0.0)
        self.status_text.set_ellipsize(Pango.EllipsizeMode.END)
        self.status_text.set_max_width_chars(60)
        self.status_text.set_hexpand(True)
        self.status_text.set_tooltip_text("Idle. Press Start to launch llama-server.")
        strip.append(self.status_text)

        self.open_btn = Gtk.Button(label="Open web UI")
        self.open_btn.set_sensitive(False)
        self.open_btn.connect("clicked", self._on_open_clicked)
        strip.append(self.open_btn)

        self.log = LogView("Server log")
        self.log.set_vexpand(True)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        content.append(strip)
        content.append(self.log)

        self.split = Adw.OverlaySplitView(sidebar=sidebar, content=content)
        self.split.set_sidebar_position(Gtk.PackType.START)
        self.split.set_show_sidebar(True)
        self.split.set_min_sidebar_width(340)
        self.split.set_max_sidebar_width(460)
        self.split.set_vexpand(True)
        self.sidebar_toggle.bind_property(
            "active", self.split, "show-sidebar",
            GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE,
        )
        self.append(self.split)

        self._connect_preview_signals()
        self.set_running(False, "")
        self.seed_defaults()

    def _connect_preview_signals(self) -> None:
        for row in (self.ngl, self.ncmoe, self.ctx, self.ubatch, self.port,
                    self.mtp_n_max, self.moe_cache_mib, self.moe_cache_cpu_share):
            row.connect("notify::value", lambda *_: self._update_preview())
        for row in (self.host, self.alias, self.ctk, self.ctv, self.extra):
            row.connect("changed", lambda *_: self._update_preview())
        for row in (self.cpu_moe, self.mmproj, self.mtp):
            row.connect("notify::active", self._on_moe_toggled)
        for row in (self.flash_attn, self.load_mode):
            row.connect("notify::selected", lambda *_: self._update_preview())
        self.api_key.connect("changed", lambda *_: self._update_preview())

    def seed_defaults(self) -> None:
        cfg = self.win.cfg
        self.ngl.set_value(int(cfg.get("default_ngl", 99) or 99))
        self.ncmoe.set_value(int(cfg.get("default_ncmoe", 0) or 0))
        self.cpu_moe.set_active(bool(cfg.get("default_cpu_moe", False)))
        self.ctx.set_value(int(cfg.get("default_ctx", 0) or 0))
        self.ubatch.set_value(int(cfg.get("default_ubatch", 0) or 0))
        _set_combo_values(self.flash_attn, ["auto", "on", "off"],
                          str(cfg.get("default_flash_attn") or "auto"))
        self.ctk.set_text(str(cfg.get("default_ctk") or ""))
        self.ctv.set_text(str(cfg.get("default_ctv") or ""))
        self.mtp.set_active(bool(cfg.get("default_mtp", False)))
        self.mtp_n_max.set_value(int(cfg.get("default_mtp_n_max", 2) or 2))
        self.moe_cache_mib.set_value(int(cfg.get("default_moe_cache_mib", 0) or 0))
        self.moe_cache_cpu_share.set_value(float(cfg.get("default_moe_cache_cpu_share", 0.0) or 0.0))
        _set_combo_values(self.load_mode, ["default", "none", "mmap", "mlock", "dio"],
                          str(cfg.get("default_load_mode") or "default") or "default")
        self.host.set_text(str(cfg.get("default_host", "127.0.0.1")))
        self.port.set_value(int(cfg.get("default_port", 9898) or 9898))
        self.alias.set_text(str(cfg.get("alias", "")))
        self.api_key.set_text(str(cfg.get("api_key", "") or ""))
        self.mmproj.set_active(not bool(cfg.get("skip_mmproj", False)))
        self._update_preview()

    # -- model chooser ---------------------------------------------------

    def set_models(self, models: list[core.ModelRef], last_model: str = "") -> None:
        self._loading_models = True
        try:
            self._paths = [str(m.path) for m in models]
            names = [m.name for m in models]
            self.model_row.set_values(names)
            if models:
                index = self._paths.index(last_model) if last_model in self._paths else 0
                self.model_row.set_selected(index)
        finally:
            self._loading_models = False
        if models:
            self._on_model_changed()

    def select_model_path(self, path: str) -> None:
        for i, candidate in enumerate(self._paths):
            if candidate == path:
                self.model_row.set_selected(i)
                return

    def _on_moe_toggled(self, row: Adw.SwitchRow, _pspec: Any) -> None:
        if row is self.mmproj or row is self.mtp:
            model = self._current_model()
            info = getattr(model, "_info", None) if model else None
            if model is not None:
                self._suggest_ncmoe(model, info)
        self._update_preview()

    def _on_model_changed(self, *_: Any) -> None:
        if self._loading_models:
            return
        model = self._current_model()
        if model is None:
            return
        info = getattr(model, "_info", None)
        if not self.alias.get_text().strip():
            self.alias.set_tooltip_text(f"default: {model.path.stem}")
        if info and info.context_length:
            self.ctx.set_tooltip_text(f"model max context = {info.context_length}")
        self._apply_model_preset(model)
        self._suggest_ncmoe(model, info)
        self._update_preview()

    def _apply_model_preset(self, model: core.ModelRef) -> None:
        """Apply the model_presets entry (ncmoe, cache, load mode, ctx, MTP, ...) for this model."""
        preset = core.model_preset(self.win.cfg, model.path)
        if not preset:
            if self._preset_keys:
                # switching away from a preset model: drop the values it set
                self._reset_preset_fields()
            return
        self._preset_keys = set(preset)
        current = self._collect_opts("web")
        if current is None:
            return
        self.apply_options(core.apply_preset_reset(current, preset, self.win.cfg))

    def _reset_preset_fields(self) -> None:
        cfg = self.win.cfg
        self._preset_keys = set()
        self.ngl.set_value(int(cfg.get("default_ngl", 99) or 99))
        self.ncmoe.set_value(int(cfg.get("default_ncmoe", 0) or 0))
        self.cpu_moe.set_active(bool(cfg.get("default_cpu_moe", False)))
        self.ctx.set_value(int(cfg.get("default_ctx", 0) or 0))
        self.ubatch.set_value(int(cfg.get("default_ubatch", 0) or 0))
        _set_combo_values(self.flash_attn, ["auto", "on", "off"],
                          str(cfg.get("default_flash_attn") or "auto"))
        self.ctk.set_text(str(cfg.get("default_ctk") or ""))
        self.ctv.set_text(str(cfg.get("default_ctv") or ""))
        self.mtp.set_active(bool(cfg.get("default_mtp", False)))
        self.mtp_n_max.set_value(int(cfg.get("default_mtp_n_max", 2) or 2))
        self.moe_cache_mib.set_value(int(cfg.get("default_moe_cache_mib", 0) or 0))
        self.moe_cache_cpu_share.set_value(float(cfg.get("default_moe_cache_cpu_share", 0.0) or 0.0))
        _set_combo_values(self.load_mode, ["default", "none", "mmap", "mlock", "dio"],
                          str(cfg.get("default_load_mode") or "default") or "default")

    def _suggest_ncmoe(self, model: core.ModelRef, info: core.ModelInfo | None) -> None:
        """Prefill -ncmoe when the MoE model cannot fully fit in free VRAM."""
        if info is None:
            info = getattr(model, "_info", None)
        if info is None:
            # Header read is cheap; the lazy scan may not have reached this model yet
            info = core.read_gguf_info(model.path)
            model._info = info  # type: ignore[attr-defined]
        self.mtp.set_sensitive(bool(info.nextn_layers))
        if not info.expert_count:
            return
        free = core.vram_free_mib()
        if free <= 0:
            return
        n = core.suggest_ncmoe(
            model.total_size_bytes or info.size_bytes,
            info.block_count,
            free,
            extra_mib=self._extra_vram_mib(),
        )
        if n <= 0:
            return
        self.ncmoe.set_tooltip_text(f"suggested -ncmoe {n} for {free} MiB free VRAM")
        if int(self.ncmoe.get_value()) == 0:
            self.ncmoe.set_value(n)

    def _extra_vram_mib(self) -> float:
        """VRAM the attached mmproj and the MTP draft context need."""
        extra = 0.0
        model = self._current_model()
        if model is not None and model.mmproj and self.mmproj.get_active():
            try:
                extra += model.mmproj.stat().st_size / (1024.0 * 1024.0)
            except OSError:
                pass
        if self.mtp.get_active() and self.mtp.get_sensitive():
            extra += 300.0
        return extra

    def _current_model(self) -> core.ModelRef | None:
        active = self.model_row.get_selected()
        if active < 0 or active >= len(self._paths):
            return None
        return self.win.models_view._selected_model_by_path(self._paths[active])

    # -- options ---------------------------------------------------------

    def apply_options(self, opts: core.LaunchOptions) -> None:
        self.select_model_path(str(opts.model.path))
        self.mode_row.set_selected(0 if opts.mode == "web" else 1)
        self.ngl.set_value(opts.ngl)
        self.ncmoe.set_value(opts.ncmoe)
        self.cpu_moe.set_active(opts.cpu_moe)
        self.mtp.set_active(opts.mtp)
        self.ubatch.set_value(opts.ubatch)
        self.mtp_n_max.set_value(opts.mtp_n_max)
        self.moe_cache_mib.set_value(opts.moe_cache_mib)
        self.moe_cache_cpu_share.set_value(opts.moe_cache_cpu_share)
        _set_combo_values(self.load_mode, ["default", "none", "mmap", "mlock", "dio"],
                          opts.load_mode or "default")
        self.ctx.set_value(opts.ctx)
        _set_combo_values(self.flash_attn, ["auto", "on", "off"], opts.flash_attn or "auto")
        self.ctk.set_text(opts.ctk)
        self.ctv.set_text(opts.ctv)
        self.host.set_text(opts.host)
        self.port.set_value(opts.port)
        self.alias.set_text(opts.alias)
        self.api_key.set_text(opts.api_key or "")
        self.mmproj.set_active(opts.use_mmproj)
        self._update_preview()

    def _collect_opts(self, mode: str) -> core.LaunchOptions | None:
        model = self._current_model()
        if model is None:
            return None
        extra = core.extra_args_for_mode(self.win.cfg, mode) + self.extra.get_text().split()
        load_mode = _combo_values(self.load_mode)
        return core.LaunchOptions(
            mode=mode,
            model=model,
            bin_dir=Path(self.win.cfg.get("bin_dir", "")).expanduser(),
            server_bin=str(self.win.cfg.get("server_bin", "llama-server")),
            cli_bin=str(self.win.cfg.get("cli_bin", "llama-completion")),
            host=self.host.get_text().strip() or "127.0.0.1",
            port=int(self.port.get_value()),
            ngl=int(self.ngl.get_value()),
            ncmoe=int(self.ncmoe.get_value()),
            cpu_moe=self.cpu_moe.get_active(),
            ctx=int(self.ctx.get_value()),
            ubatch=int(self.ubatch.get_value()),
            flash_attn=_combo_values(self.flash_attn) or "auto",
            ctk=self.ctk.get_text().strip(),
            ctv=self.ctv.get_text().strip(),
            mtp=self.mtp.get_active() and self.mtp.get_sensitive(),
            mtp_n_max=int(self.mtp_n_max.get_value()),
            moe_cache_mib=int(self.moe_cache_mib.get_value()),
            moe_cache_cpu_share=round(float(self.moe_cache_cpu_share.get_value()), 2),
            load_mode="" if load_mode in ("", "default") else load_mode,
            alias=self.alias.get_text().strip(),
            api_key=self.api_key.get_text().strip(),
            use_mmproj=self.mmproj.get_active(),
            extra_args=[str(x) for x in extra],
        )

    def _update_preview(self) -> None:
        opts = self._collect_opts("web" if self.mode_row.get_selected() == 0 else "cli")
        if opts is None:
            self.cmd_preview.set_text("")
            return
        try:
            self.cmd_preview.set_text(core.command_to_shell(core.build_command(opts)))
        except Exception as exc:  # noqa: BLE001
            self.cmd_preview.set_text(f"(preview error: {exc})")

    # -- actions ---------------------------------------------------------

    def _on_start(self, *_: Any) -> None:
        opts = self._collect_opts("web")
        if opts is None:
            self.win._warn("No model selected.")
            return
        self.win.start_server(opts)

    def _on_start_cli(self, *_: Any) -> None:
        opts = self._collect_opts("cli")
        if opts is None:
            self.win._warn("No model selected.")
            return
        self.win.run_cli(opts)

    def _on_open_clicked(self, *_: Any) -> None:
        if self._url:
            self.win.open_url(self._url)

    # -- status ----------------------------------------------------------

    def set_running(self, running: bool, url: str) -> None:
        self.start_btn.set_sensitive(not running)
        if running:
            text = f"Starting server... {url}"
            self.status_spinner.start()
        elif url:
            text = f"Ready {url}"
            self.status_spinner.stop()
        else:
            text = "Idle. Press Start to launch llama-server."
            self.status_spinner.stop()
        self.status_text.set_text(text)
        self.status_text.set_tooltip_text(text)

    def start_health_probe(self, url: str, *, open_browser: bool) -> None:
        if self._probe_source is not None:
            GLib.source_remove(self._probe_source)
        self._opened = False
        self._url = url
        deadline = time.time() + 300

        def tick() -> bool:
            if time.time() > deadline:
                self._probe_source = None
                self.status_text.set_text("Timed out waiting for server")
                self.status_text.set_tooltip_text("Timed out waiting for server")
                self.status_spinner.stop()
                return False
            reachable, status = core.probe_health(url)
            if reachable and status == "ok":
                self._probe_source = None
                self.set_running(False, url)
                self.open_btn.set_sensitive(True)
                self.win.set_status("server ready", "lm-ok")
                self.log.line(f"server ready: {url}  (/v1 for OpenAI API)", "ok")
                if open_browser and not self._opened:
                    self._opened = True
                    self.win.open_url(url)
                return False
            label = "loading model..." if status in ("loading", "down") else status
            text = f"Starting server... {url} ({label})"
            self.status_text.set_text(text)
            self.status_text.set_tooltip_text(text)
            return True

        self._probe_source = GLib.timeout_add_seconds(1, tick)

    # -- recent history --------------------------------------------------

    def refresh_recent(self) -> None:
        for row in list(self.recent_group):
            self.recent_group.remove(row)
        seen: set[str] = set()
        for item in (self.win.app.hist.get("launches") or [])[:6]:
            path = item.get("model", "")
            if not path or path in seen:
                continue
            seen.add(path)
            name = Path(path).name
            row = Adw.ActionRow(title=name, subtitle=str(item.get("mode", "?")))
            row.set_activatable(True)
            row.set_tooltip_text(path)
            row.connect("activated", lambda _r, p=path: self._launch_recent(p))
            self.recent_group.add(row)
        if not seen:
            row = Adw.PreferencesRow()
            label = Gtk.Label(label="(no history yet)", xalign=0.0)
            label.add_css_class("dim-label")
            label.set_margin_start(12)
            row.set_child(label)
            self.recent_group.add(row)

    def _launch_recent(self, path: str) -> None:
        self.select_model_path(path)
        self._on_start()


# --------------------------------------------------------------------------
# build tab
# --------------------------------------------------------------------------

class BuildView(Gtk.Box):
    def __init__(self, win: MainWindow) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.win = win

        prefs = Adw.PreferencesPage()
        prefs.set_vexpand(True)

        repo_group = Adw.PreferencesGroup(title="Repository")
        self.git_row = Adw.ActionRow(title="Git")
        self.git_row.set_subtitle("?")
        repo_group.add(self.git_row)
        self.upstream = _entry_row("Upstream branch (default: master)")
        repo_group.add(self.upstream)
        self.target = _entry_row("Target branch (default: current)")
        repo_group.add(self.target)
        self.cuda_arch = _entry_row("CUDA arch (default: 120)")
        repo_group.add(self.cuda_arch)
        self.jobs = _spin_row("Jobs (-j)", 0, 256, 1, "0 = nproc")
        repo_group.add(self.jobs)
        self.build_dir = _entry_row("Build dir (default: build)")
        repo_group.add(self.build_dir)
        self.clean = _switch_row("--clean (full rebuild)")
        repo_group.add(self.clean)
        repo_group.set_description(
            "Uses local-manager/pull-merge-build.sh. Stop sends SIGTERM to the script and its children."
        )
        prefs.add(repo_group)

        sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        sidebar_title = Gtk.Label(label="Build options", xalign=0.0)
        sidebar_title.add_css_class("title-4")
        sidebar_title.set_margin_start(18)
        sidebar_title.set_margin_end(18)
        sidebar_title.set_margin_top(12)
        sidebar_title.set_margin_bottom(2)
        sidebar.append(sidebar_title)
        sidebar.append(prefs)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        buttons.set_margin_start(12)
        buttons.set_margin_end(12)
        buttons.set_margin_top(6)
        buttons.set_margin_bottom(10)
        self.build_btn = Gtk.Button(label="Pull, merge & build")
        self.build_btn.add_css_class("suggested-action")
        self.build_btn.set_hexpand(True)
        self.build_btn.connect("clicked", lambda *_: self.win.start_build())
        buttons.append(self.build_btn)
        open_term = Gtk.Button(label="Open in terminal")
        open_term.set_hexpand(True)
        open_term.connect("clicked", self._on_open_terminal)
        buttons.append(open_term)
        sidebar.append(buttons)

        strip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        strip.set_margin_start(10)
        strip.set_margin_end(10)
        strip.set_margin_top(8)
        strip.set_margin_bottom(2)
        self.sidebar_toggle = Gtk.ToggleButton(label="Options")
        self.sidebar_toggle.add_css_class("flat")
        self.sidebar_toggle.set_tooltip_text("Show build options")
        self.sidebar_toggle.set_visible(False)
        strip.append(self.sidebar_toggle)

        self.log = LogView("Build output")
        self.log.set_vexpand(True)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        content.append(strip)
        content.append(self.log)

        self.split = Adw.OverlaySplitView(sidebar=sidebar, content=content)
        self.split.set_sidebar_position(Gtk.PackType.START)
        self.split.set_show_sidebar(True)
        self.split.set_min_sidebar_width(340)
        self.split.set_max_sidebar_width(460)
        self.split.set_vexpand(True)
        self.sidebar_toggle.bind_property(
            "active", self.split, "show-sidebar",
            GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE,
        )
        self.append(self.split)

    def build_spec(self) -> dict[str, Any]:
        return {
            "clean": self.clean.get_active(),
            "upstream_branch": self.upstream.get_text().strip(),
            "target_branch": self.target.get_text().strip(),
            "cuda_arch": self.cuda_arch.get_text().strip(),
            "jobs": int(self.jobs.get_value()),
            "build_dir": self.build_dir.get_text().strip(),
        }

    def set_git_info(self, text: str) -> None:
        self.git_row.set_subtitle(f"repo: {text}")

    def set_running(self, running: bool) -> None:
        self.build_btn.set_sensitive(not running)

    def _on_open_terminal(self, *_: Any) -> None:
        term = core.find_terminal()
        if term is None:
            self.win._warn("No terminal emulator found.")
            return
        base = term[1]
        spec = self.build_spec()
        cmd, env = core.build_script_cmd(**spec)
        env_prefix = " ".join(f"{k}={v}" for k, v in env.items())
        script = f"cd {core.REPO_ROOT} && {env_prefix} {core.command_to_shell(cmd)}; exec bash"
        core.spawn_job(base + ["bash", "-lc", script], mode="term", label="build",
                       on_line=lambda _l: None, idle_scheduler=idle)


# --------------------------------------------------------------------------
# settings tab
# --------------------------------------------------------------------------

class SettingsView(Gtk.Box):
    def __init__(self, win: MainWindow) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.win = win

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        top.set_margin_start(18)
        top.set_margin_end(18)
        top.set_margin_top(12)
        top.set_margin_bottom(4)
        title = Gtk.Label(label="Settings", xalign=0.0)
        title.add_css_class("title-2")
        title.set_hexpand(True)
        top.append(title)

        self.reload_btn = Gtk.Button(label="Reload")
        self.reload_btn.set_tooltip_text("Reload from disk")
        self.reload_btn.connect("clicked", self._on_reload)
        top.append(self.reload_btn)

        self.save_btn = Gtk.Button(label="Save settings")
        self.save_btn.add_css_class("suggested-action")
        self.save_btn.connect("clicked", self._on_save)
        top.append(self.save_btn)
        self.append(top)

        self.status = Gtk.Label(xalign=0.0)
        self.status.add_css_class("dim-label")
        self.status.set_ellipsize(Pango.EllipsizeMode.END)
        self.status.set_max_width_chars(60)
        self.status.set_margin_start(18)
        self.status.set_margin_end(18)
        self.status.set_margin_bottom(4)
        self.append(self.status)

        prefs = Adw.PreferencesPage()
        prefs.set_vexpand(True)

        paths = Adw.PreferencesGroup(title="Paths")
        self.models_dir = self._browse_row("models_dir")
        paths.add(self.models_dir)
        self.bin_dir = self._browse_row("bin_dir")
        paths.add(self.bin_dir)
        prefs.add(paths)

        defaults = Adw.PreferencesGroup(title="Server defaults")
        self.default_host = _entry_row("default_host")
        defaults.add(self.default_host)
        self.default_port = _spin_row("default_port", 1, 65535, 1)
        defaults.add(self.default_port)
        self.default_ngl = _spin_row("default_ngl", 0, 999, 1)
        defaults.add(self.default_ngl)
        self.default_ctx = _spin_row("default_ctx", 0, 10_000_000, 512)
        defaults.add(self.default_ctx)
        self.default_ubatch = _spin_row("default_ubatch", 0, 8192, 32)
        defaults.add(self.default_ubatch)
        self.default_ncmoe = _spin_row("default_ncmoe", 0, 999, 1)
        defaults.add(self.default_ncmoe)
        self.default_cpu_moe = _switch_row("default_cpu_moe")
        defaults.add(self.default_cpu_moe)
        prefs.add(defaults)

        attention = Adw.PreferencesGroup(title="Attention and MTP")
        self.default_flash_attn = DropdownRow(title="default_flash_attn")
        _set_combo_values(self.default_flash_attn, ["auto", "on", "off"], "auto")
        attention.add(self.default_flash_attn)
        self.default_ctk = _entry_row("default_ctk")
        _add_suggestion_menu(self.default_ctk, ["", "f16", "bf16", "q8_0", "q4_0"])
        attention.add(self.default_ctk)
        self.default_ctv = _entry_row("default_ctv")
        _add_suggestion_menu(self.default_ctv, ["", "f16", "bf16", "q8_0", "q4_0"])
        attention.add(self.default_ctv)
        self.default_mtp = _switch_row("default_mtp")
        attention.add(self.default_mtp)
        self.default_mtp_n_max = _spin_row("default_mtp_n_max", 1, 8, 1)
        attention.add(self.default_mtp_n_max)
        prefs.add(attention)

        cache = Adw.PreferencesGroup(title="MoE cache")
        self.default_moe_cache_mib = _spin_row("default_moe_cache_mib", 0, 200_000, 256)
        cache.add(self.default_moe_cache_mib)
        self.default_moe_cache_cpu_share = _spin_row(
            "default_moe_cache_cpu_share", 0.0, 1.0, 0.05, digits=2
        )
        cache.add(self.default_moe_cache_cpu_share)
        self.default_load_mode = DropdownRow(title="default_load_mode")
        _set_combo_values(self.default_load_mode, ["", "none", "mmap", "mlock", "dio"], "")
        cache.add(self.default_load_mode)
        prefs.add(cache)

        behavior = Adw.PreferencesGroup(title="Behavior")
        self.open_browser = _switch_row("Open browser when server is ready")
        behavior.add(self.open_browser)
        self.skip_mmproj = _switch_row("skip_mmproj")
        behavior.add(self.skip_mmproj)
        prefs.add(behavior)

        extras = Adw.PreferencesGroup(title="Extra arguments")
        self.extra_server = _entry_row("extra_server_args")
        extras.add(self.extra_server)
        self.extra_cli = _entry_row("extra_cli_args")
        extras.add(self.extra_cli)
        prefs.add(extras)

        presets = Adw.PreferencesGroup(title="Presets")
        self.presets_row = Adw.ActionRow(title="model_presets")
        self.presets_row.set_subtitle_selectable(True)
        presets.add(self.presets_row)
        prefs.add(presets)

        about = Adw.PreferencesGroup(title="About")
        self.config_row = Adw.ActionRow(title="Config file")
        self.config_row.set_subtitle_selectable(True)
        about.add(self.config_row)
        self.repo_row = Adw.ActionRow(title="Repository")
        self.repo_row.set_subtitle_selectable(True)
        about.add(self.repo_row)
        self.script_row = Adw.ActionRow(title="Build script")
        self.script_row.set_subtitle_selectable(True)
        about.add(self.script_row)
        prefs.add(about)

        self.append(prefs)

        self.config_row.set_subtitle(str(win.app.cfg_path))
        self.repo_row.set_subtitle(str(core.REPO_ROOT))
        self.script_row.set_subtitle(str(core.BUILD_SCRIPT))
        self._populate(win.cfg)

    def _browse_row(self, title: str) -> Adw.EntryRow:
        row = Adw.EntryRow(title=title)
        btn = Gtk.Button(icon_name="folder-open-symbolic")
        btn.add_css_class("flat")
        btn.set_tooltip_text("Select folder")
        btn.connect("clicked", lambda *_: self._choose_folder(row))
        row.add_suffix(btn)
        return row

    def _choose_folder(self, row: Adw.EntryRow) -> None:
        dialog = Gtk.FileDialog()
        dialog.set_title("Select folder")
        current = row.get_text().strip()
        if current and Path(current).is_dir():
            dialog.set_initial_folder(Gio.File.new_for_path(current))

        def done(source: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
            try:
                folder = source.select_folder_finish(result)
            except GLib.Error:
                return
            if folder is not None:
                row.set_text(folder.get_path() or "")

        dialog.select_folder(self.win, None, done)

    def _populate(self, cfg: dict[str, Any]) -> None:
        self.models_dir.set_text(str(cfg.get("models_dir", "")))
        self.bin_dir.set_text(str(cfg.get("bin_dir", "")))
        self.default_host.set_text(str(cfg.get("default_host", "127.0.0.1")))
        self.default_port.set_value(int(cfg.get("default_port", 9898) or 9898))
        self.default_ngl.set_value(int(cfg.get("default_ngl", 99) or 99))
        self.default_ctx.set_value(int(cfg.get("default_ctx", 0) or 0))
        self.default_ubatch.set_value(int(cfg.get("default_ubatch", 0) or 0))
        self.default_ncmoe.set_value(int(cfg.get("default_ncmoe", 0) or 0))
        self.default_cpu_moe.set_active(bool(cfg.get("default_cpu_moe", False)))
        _set_combo_values(self.default_flash_attn, ["auto", "on", "off"],
                          str(cfg.get("default_flash_attn") or "auto"))
        self.default_ctk.set_text(str(cfg.get("default_ctk") or ""))
        self.default_ctv.set_text(str(cfg.get("default_ctv") or ""))
        self.default_mtp.set_active(bool(cfg.get("default_mtp", False)))
        self.default_mtp_n_max.set_value(int(cfg.get("default_mtp_n_max", 2) or 2))
        self.default_moe_cache_mib.set_value(int(cfg.get("default_moe_cache_mib", 0) or 0))
        self.default_moe_cache_cpu_share.set_value(
            float(cfg.get("default_moe_cache_cpu_share", 0.0) or 0.0)
        )
        _set_combo_values(self.default_load_mode, ["", "none", "mmap", "mlock", "dio"],
                          str(cfg.get("default_load_mode") or ""))
        self.open_browser.set_active(bool(cfg.get("open_browser", True)))
        self.skip_mmproj.set_active(bool(cfg.get("skip_mmproj", False)))
        self.extra_server.set_text(" ".join(str(x) for x in (cfg.get("extra_server_args") or [])))
        self.extra_cli.set_text(" ".join(str(x) for x in (cfg.get("extra_cli_args") or [])))
        presets = cfg.get("model_presets") or {}
        names = ", ".join(sorted(presets)) if isinstance(presets, dict) else ""
        self.presets_row.set_subtitle(names or "(none)")

    def _on_save(self, *_: Any) -> None:
        cfg = dict(self.win.app.cfg)
        cfg.update({
            "models_dir": self.models_dir.get_text().strip(),
            "bin_dir": self.bin_dir.get_text().strip(),
            "default_host": self.default_host.get_text().strip() or "127.0.0.1",
            "default_port": int(self.default_port.get_value()),
            "default_ngl": int(self.default_ngl.get_value()),
            "default_ncmoe": int(self.default_ncmoe.get_value()),
            "default_cpu_moe": self.default_cpu_moe.get_active(),
            "default_flash_attn": _combo_values(self.default_flash_attn) or "auto",
            "default_ctk": self.default_ctk.get_text().strip(),
            "default_ctv": self.default_ctv.get_text().strip(),
            "default_mtp": self.default_mtp.get_active(),
            "default_mtp_n_max": int(self.default_mtp_n_max.get_value()),
            "default_moe_cache_mib": int(self.default_moe_cache_mib.get_value()),
            "default_moe_cache_cpu_share": round(
                float(self.default_moe_cache_cpu_share.get_value()), 2
            ),
            "default_load_mode": _combo_values(self.default_load_mode),
            "default_ctx": int(self.default_ctx.get_value()),
            "default_ubatch": int(self.default_ubatch.get_value()),
            "open_browser": self.open_browser.get_active(),
            "skip_mmproj": self.skip_mmproj.get_active(),
            "extra_server_args": self.extra_server.get_text().split(),
            "extra_cli_args": self.extra_cli.get_text().split(),
        })
        self.win.app.cfg = cfg
        self.win.cfg = cfg
        try:
            path = core.save_config(cfg, self.win.app.cfg_path)
        except OSError as exc:
            self.status.set_text(f"save failed: {exc}")
            self.status.set_tooltip_text(self.status.get_text())
            return
        self.status.set_text(f"saved -> {path}")
        self.status.set_tooltip_text(self.status.get_text())
        self.win.set_status("settings saved", "lm-ok")
        self.win.toast("Settings saved")
        self.win.server_view._update_preview()
        self.win.refresh_models()

    def _on_reload(self, *_: Any) -> None:
        cfg, path = core.load_config(self.win.app.cfg_path)
        self.win.app.cfg = cfg
        self.win.cfg = cfg
        self._populate(cfg)
        self.status.set_text(f"reloaded from {path}")
        self.status.set_tooltip_text(self.status.get_text())
        self.win.toast("Settings reloaded")
        self.win.server_view._update_preview()
        self.win.refresh_models()


def run(config_path: Path | None = None) -> int:
    app = LocalManagerApp(config_path=config_path)
    return app.run(None)
