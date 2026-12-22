"""Sync execution screen."""

import threading
from datetime import datetime
from pathlib import Path
from typing import Any
from textual.screen import Screen, ModalScreen
from textual.containers import Container, Horizontal, Vertical
from textual.widgets import Button, Static, ListView, ListItem, Label, Input, Checkbox
from textual.binding import Binding
from config import ConfigManager, GlobalConfig, _targets_overlap
from backup import BackupManager
from reporter import Reporter, SuiteReporter, TargetChangelogWriter
from syncer import MCRU, SyncBlocked, SyncCancelled, _validate_sync_roots
from tui.utils import ThreadedSyncer


class _SuiteBackupFailed(Exception):
    """Internal signal when backup creation fails inside a suite worker."""


def _find_target_clashes(member_targets: list[tuple[str, str]]) -> dict[str, list[str]]:
    """Return {member_name: [other_names]} for members with equal or nested targets."""
    resolved = [(name, Path(target).resolve()) for name, target in member_targets]
    clashes: dict[str, list[str]] = {}
    for i, (name_a, path_a) in enumerate(resolved):
        for j, (name_b, path_b) in enumerate(resolved):
            if i == j:
                continue
            if _targets_overlap(path_a, path_b):
                clashes.setdefault(name_a, [])
                if name_b not in clashes[name_a]:
                    clashes[name_a].append(name_b)
    return clashes


class RunBlockedModal(ModalScreen[int | None]):
    """Modal prompting the user to approve a blocked sync run count."""

    BINDINGS = [
        Binding("escape", "cancel", "Cancel", show=False),
        Binding("ctrl+c", "force_quit", "Quit", show=False, priority=True),
    ]

    DEFAULT_CSS = """
    RunBlockedModal {
        align: center middle;
    }

    RunBlockedModal #blocked-container {
        width: 72;
        height: auto;
        border: solid $error;
        border-title-color: $error;
        border-title-style: bold;
        background: $surface;
        padding: 1 2;
    }

    RunBlockedModal #blocked-message {
        width: 1fr;
        height: auto;
        margin: 0 0 1 0;
    }

    RunBlockedModal #approval-count {
        width: 1fr;
        height: 3;
        margin: 0 0 1 0;
    }

    RunBlockedModal #blocked-actions {
        width: 1fr;
        height: 3;
        align: right middle;
    }

    RunBlockedModal #blocked-actions Button {
        margin: 0 0 0 1;
    }
    """

    def __init__(self, kind: str, planned_count: int, message: str):
        super().__init__()
        self.kind = kind
        self.planned_count = planned_count
        self.message = message

    def compose(self):
        with Container(id="blocked-container") as container:
            container.border_title = "Run blocked"
            yield Static(
                f"{self.message}\n\nPlanned {self.kind}: {self.planned_count}",
                id="blocked-message",
            )
            yield Input(
                placeholder=f"Enter count to approve {self.kind} ({self.planned_count})",
                id="approval-count",
            )
            with Horizontal(id="blocked-actions"):
                yield Button("Approve", id="approve-btn", variant="primary")
                yield Button("Cancel", id="cancel-btn")

    def on_mount(self) -> None:
        self.query_one("#approval-count", Input).focus()

    def _submit_value(self) -> None:
        raw = self.query_one("#approval-count", Input).value.strip()
        try:
            value = int(raw)
        except ValueError:
            self.dismiss(None)
            return
        if value < 0:
            self.dismiss(None)
            return
        self.dismiss(value)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "approval-count":
            event.stop()
            self._submit_value()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "approve-btn":
            self._submit_value()
        elif event.button.id == "cancel-btn":
            self.dismiss(None)

    def key_enter(self) -> None:
        focused = self.focused
        if isinstance(focused, Input) and focused.id == "approval-count":
            self._submit_value()
        elif isinstance(focused, Button) and focused.id == "approve-btn":
            self._submit_value()
        else:
            # Cancel is the safe default on Enter outside the input.
            self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)

    def action_force_quit(self) -> None:
        self.app.exit()


class RunTargetItem(ListItem):
    """Profile or suite target row."""

    def __init__(self, name: str, **kwargs):
        super().__init__(**kwargs)
        self.target_name = name

    def compose(self):
        yield Label(self.target_name)


class TargetList(Container):
    """Selectable profiles or suites."""

    DEFAULT_CSS = """
    TargetList {
        width: 1fr;
        height: 1fr;
        border: solid $primary;
        border-title-color: $text;
        border-title-style: bold;
        padding: 0;
    }

    TargetList ListView {
        width: 1fr;
        height: 1fr;
        background: $surface;
    }

    TargetList ListView > ListItem {
        padding: 0 1;
        height: 1;
        background: $surface;
    }

    TargetList ListView > ListItem.--highlight {
        background: $primary 30%;
    }

    TargetList ListView:focus > ListItem.--highlight {
        background: $primary 50%;
    }

    TargetList ListView > ListItem.--highlight Label {
        color: $text;
        text-style: bold;
    }
    """

    def __init__(self, mode: str, targets: list[str], selected: str | None = None):
        super().__init__(id="target-list-panel", classes="section-1-panel")
        self.mode = mode
        self.targets = targets
        self.selected = selected
        self.border_title = f"[1] {'Profiles' if mode == 'profile' else 'Suites'}"

    def compose(self):
        selected_index = self.targets.index(self.selected) if self.selected in self.targets else 0
        yield ListView(*self._build_items(), id="target-listview", initial_index=selected_index)

    def update_targets(self, mode: str, targets: list[str]) -> None:
        self.mode = mode
        self.targets = targets
        self.border_title = f"[1] {'Profiles' if mode == 'profile' else 'Suites'}"
        listview = self.query_one("#target-listview", ListView)
        listview.clear()
        listview.extend(self._build_items())

    def _build_items(self) -> list[ListItem]:
        if self.targets:
            return [RunTargetItem(name) for name in self.targets]
        label = "profiles" if self.mode == "profile" else "suites"
        return [ListItem(Label(f" No {label} found"))]


class OptionsPanel(Container):
    """Run options and selected target details."""

    DEFAULT_CSS = """
    OptionsPanel {
        width: 1fr;
        height: 1fr;
        border: solid $primary;
        border-title-color: $text;
        border-title-style: bold;
        padding: 1 2;
    }

    OptionsPanel #target-detail {
        width: 1fr;
        height: auto;
        margin: 0 0 1 0;
    }

    OptionsPanel .option-input {
        width: 1fr;
        height: 3;
    }
    """

    def __init__(self, backup_enabled: bool):
        super().__init__(id="options-panel", classes="section-2-panel")
        self.border_title = "[2] Options"
        self.backup_enabled = backup_enabled
        self._detail = Static("Select a target to view details", id="target-detail")

    def compose(self):
        yield self._detail
        yield Checkbox("Dry run", id="option-dry-run")
        yield Checkbox("Create backups for live runs", value=self.backup_enabled, id="option-backup")
        yield Checkbox("Force target changelog for live runs", id="option-changelog")
        yield Static("[bold]Source override[/bold] [dim](optional)[/dim]")
        yield Input(placeholder="Leave blank to use saved source", id="option-source", classes="option-input")
        yield Static("[bold]Target override[/bold] [dim](optional)[/dim]")
        yield Input(placeholder="Leave blank to use saved target", id="option-target", classes="option-input")
        yield Static("[bold]Mapping override[/bold] [dim](optional)[/dim]")
        yield Input(placeholder="Leave blank to use saved mapping", id="option-mapping", classes="option-input")

    def update_target(self, text: str) -> None:
        self._detail.update(text)


class ProgressPanel(Container):
    """Progress display shown during execution."""

    DEFAULT_CSS = """
    ProgressPanel {
        width: 1fr;
        height: 1fr;
        border: solid $primary;
        border-title-color: $text;
        border-title-style: bold;
        padding: 1 2;
    }
    """

    def __init__(self):
        super().__init__(id="progress-panel", classes="section-1-panel")
        self.border_title = "[1] Progress"
        self._content = Static("Waiting to start", id="progress-content")

    def compose(self):
        yield self._content

    def update_progress(self, text: str) -> None:
        self._content.update(text)


class ResultsPanel(Container):
    """Results summary panel."""

    DEFAULT_CSS = """
    ResultsPanel {
        width: 1fr;
        height: 1fr;
        border: solid $primary;
        border-title-color: $text;
        border-title-style: bold;
        padding: 1 2;
    }

    ResultsPanel #results-content {
        width: 1fr;
        height: 1fr;
        overflow-y: auto;
    }
    """

    def __init__(self):
        super().__init__(id="results-panel", classes="section-1-panel")
        self.border_title = "[1] Results"
        self._content = Static("No run results yet", id="results-content")

    def compose(self):
        yield self._content

    def update_results(self, text: str) -> None:
        self._content.update(text)


class RunDetailPanel(Container):
    """Right-side details panel for progress/results phases."""

    DEFAULT_CSS = """
    RunDetailPanel {
        width: 1fr;
        height: 1fr;
        border: solid $primary;
        border-title-color: $text;
        border-title-style: bold;
        padding: 1 2;
    }

    RunDetailPanel #run-detail-content {
        width: 1fr;
        height: 1fr;
        overflow-y: auto;
    }
    """

    def __init__(self, phase: str):
        super().__init__(id=f"{phase}-details-panel", classes="section-2-panel")
        self.border_title = "[2] Details"
        self._content = Static("", id="run-detail-content")

    def compose(self):
        yield self._content

    def update_detail(self, text: str) -> None:
        self._content.update(text)


class RunActionBar(Container):
    """Phase-aware action bar."""

    can_focus = True

    DEFAULT_CSS = """
    RunActionBar {
        width: 1fr;
        height: 5;
        border: solid $primary;
        border-title-color: $text;
        border-title-style: bold;
        padding: 0 1;
        align: left middle;
    }

    RunActionBar #run-actions {
        width: 1fr;
        height: 3;
    }

    RunActionBar Button {
        width: auto;
        min-width: 10;
        height: 3;
        margin: 0 1 0 0;
    }

    RunActionBar #run-action-keys {
        width: 1fr;
        height: 1;
    }
    """

    def __init__(self):
        super().__init__(id="section-3-actions")
        self.border_title = "[3] Actions"
        self._content = Static("", id="run-action-keys")

    def compose(self):
        with Horizontal(id="run-actions"):
            yield Button("Start", id="start-run", variant="primary")
            yield self._content

    def update_phase(self, phase: str) -> None:
        self.query_one("#start-run", Button).display = phase == "selection"
        if phase == "running":
            text = (
                "[bold dim]Esc[/bold dim]: Request cancel"
            )
        elif phase == "done":
            text = (
                "[bold green]r[/bold green]: Re-run  "
                "[bold dim]Esc[/bold dim]: Back to selection"
            )
        else:
            text = (
                "[bold green]Space[/bold green]: Start  "
                "[bold cyan]Tab[/bold cyan]: Profile/Suite  "
                "[bold dim]Esc[/bold dim]: Back"
            )
        self._content.update(text)


class RunProfileScreen(Screen):
    """Sync execution and monitoring screen."""

    BINDINGS = [
        Binding("escape", "back", "Back", show=False),
        Binding("q", "back", "Back", show=False),
        Binding("ctrl+c", "force_quit", "Force Quit", show=False),
        Binding("space", "start_run", "Start", show=False),
        Binding("tab", "toggle_mode", "Toggle", show=False),
        Binding("r", "rerun", "Re-run", show=False),
        Binding("up", "option_up", "Option Up", show=False),
        Binding("down", "option_down", "Option Down", show=False),
        Binding("ctrl+1", "focus_section_1", "Section 1", show=False),
        Binding("ctrl+2", "focus_section_2", "Section 2", show=False),
        Binding("ctrl+3", "focus_section_3", "Section 3", show=False),
        Binding("alt+1", "focus_section_1", "Section 1", show=False),
        Binding("alt+2", "focus_section_2", "Section 2", show=False),
        Binding("alt+3", "focus_section_3", "Section 3", show=False),
        Binding("f1", "focus_section_1", "Section 1", show=False),
        Binding("f2", "focus_section_2", "Section 2", show=False),
        Binding("f3", "focus_section_3", "Section 3", show=False),
    ]

    DEFAULT_CSS = """
    RunProfileScreen {
        background: $surface;
    }

    RunProfileScreen #run-layout {
        width: 1fr;
        height: 1fr;
    }

    RunProfileScreen #panels-row {
        width: 1fr;
        height: 1fr;
    }

    RunProfileScreen #status-bar {
        width: 1fr;
        height: 1;
        background: $surface;
        color: $text-muted;
        padding: 0 1;
        dock: bottom;
    }
    """

    def __init__(self, config_manager: ConfigManager):
        super().__init__()
        self.config_manager = config_manager
        self.global_config = GlobalConfig()
        self.backup_manager = BackupManager()
        self._mode = "profile"
        self._phase = "selection"
        self._target_list: TargetList | None = None
        self._options_panel: OptionsPanel | None = None
        self._progress_panel: ProgressPanel | None = None
        self._results_panel: ResultsPanel | None = None
        self._details_panel: RunDetailPanel | None = None
        self._action_bar: RunActionBar | None = None
        self._status_bar: Static | None = None
        self._syncer: ThreadedSyncer | None = None
        self._suite_cancel_event: threading.Event | None = None
        self._suite_thread: threading.Thread | None = None
        self._started_at: datetime | None = None
        self._last_selection: str | None = None
        self._last_options: dict | None = None
        self._last_result: dict | None = None
        self._run_id: int = 0
        self._shutdown_requested = False
        self._option_order = ["option-dry-run", "option-backup", "option-changelog", "option-source", "option-target", "option-mapping"]
        self._focused_option_index = 0

    def _next_run_id(self) -> int:
        self._run_id += 1
        return self._run_id

    def _is_active_run(self, run_id: int) -> bool:
        return run_id == self._run_id

    def compose(self):
        with Vertical(id="run-layout"):
            with Horizontal(id="panels-row"):
                self._target_list = TargetList(self._mode, self._target_names())
                yield self._target_list
                self._options_panel = OptionsPanel(self.global_config.get("backup.enabled", True))
                yield self._options_panel
            self._action_bar = RunActionBar()
            yield self._action_bar
        self._status_bar = Static("", id="status-bar")
        yield self._status_bar

    def on_mount(self) -> None:
        if self._action_bar:
            self._action_bar.update_phase(self._phase)
        self._update_selected_detail()
        try:
            self.query_one("#target-listview", ListView).focus()
        except Exception:
            pass

    def on_list_view_highlighted(self, event: ListView.Highlighted) -> None:
        if isinstance(event.item, RunTargetItem):
            self._last_selection = event.item.target_name
            self._update_selected_detail()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "start-run":
            self.action_start_run()

    def _target_names(self) -> list[str]:
        if self._mode == "profile":
            return [profile["name"] for profile in self.config_manager.list_profiles()]
        return [suite["name"] for suite in self.config_manager.list_suites()]

    def _selected_target(self) -> str | None:
        try:
            item = self.query_one("#target-listview", ListView).highlighted_child
        except Exception:
            return self._last_selection
        if isinstance(item, RunTargetItem):
            return item.target_name
        return self._last_selection

    def _update_selected_detail(self) -> None:
        if not self._options_panel:
            return
        name = self._selected_target()
        if not name:
            self._options_panel.update_target("[dim]Select a target to view details[/dim]")
            return
        if self._mode == "profile":
            profile = self.config_manager.get_profile(name)
            if not profile:
                self._options_panel.update_target("[red]Profile not found[/red]")
                return
            self._options_panel.update_target(
                "\n".join([
                    f"[bold dim]{'Profile:':<10}[/bold dim] [bold]{name}[/bold]",
                    f"[bold dim]{'Source:':<10}[/bold dim] {profile.get('source', '')}",
                    f"[bold dim]{'Target:':<10}[/bold dim] {profile.get('target', '')}",
                    f"[bold dim]{'Mapping:':<10}[/bold dim] {profile.get('mapping_preset') or '[dim]none[/dim]'}",
                ])
            )
        else:
            suite = self.config_manager.get_suite(name)
            profiles = suite.get("profiles", []) if suite else []
            self._options_panel.update_target(
                "\n".join([
                    f"[bold dim]{'Suite:':<10}[/bold dim] [bold]{name}[/bold]",
                    f"[bold dim]{'Profiles:':<10}[/bold dim] {len(profiles)}",
                    f"[bold dim]{'Order:':<10}[/bold dim] {', '.join(profiles) if profiles else '[dim]none[/dim]'}",
                ])
            )

    def _set_status(self, message: str) -> None:
        if self._status_bar:
            self._status_bar.update(message)

    def _option_values(self) -> dict:
        return {
            "dry_run": self.query_one("#option-dry-run", Checkbox).value,
            "backup": self.query_one("#option-backup", Checkbox).value,
            "changelog": self.query_one("#option-changelog", Checkbox).value,
            "source": self.query_one("#option-source", Input).value.strip() or None,
            "target": self.query_one("#option-target", Input).value.strip() or None,
            "mapping": self.query_one("#option-mapping", Input).value.strip() or None,
        }

    def _prepare_profile_config(self, profile_name: str, options: dict) -> dict:
        config = self.config_manager.get_profile(profile_name)
        if config is None:
            raise ValueError(f"Profile '{profile_name}' not found.")
        if options.get("source"):
            config["source"] = options["source"]
        if options.get("target"):
            config["target"] = options["target"]
        source = Path(config["source"])
        target = Path(config["target"])
        if not source.exists():
            raise FileNotFoundError(f"Source folder does not exist: {source}")
        if not source.is_dir():
            raise NotADirectoryError(f"Source path is not a directory: {source}")
        if not target.exists():
            raise FileNotFoundError(f"Target folder does not exist: {target}")
        if not target.is_dir():
            raise NotADirectoryError(f"Target path is not a directory: {target}")
        _validate_sync_roots(source, target)
        active_mapping = options.get("mapping") or config.get("mapping_preset")
        if active_mapping:
            config["mapping"] = self.config_manager.get_mapping_preset(active_mapping)
            config["mapping_preset"] = active_mapping
        config["protected_files"] = self.config_manager.get_protected_files_for_target(
            config["target"],
            extra_paths=config.get("protected_files", []),
        )
        return config

    def _replace_main_panels(self, left: Container, right: Container) -> None:
        row = self.query_one("#panels-row", Horizontal)
        for child in list(row.children):
            child.remove()
        row.mount(left)
        row.mount(right)

    def _switch_to_running(self, target_name: str, mode: str, dry_run: bool) -> None:
        self._phase = "running"
        self._last_selection = target_name
        self._started_at = datetime.now()
        self._progress_panel = ProgressPanel()
        self._details_panel = RunDetailPanel("progress")
        self._replace_main_panels(self._progress_panel, self._details_panel)
        if self._action_bar:
            self._action_bar.update_phase(self._phase)
        self._details_panel.update_detail(
            "\n".join([
                f"[bold dim]{'Target:':<12}[/bold dim] {target_name}",
                f"[bold dim]{'Type:':<12}[/bold dim] {mode}",
                f"[bold dim]{'Mode:':<12}[/bold dim] {'DRY RUN' if dry_run else 'LIVE'}",
                f"[bold dim]{'Started:':<12}[/bold dim] {self._started_at.strftime('%Y-%m-%d %H:%M:%S')}",
            ])
        )

    def _switch_to_results(self, summary: str, details: str) -> None:
        self._phase = "done"
        self._results_panel = ResultsPanel()
        self._details_panel = RunDetailPanel("results")
        self._replace_main_panels(self._results_panel, self._details_panel)
        self._results_panel.update_results(summary)
        self._details_panel.update_detail(details)
        if self._action_bar:
            self._action_bar.update_phase(self._phase)

    def _switch_to_selection(self) -> None:
        self._phase = "selection"
        self._syncer = None
        self._suite_cancel_event = None
        self._suite_thread = None
        self._target_list = TargetList(self._mode, self._target_names(), self._last_selection)
        self._options_panel = OptionsPanel(self.global_config.get("backup.enabled", True))
        self._replace_main_panels(self._target_list, self._options_panel)
        if self._action_bar:
            self._action_bar.update_phase(self._phase)
        try:
            self.query_one("#target-listview", ListView).focus()
        except Exception:
            pass
        self._update_selected_detail()

    def action_toggle_mode(self) -> None:
        if self._phase != "selection":
            self._set_status("Tab toggle is available only during selection.")
            return
        self._mode = "suite" if self._mode == "profile" else "profile"
        if self._target_list:
            self._target_list.update_targets(self._mode, self._target_names())
        self._set_status(f"Selection mode: {'Profiles' if self._mode == 'profile' else 'Suites'}.")
        self._update_selected_detail()
        try:
            self.query_one("#target-listview", ListView).focus()
        except Exception:
            pass

    def action_focus_section_1(self) -> None:
        if self._phase == "selection":
            if not self._focus_widget("#target-listview", ListView):
                self._focus_widget(".section-1-panel", Container)
            return
        self._focus_widget(".section-1-panel", Container)

    def action_focus_section_2(self) -> None:
        if self._phase == "selection":
            if self._focus_widget("#option-dry-run", Checkbox):
                return
        self._focus_widget(".section-2-panel", Container)

    def action_focus_section_3(self) -> None:
        if not self._focus_widget("#section-3-actions", RunActionBar):
            self._set_status("No actions section is focusable right now.")

    def _focus_widget(self, selector: str, widget_type: type[Any]) -> bool:
        try:
            self.query_one(selector, widget_type).focus()
            return True
        except Exception:
            return False

    def _is_option_widget(self, widget: Any) -> bool:
        """Check if widget is a checkbox or input in the options panel."""
        if isinstance(widget, (Checkbox, Input)):
            try:
                widget_id = widget.id
                return widget_id in self._option_order
            except Exception:
                return False
        return False

    def _get_focused_option_index(self) -> int:
        """Get the index of the currently focused option widget in _option_order."""
        try:
            focused = self.focused
            if focused and self._is_option_widget(focused):
                widget_id = focused.id
                try:
                    return self._option_order.index(widget_id)
                except ValueError:
                    return -1
        except Exception:
            pass
        return -1

    def _focus_option_by_index(self, index: int) -> bool:
        """Focus the option widget at the given index in _option_order."""
        if not (0 <= index < len(self._option_order)):
            return False
        option_id = self._option_order[index]
        if self._phase == "selection":
            try:
                widget = self.query_one(f"#{option_id}", (Checkbox, Input))
                widget.focus()
                self._focused_option_index = index
                return True
            except Exception:
                return False
        return False

    def _move_option_focus(self, delta: int) -> None:
        """Move focus by delta positions in _option_order with wrap-around."""
        if self._phase != "selection":
            self._set_status("Option navigation is available only during selection.")
            return
        current_index = self._get_focused_option_index()
        if current_index == -1:
            # No option is currently focused; start from the beginning
            current_index = 0
        else:
            # Move by delta with wrap-around
            current_index = (current_index + delta) % len(self._option_order)
        if self._focus_option_by_index(current_index):
            pass  # Focus moved successfully
        else:
            self._set_status("Could not navigate options.")

    def action_option_up(self) -> None:
        """Navigate up in the option list."""
        self._move_option_focus(-1)

    def action_option_down(self) -> None:
        """Navigate down in the option list."""
        self._move_option_focus(1)

    def action_start_run(self) -> None:
        if self._phase != "selection":
            return
        # If focused widget is a checkbox in options, toggle it instead of starting run
        try:
            focused = self.focused
            if focused and isinstance(focused, Checkbox) and self._is_option_widget(focused):
                focused.toggle()
                return
        except Exception:
            pass
        target_name = self._selected_target()
        if not target_name:
            self._set_status("No target selected.")
            return
        self._last_selection = target_name
        if self._mode == "profile":
            self._start_profile_run(target_name)
        else:
            self._start_suite_run(target_name)

    def _start_profile_run(
        self,
        profile_name: str,
        approve_removals: int | None = None,
        approve_adds: int | None = None,
    ) -> None:
        options = self._option_values() if self._phase == "selection" else dict(self._last_options or self._option_values())
        self._last_options = dict(options)
        try:
            config = self._prepare_profile_config(profile_name, options)
        except Exception as err:
            self._set_status(str(err))
            return
        dry_run = options["dry_run"]
        backup_state: dict[str, str | None] = {"id": None}

        def _before_write() -> None:
            if options["backup"] and not dry_run:
                backup_state["id"] = self.backup_manager.create_backup(config["target"], profile_name)

        run_id = self._next_run_id()
        self._switch_to_running(profile_name, "profile", dry_run)
        self._syncer = ThreadedSyncer(
            config,
            dry_run=dry_run,
            approve_removals=approve_removals,
            approve_adds=approve_adds,
            before_write=_before_write if (options["backup"] and not dry_run) else None,
            on_progress=lambda current, total, op: self._dispatch_to_app(
                self._on_progress,
                run_id,
                current,
                total,
                op,
                profile_name,
            ),
            on_complete=lambda results, error: self._dispatch_to_app(
                self._on_profile_complete,
                run_id,
                profile_name,
                config,
                options,
                backup_state["id"],
                results,
                error,
            ),
        )
        self._syncer.start()

    def _start_suite_run(self, suite_name: str) -> None:
        suite = self.config_manager.get_suite(suite_name)
        if not suite:
            self._set_status(f"Suite '{suite_name}' not found.")
            return
        if not suite.get("profiles"):
            self._set_status("Suite has no profiles.")
            return
        options = self._option_values()
        if (options.get("source") or options.get("target")) and len(suite.get("profiles", [])) > 1:
            self._set_status(
                "BLOCKED (suite_override): Source and target overrides cannot be used on a suite with more than one profile."
            )
            return
        prepared_configs = {}
        skipped = []
        for profile_name in suite.get("profiles", []):
            try:
                prepared_configs[profile_name] = self._prepare_profile_config(
                    profile_name, options
                )
            except (OSError, ValueError, KeyError, TypeError) as err:
                skipped.append((profile_name, str(err)))
        target_clashes = _find_target_clashes(
            [(name, cfg["target"]) for name, cfg in prepared_configs.items()]
        )
        for clash_name in list(prepared_configs):
            if clash_name in target_clashes:
                others = ", ".join(target_clashes[clash_name])
                prepared_configs.pop(clash_name, None)
                skipped.append((clash_name, f"BLOCKED (target_clash): Target overlaps with {others}"))
        if not prepared_configs:
            details = "; ".join(f"{name}: {reason}" for name, reason in skipped)
            self._set_status(f"No suite profiles can run. {details}")
            return
        suite = dict(suite)
        suite["profiles"] = list(prepared_configs)
        run_id = self._next_run_id()
        cancel_event = threading.Event()
        self._suite_cancel_event = cancel_event
        self._switch_to_running(suite_name, "suite", options["dry_run"])
        self._suite_thread = threading.Thread(
            target=self._run_suite_worker,
            args=(run_id, suite_name, suite, options, cancel_event, prepared_configs, skipped),
            daemon=True,
        )
        self._suite_thread.start()

    def _run_suite_worker(
        self,
        run_id: int,
        suite_name: str,
        suite: dict,
        options: dict,
        cancel_event: threading.Event,
        prepared_configs: dict[str, dict] | None = None,
        preflight_skipped: list[tuple[str, str]] | None = None,
    ) -> None:
        runs = []
        skipped = list(preflight_skipped or [])
        warnings = []
        report_path = None
        cancelled = False
        error = None
        created_backup_ids: list[str] = []
        any_member_succeeded = False
        prepared_configs = prepared_configs or {}
        for profile_name in suite.get("profiles", []):
            if cancel_event.is_set():
                cancelled = True
                error = SyncCancelled()
                break
            try:
                config = prepared_configs.get(profile_name)
                if config is None:
                    config = self._prepare_profile_config(profile_name, options)
            except Exception as err:
                skipped.append((profile_name, str(err)))
                continue
            try:
                mcru = MCRU(
                    config,
                    dry_run=options["dry_run"],
                    progress_callback=lambda current, total, op, name=profile_name: self._dispatch_to_app(
                        self._on_progress, run_id, current, total, op, name
                    ),
                    cancel_event=cancel_event,
                )
            except (OSError, ValueError) as err:
                skipped.append((profile_name, str(err)))
                continue
            backup_state: dict[str, str | None] = {"id": None}

            def _suite_before_write(target_dir=config["target"], pname=profile_name, state=backup_state) -> None:
                if options["backup"] and not options["dry_run"]:
                    try:
                        bid = self.backup_manager.create_backup(target_dir, pname)
                        state["id"] = bid
                        if bid:
                            created_backup_ids.append(bid)
                    except Exception as err:
                        raise _SuiteBackupFailed(str(err)) from err

            try:
                results = mcru.run(before_write=_suite_before_write if (options["backup"] and not options["dry_run"]) else None)
            except _SuiteBackupFailed as err:
                skipped.append((profile_name, f"Backup failed: {err}"))
                continue
            except SyncBlocked as err:
                skipped.append((profile_name, f"BLOCKED ({err.code}): {err.message}"))
                continue
            except SyncCancelled as err:
                backup_id = backup_state["id"]
                results = err.results
                runs.append((profile_name, config, results))
                cancelled = True
                error = err
                if backup_id:
                    try:
                        self.backup_manager.finalize_backup(backup_id, "failed")
                    except Exception as finalize_err:
                        warnings.append(f"{profile_name} backup finalization failed: {finalize_err}")
                break
            except Exception as err:
                backup_id = backup_state["id"]
                error = err
                if backup_id:
                    try:
                        self.backup_manager.finalize_backup(backup_id, "failed")
                    except Exception as finalize_err:
                        warnings.append(f"{profile_name} backup finalization failed: {finalize_err}")
                break

            backup_id = backup_state["id"]
            runs.append((profile_name, config, results))
            run_outcome = _classify_outcome(results, [], [], False, None, True)
            if run_outcome == "success":
                any_member_succeeded = True
            if backup_id:
                try:
                    self.backup_manager.finalize_backup(
                        backup_id, "success" if run_outcome == "success" else "failed"
                    )
                except Exception as err:
                    warnings.append(f"{profile_name} backup finalization failed: {err}")
            if (options["changelog"] or config.get("target_changelog")) and not options["dry_run"]:
                try:
                    TargetChangelogWriter(config["target"], profile_name).write(results, config)
                except Exception as err:
                    warnings.append(f"{profile_name} changelog failed: {err}")

        if created_backup_ids and any_member_succeeded:
            try:
                self.backup_manager.rotate_backups(
                    self.global_config.get("backup.max_backups", 10),
                    protect_ids=set(created_backup_ids),
                )
            except Exception as err:
                warnings.append(f"Backup rotation failed: {err}")

        if runs:
            try:
                outcome = _classify_outcome(
                    _aggregate_results([result for _, _, result in runs]),
                    skipped,
                    warnings,
                    cancelled,
                    error,
                    bool(runs),
                )
                report_path = SuiteReporter(
                    suite_name, runs, dry_run=options["dry_run"], outcome=outcome
                ).save_report()
            except Exception as err:
                warnings.append(f"Suite report failed: {err}")
        self._dispatch_to_app(
            self._on_suite_complete,
            run_id,
            suite_name,
            options,
            runs,
            skipped,
            warnings,
            report_path,
            cancelled,
            error,
        )

    def _dispatch_to_app(self, callback, *args) -> None:
        try:
            self.app.call_from_thread(callback, *args)
        except RuntimeError:
            # The worker may finish after Ctrl+C has shut down the app.
            pass

    def _on_progress(self, run_id: int, current: int, total: int, operation: str, profile_name: str) -> None:
        if not self._is_active_run(run_id) or not self._progress_panel:
            return
        counter = f"{current} / {total}" if total else "working"
        cancel_note = "\n[dim]Cancellation requested; waiting for current operation to finish.[/dim]" if self._cancel_requested() else ""
        self._progress_panel.update_progress(
            "\n".join([
                f"[bold dim]{'Profile:':<12}[/bold dim] {profile_name}",
                f"[bold dim]{'Operation:':<12}[/bold dim] {operation}",
                f"[bold dim]{'Progress:':<12}[/bold dim] {counter}",
                cancel_note,
            ])
        )

    def _cancel_requested(self) -> bool:
        if self._syncer and self._syncer.cancel_event.is_set():
            return True
        if self._suite_cancel_event and self._suite_cancel_event.is_set():
            return True
        return False

    def _prompt_blocked_approvals(
        self,
        run_id: int,
        profile_name: str,
        error: SyncBlocked,
        prompts: list[tuple[str, int]],
        approved: dict[str, int | None],
    ) -> None:
        if not self._is_active_run(run_id):
            return
        if not prompts:
            self._start_profile_run(
                profile_name,
                approve_removals=approved.get("removals"),
                approve_adds=approved.get("adds"),
            )
            return

        kind, planned = prompts[0]
        remaining = prompts[1:]

        def _on_dismiss(value: int | None) -> None:
            if not self._is_active_run(run_id):
                return
            if value is None or value < planned:
                if self._phase != "selection":
                    self._switch_to_selection()
                else:
                    try:
                        self.query_one("#target-listview", ListView).focus()
                    except Exception:
                        pass
                self._set_status(f"Run blocked: {error.message}")
                return
            updated_approved = dict(approved)
            updated_approved[kind] = value
            self._prompt_blocked_approvals(run_id, profile_name, error, remaining, updated_approved)

        self.app.push_screen(RunBlockedModal(kind, planned, error.message), _on_dismiss)

    def _on_profile_complete(
        self,
        run_id: int,
        profile_name: str,
        config: dict,
        options: dict,
        backup_id: str | None,
        results: dict | None,
        error: Exception | None,
    ) -> None:
        if not self._is_active_run(run_id):
            return
        if isinstance(error, SyncBlocked) and not options.get("dry_run"):
            blocked_results = results or error.results
            prompts: list[tuple[str, int]] = []
            if "--allow-removals" in error.message:
                prompts.append(("removals", len(blocked_results.get("removed", []))))
            if "--allow-adds" in error.message:
                prompts.append(("adds", len(blocked_results.get("added", []))))
            if prompts:
                self._last_result = blocked_results
                self._prompt_blocked_approvals(
                    run_id,
                    profile_name,
                    error,
                    prompts,
                    {"removals": None, "adds": None},
                )
                return
        if isinstance(error, SyncCancelled) and results is None:
            results = error.results
        report_path = None
        backup_status = "none"
        post_warnings: list[str] = []
        sync_outcome = _classify_outcome(
            results or _empty_result_summary(),
            [],
            [],
            isinstance(error, SyncCancelled),
            error if not isinstance(error, SyncCancelled) else None,
            bool(results),
        )
        if backup_id:
            try:
                self.backup_manager.finalize_backup(
                    backup_id, "success" if sync_outcome == "success" else "failed"
                )
                backup_status = backup_id
            except Exception as err:
                backup_status = f"finalize failed: {err}"
                post_warnings.append(f"Backup finalization failed: {err}")
            if sync_outcome == "success":
                try:
                    self.backup_manager.rotate_backups(
                        self.global_config.get("backup.max_backups", 10),
                        protect_ids={backup_id},
                    )
                except Exception as err:
                    backup_status = f"{backup_id} (rotation failed)"
                    post_warnings.append(f"Backup rotation failed: {err}")
        outcome = _classify_outcome(
            results or _empty_result_summary(),
            [],
            post_warnings,
            isinstance(error, SyncCancelled),
            error if not isinstance(error, SyncCancelled) else None,
            bool(results),
        )
        if results and not error:
            try:
                report_path = Reporter(
                    profile_name, config, results, dry_run=options["dry_run"], outcome=outcome
                ).save_report()
            except Exception as err:
                post_warnings.append(f"Report failed: {err}")
            if (options["changelog"] or config.get("target_changelog")) and not options["dry_run"]:
                try:
                    TargetChangelogWriter(config["target"], profile_name).write(results, config)
                except Exception as err:
                    post_warnings.append(f"Changelog failed: {err}")
        outcome = _classify_outcome(
            results or _empty_result_summary(),
            [],
            post_warnings,
            isinstance(error, SyncCancelled),
            error if not isinstance(error, SyncCancelled) else None,
            bool(results),
        )
        self._last_result = results
        summary = _format_outcome_summary(outcome, results)
        if error and not isinstance(error, SyncCancelled):
            summary += f"\n\n[red]{error}[/red]"
        details = _format_run_details(profile_name, "profile", options, report_path, backup_status, [], post_warnings)
        if isinstance(error, SyncCancelled):
            details += f"\n\n[yellow]{error}[/yellow]"
        self._switch_to_results(summary, details)
        self._set_status(f"Run {outcome}." + (f" {error}" if error and not isinstance(error, SyncCancelled) else ""))

    def _on_suite_complete(
        self,
        run_id: int,
        suite_name: str,
        options: dict,
        runs: list,
        skipped: list,
        warnings: list,
        report_path: str | None,
        cancelled: bool,
        error: Exception | None,
    ) -> None:
        if not self._is_active_run(run_id):
            return
        aggregate = _aggregate_results([result for _, _, result in runs]) if runs else _empty_result_summary()
        outcome = _classify_outcome(aggregate, skipped, warnings, cancelled, error, bool(runs))
        summary = _format_outcome_summary(outcome, aggregate)
        if error and not cancelled:
            summary += f"\n\n[red]{error}[/red]"
        details = _format_run_details(suite_name, "suite", options, report_path, "per profile", skipped, warnings)
        self._switch_to_results(summary, details)
        self._set_status(f"Suite run {outcome}." + (f" {error}" if error and not cancelled else ""))

    def action_rerun(self) -> None:
        if self._phase != "done":
            return
        self._switch_to_selection()
        self.action_start_run()

    def action_back(self) -> None:
        if self._phase == "running":
            self._request_cancellation()
            self._set_status("Cancellation requested.")
            return
        if self._phase == "done":
            self._switch_to_selection()
            return
        self.app.pop_screen()

    def action_force_quit(self) -> None:
        """Signal cancellation and exit without waiting for worker cleanup."""
        if self._shutdown_requested:
            return
        self._shutdown_requested = True
        self._request_cancellation()
        self._next_run_id()
        self.app.exit()

    def _request_cancellation(self) -> None:
        if self._syncer:
            self._syncer.cancel()
        if self._suite_cancel_event:
            self._suite_cancel_event.set()


def _aggregate_results(results_list: list[dict]) -> dict:
    aggregate = {"added": [], "updated": [], "removed": [], "unchanged": [], "dirs_added": [], "dirs_removed": [], "errors": [], "rollback_errors": []}
    rollback_results = [
        results["rollback_complete"]
        for results in results_list
        if results.get("rollback_complete") is not None
    ]
    recovery_paths = list(dict.fromkeys(
        results.get("recovery_path")
        for results in results_list
        if results.get("recovery_path")
    ))
    for results in results_list:
        for key in aggregate:
            aggregate[key].extend(results.get(key, []))
    if rollback_results:
        aggregate["rollback_complete"] = all(rollback_results)
    if recovery_paths:
        aggregate["recovery_paths"] = recovery_paths
    blocked_entries = [results["blocked"] for results in results_list if results.get("blocked")]
    if blocked_entries:
        aggregate["blocked"] = blocked_entries[0]
    return aggregate


def _format_result_summary(results: dict | None) -> str:
    if not results:
        return "[dim]No results.[/dim]"
    rows = [
        ("Added", len(results.get("added", []))),
        ("Updated", len(results.get("updated", []))),
        ("Removed", len(results.get("removed", []))),
        ("Unchanged", len(results.get("unchanged", []))),
        ("Dirs added", len(results.get("dirs_added", []))),
        ("Dirs removed", len(results.get("dirs_removed", []))),
        ("Errors", len(results.get("errors", []))),
    ]
    lines = [f"[bold dim]{label + ':':<14}[/bold dim] {count}" for label, count in rows]
    if results.get("errors"):
        lines.append("")
        lines.append("[bold red]Errors[/bold red]")
        for file_path, err in results.get("errors", [])[:10]:
            lines.append(f"{file_path}: {err}")
    rollback_errors = _unreported_rollback_errors(results)
    if rollback_errors:
        lines.append("")
        lines.append("[bold red]Rollback errors[/bold red]")
        for file_path, err in rollback_errors[:10]:
            lines.append(f"{file_path}: {err}")
    return "\n".join(lines)


def _unreported_rollback_errors(results: dict) -> list[tuple[str, str]]:
    errors = results.get("errors", [])
    return [
        (path, message)
        for path, message in results.get("rollback_errors", [])
        if (path, f"Rollback failed: {message}") not in errors
    ]


def _empty_result_summary() -> dict:
    return {key: [] for key in ("added", "updated", "removed", "unchanged", "dirs_added", "dirs_removed", "errors")}


def _classify_outcome(results: dict, skipped: list, warnings: list, cancelled: bool, error: Exception | None, ran: bool) -> str:
    if cancelled:
        return "cancelled"
    mutations = sum(len(results.get(key, [])) for key in ("added", "updated", "removed", "dirs_added", "dirs_removed"))
    if results.get("rollback_complete") is False:
        return "partial"
    if results.get("rollback_complete") is True:
        return "partial" if mutations else "failed"
    if error:
        return "partial" if mutations or ran else "failed"
    if results.get("errors"):
        return "partial" if mutations else "failed"
    if warnings or skipped:
        return "partial" if ran else "failed"
    if results.get("blocked"):
        return "blocked"
    return "success"


def _format_outcome_summary(outcome: str, results: dict | None) -> str:
    color = {"success": "green", "partial": "yellow", "failed": "red", "cancelled": "yellow", "blocked": "red"}[outcome]
    lines = [f"[bold {color}]Outcome: {outcome}[/bold {color}]", ""]
    if results and isinstance(results.get("blocked"), dict):
        blocked = results["blocked"]
        lines.append(f"[bold red]BLOCKED: {blocked.get('message', blocked.get('code', 'blocked'))}[/bold red]")
        lines.append("")
    lines.append(_format_result_summary(results))
    if results and results.get("rollback_complete") is True:
        lines.extend(["", "[green]Rollback completed; failed changes were restored.[/green]"])
    elif results and results.get("rollback_complete") is False:
        lines.extend(["", "[bold yellow]Rollback incomplete; the target may retain changes.[/bold yellow]"])
        recovery_paths = results.get("recovery_paths") or [results.get("recovery_path")]
        recovery_paths = [path for path in recovery_paths if path]
        if recovery_paths:
            lines.append(f"[yellow]Recovery data: {', '.join(recovery_paths)}[/yellow]")
    if outcome == "cancelled":
        lines.extend(["", "[yellow]Completed changes were not rolled back.[/yellow]"])
    return "\n".join(lines)


def _format_run_details(
    target_name: str,
    target_type: str,
    options: dict,
    report_path: str | None,
    backup_status: str,
    skipped: list[tuple[str, str]],
    post_warnings: list[str],
) -> str:
    lines = [
        f"[bold dim]{'Target:':<12}[/bold dim] {target_name}",
        f"[bold dim]{'Type:':<12}[/bold dim] {target_type}",
        f"[bold dim]{'Mode:':<12}[/bold dim] {'DRY RUN' if options['dry_run'] else 'LIVE'}",
        f"[bold dim]{'Report:':<12}[/bold dim] {report_path or '[dim]none[/dim]'}",
        f"[bold dim]{'Backup:':<12}[/bold dim] {backup_status}",
    ]
    if skipped:
        lines.append("")
        lines.append("[bold yellow]Skipped[/bold yellow]")
        for name, reason in skipped[:12]:
            lines.append(f"{name}: {reason}")
    if post_warnings:
        lines.append("")
        lines.append("[bold yellow]Post-run warnings[/bold yellow]")
        for warning in post_warnings[:12]:
            lines.append(warning)
    return "\n".join(lines)