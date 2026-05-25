"""Driftwatch TUI — entry point.

Interaction model
-----------------
Three input styles share the same underlying command/action registry:

  1. Single key bindings  — per-screen BINDINGS (r, a, s, d, …)
  2. Emacs chord prefixes — C-x C-w, C-c C-r, … via ChordRecognizer
  3. Colon commands       — ':' focuses the CommandBar at screen bottom

Global keys (available on every screen):
  :        Focus the command bar
  M-x      Focus the command bar (Emacs-style)
  C-g      Cancel pending chord / dismiss command bar
  ?        Open help screen
  q        Quit
"""

from __future__ import annotations

import asyncio

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.events import Key

from .. import CONFIG_PATH
from ..config import Config
from .api_client import APIClient
from .chords import ChordRecognizer, DEFAULT_CHORD_MAP, Match, Pending, Invalid
from .commands import REGISTRY
from .commands.palette_provider import DriftwatchCommandProvider
from .screens.dashboard import DashboardScreen
from .screens.help import HelpScreen
from .screens.watch_edit import WatchEditScreen
from .screens.project_excludes import ProjectExcludesScreen
from .screens.settings import SettingsScreen
from .screens.secrets import SecretsScreen
from .screens.service import ServiceScreen
from .theme import apply as apply_theme, cycle_theme, save_tui, BUILTIN_THEMES
from .state import AppState
from .widgets.command_bar import CommandBar


class DriftwatchTUI(App[None]):
    """Driftwatch interactive terminal dashboard."""

    TITLE = "Driftwatch"
    SUB_TITLE = "plan-then-apply sync"

    COMMANDS = {DriftwatchCommandProvider}

    BINDINGS = [
        Binding("q", "quit", "Quit", show=True),
        Binding("question_mark", "help", "Help", show=True),
        Binding("f1", "help", "Help", show=False),
        Binding("2", "goto_settings", "Settings", show=False),
        Binding("4", "goto_service", "Service", show=False),
    ]

    # ------------------------------------------------------------------
    # Init
    # ------------------------------------------------------------------

    def __init__(self, host: str | None = None, port: int | None = None) -> None:
        super().__init__()
        cfg = None
        try:
            cfg = Config.load(CONFIG_PATH)
            base = f"http://{cfg.globals.api_host}:{cfg.globals.api_port}"
            headers: dict[str, str] = (
                {"Authorization": f"Bearer {cfg.globals.api_token}"}
                if cfg.globals.api_token
                else {}
            )
        except Exception:
            base = f"http://{host or '127.0.0.1'}:{port or 7733}"
            headers = {}

        self._state = AppState(base_url=base, headers=headers, config=cfg)
        self._tui_cfg = cfg.globals.tui if cfg else None
        self._client = APIClient(base_url=base, headers=headers)

        # Chord recognizer with default map (override from [tui.chords] in future step)
        self._chords = ChordRecognizer(DEFAULT_CHORD_MAP)

        # CommandBar instance (mounted once, shown/hidden)
        self._cmd_bar: CommandBar | None = None
        self._cmd_bar_visible = False

    # ------------------------------------------------------------------
    # Compose / mount
    # ------------------------------------------------------------------

    def on_mount(self) -> None:
        if self._tui_cfg:
            apply_theme(self, self._tui_cfg)
        self.push_screen(DashboardScreen(self._state, self._client))

    async def on_unmount(self) -> None:
        await self._client.aclose()

    # ------------------------------------------------------------------
    # Global key routing — chords + ':' command bar
    # ------------------------------------------------------------------

    async def on_key(self, event: Key) -> None:
        key = event.key

        # Let InputWidgets handle their own keys uninterrupted.
        focused = self.focused
        if focused is not None and focused.__class__.__name__ in ("Input", "TextArea"):
            return

        # C-g / Escape always cancels pending chord or command bar.
        if key in ("ctrl+g", "escape"):
            if self._chords.is_pending:
                self._chords.cancel()
                self._update_chord_status("")
                event.prevent_default()
                return
            if self._cmd_bar_visible:
                self._hide_command_bar()
                event.prevent_default()
                return
            return

        # ':' or 'M-x' → focus command bar
        if key in ("colon", "meta+x"):
            self._show_command_bar()
            event.prevent_default()
            return

        # Feed to chord recognizer first
        result = self._chords.feed(key)

        if isinstance(result, Pending):
            self._update_chord_status(result.prefix)
            event.prevent_default()
            return

        if isinstance(result, Match):
            self._update_chord_status("")
            event.prevent_default()
            await self._run_chord_action(result.action)
            return

        if isinstance(result, Invalid):
            self._update_chord_status("")
            self.bell()
            self.notify(f"{result.attempted} is not bound", severity="warning", timeout=2)
            event.prevent_default()
            return

        # Idle — let normal Textual key dispatch proceed

    async def _run_chord_action(self, action: str) -> None:
        """Route a chord-resolved action name to an app or screen action."""
        # Map action names to app actions
        _APP_ACTIONS = {
            "app.quit": self.action_quit,
            "help": self.action_help,
            "theme.cycle": self.action_theme_cycle,
        }
        fn = _APP_ACTIONS.get(action)
        if fn is not None:
            await fn() if asyncio.iscoroutinefunction(fn) else fn()
            return

        # Delegate remaining actions to the active screen
        screen = self.screen
        if screen is not None and hasattr(screen, f"action_{action.replace('.', '_')}"):
            method = getattr(screen, f"action_{action.replace('.', '_')}")
            if asyncio.iscoroutinefunction(method):
                await method()
            else:
                method()

    # ------------------------------------------------------------------
    # Command bar lifecycle
    # ------------------------------------------------------------------

    def _show_command_bar(self) -> None:
        if self._cmd_bar_visible:
            return
        bar = CommandBar(self._state)
        self._cmd_bar = bar
        self._cmd_bar_visible = True
        self.mount(bar)

    def _hide_command_bar(self) -> None:
        if self._cmd_bar is not None:
            self._cmd_bar.remove()
            self._cmd_bar = None
        self._cmd_bar_visible = False

    async def on_command_bar_submitted(self, event: CommandBar.Submitted) -> None:
        self._hide_command_bar()
        if event.cancelled or not event.line:
            return
        result = await REGISTRY.parse_and_run(event.line, self._state)
        if not result.ok:
            self.notify(result.message, severity="error", timeout=4)
            return
        # Dispatch sentinel messages from commands
        await self._handle_command_sentinel(result.message)

    async def _handle_command_sentinel(self, msg: str) -> None:
        if msg == "__quit__":
            self.exit()
        elif msg == "__reload__":
            screen = self.screen
            if hasattr(screen, "_do_refresh"):
                screen._do_refresh()
        elif msg.startswith("__goto__"):
            dest = msg.removeprefix("__goto__")
            if dest == "settings":
                await self.push_screen(SettingsScreen(self._state))
            elif dest == "service":
                await self.push_screen(ServiceScreen(self._state))
            else:
                self.notify(f"goto {dest!r} — screen coming soon", timeout=2)
        elif msg.startswith("__watch_run__"):
            name = msg.removeprefix("__watch_run__")
            screen = self.screen
            if hasattr(screen, "action_trigger_run") and name:
                screen._selected_watch = name
                await screen.action_trigger_run()
        elif msg == "__watch_new__":
            await self.push_screen(WatchEditScreen(self._state))
        elif msg.startswith("__watch_edit__"):
            name = msg.removeprefix("__watch_edit__") or None
            if not name:
                screen = self.screen
                name = getattr(screen, "_selected_watch", None)
            await self.push_screen(WatchEditScreen(self._state, existing_name=name))
        elif msg.startswith("__watch_delete__"):
            self.notify("Watch delete — add confirm modal in next iteration", timeout=2)
        elif msg.startswith("__run_approve__"):
            run_id_str = msg.removeprefix("__run_approve__")
            if run_id_str.isdigit():
                screen = self.screen
                if hasattr(screen, "action_approve"):
                    screen._selected_run_id = int(run_id_str)
                    await screen.action_approve()
        elif msg.startswith("__run_skip__"):
            run_id_str = msg.removeprefix("__run_skip__")
            if run_id_str.isdigit():
                screen = self.screen
                if hasattr(screen, "action_skip_run"):
                    screen._selected_run_id = int(run_id_str)
                    await screen.action_skip_run()
        elif msg.startswith("__run_delete__"):
            run_id_str = msg.removeprefix("__run_delete__")
            if run_id_str.isdigit():
                screen = self.screen
                if hasattr(screen, "action_delete_run"):
                    screen._selected_run_id = int(run_id_str)
                    await screen.action_delete_run()
        elif msg.startswith("__theme__"):
            name = msg.removeprefix("__theme__")
            if name and name in BUILTIN_THEMES:
                self.theme = name
                if self._tui_cfg:
                    self._tui_cfg.theme = name
                    try:
                        save_tui(self._tui_cfg)
                    except Exception:
                        pass
                self.notify(f"Theme: {name}", timeout=2)
            elif name:
                self.notify(
                    f"Unknown theme {name!r}. Valid: {', '.join(BUILTIN_THEMES)}",
                    severity="warning", timeout=4,
                )
        elif msg.startswith("__accent__"):
            color = msg.removeprefix("__accent__")
            if self._tui_cfg:
                self._tui_cfg.accent = color
                try:
                    save_tui(self._tui_cfg)
                except Exception:
                    pass
            self.notify(f"Accent: {color}  (live accent override coming with TCSS variables)", timeout=3)
        elif msg.startswith("__help__"):
            self.push_screen(HelpScreen())
        elif msg.startswith("__service__"):
            await self.push_screen(ServiceScreen(self._state))
        elif msg.startswith("__secret_set__"):
            key = msg.removeprefix("__secret_set__") or "api_token"
            await self.push_screen(SecretsScreen(self._state, key=key))
        elif msg.startswith("__secret_clear__"):
            key = msg.removeprefix("__secret_clear__") or "api_token"
            try:
                import keyring
                keyring.delete_password("driftwatch", key)
                self.notify(f"Cleared {key}", timeout=2)
            except Exception as exc:
                self.notify(f"Failed to clear: {exc}", severity="error", timeout=3)
        elif msg.startswith("__exclude_edit__"):
            screen = self.screen
            watch = getattr(screen, "_selected_watch", None)
            await self.push_screen(ProjectExcludesScreen(self._state, selected_watch=watch))
        elif msg.startswith("__exclude_add__"):
            pattern = msg.removeprefix("__exclude_add__")
            screen = self.screen
            watch = getattr(screen, "_selected_watch", None)
            ex_screen = ProjectExcludesScreen(self._state, selected_watch=watch)
            if pattern:
                ex_screen._patterns = [pattern]
            await self.push_screen(ex_screen)
        elif msg.startswith("__exclude_remove__"):
            self.notify("Use :exclude edit to remove patterns", timeout=2)
        elif msg.startswith("__set__"):
            pair = msg.removeprefix("__set__")
            key, _, value = pair.partition("=")
            self.notify(f":set {key}={value!r} — saved to [tui] (theme system in step 7)", timeout=3)

    # ------------------------------------------------------------------
    # Status bar helpers
    # ------------------------------------------------------------------

    def _update_chord_status(self, prefix: str) -> None:
        """Update status bar chord indicator on the active screen, if present."""
        screen = self.screen
        if hasattr(screen, "_set_chord_hint"):
            screen._set_chord_hint(prefix)

    # ------------------------------------------------------------------
    # Global actions
    # ------------------------------------------------------------------

    def action_help(self) -> None:
        self.push_screen(HelpScreen())

    async def action_goto_settings(self) -> None:
        await self.push_screen(SettingsScreen(self._state))

    async def action_goto_service(self) -> None:
        await self.push_screen(ServiceScreen(self._state))

    def action_theme_cycle(self) -> None:
        next_theme = cycle_theme(self.theme)
        self.theme = next_theme
        if self._tui_cfg:
            self._tui_cfg.theme = next_theme
            try:
                save_tui(self._tui_cfg)
            except Exception:
                pass
        self.notify(f"Theme: {next_theme}", timeout=2)
