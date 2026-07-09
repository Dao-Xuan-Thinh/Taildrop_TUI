"""Textual UI for Taildrop."""

from __future__ import annotations

import asyncio
import shlex
from pathlib import Path
from urllib.parse import unquote, urlparse

from textual import events, on, work
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Footer, Header, Input, ListItem, ListView, RichLog, SelectionList, Static
from textual.widgets.selection_list import Selection

from taildrop_tui import tailscale
from taildrop_tui.tailscale import Device

RECEIVE_DIR = Path.home() / "Downloads" / "Taildrop"
ALL_KEY = "__all__"


def human_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


def paths_from_drop(text: str) -> list[Path]:
    """Parse a terminal paste/drop into file paths (quoted paths or file:// URIs)."""
    try:
        tokens = shlex.split(text)
    except ValueError:
        tokens = text.split()
    paths = []
    for token in tokens:
        if token.startswith("file://"):
            token = unquote(urlparse(token).path)
        paths.append(Path(token).expanduser())
    return paths


class FileItem(ListItem):
    def __init__(self, path: Path) -> None:
        self.path = path
        try:
            size = human_size(path.stat().st_size)
        except OSError:
            size = "?"
        super().__init__(Static(f"{path.name}  [dim]{size}[/dim]"))
        self.tooltip = str(path)


class TaildropApp(App):
    TITLE = "Taildrop TUI"
    CSS = """
    #main {
        height: 1fr;
    }
    #devices {
        width: 40%;
        border: round $primary;
        border-title-color: $primary;
    }
    #right {
        width: 1fr;
    }
    #files {
        height: 1fr;
        border: round $secondary;
        border-title-color: $secondary;
    }
    #files .hint {
        color: $text-muted;
        padding: 1 2;
    }
    #send {
        width: 100%;
    }
    #path-input {
        display: none;
    }
    #path-input.visible {
        display: block;
    }
    #activity {
        height: 30%;
        min-height: 5;
        border: round $accent;
        border-title-color: $accent;
    }
    """
    BINDINGS = [
        ("a", "add_file", "Add file"),
        ("d", "remove_file", "Remove file"),
        ("c", "clear_files", "Clear files"),
        ("r", "refresh_devices", "Refresh devices"),
        ("q", "quit", "Quit"),
    ]

    def __init__(self, initial_files: list[Path] | None = None) -> None:
        super().__init__()
        self.staged: list[Path] = []
        self.devices: list[Device] = []
        self.sending = False
        self._initial_files = initial_files or []

    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal(id="main"):
            yield SelectionList[str](id="devices")
            with Vertical(id="right"):
                yield ListView(id="files")
                yield Input(placeholder="Path to add (enter to stage, esc to cancel)", id="path-input")
                yield Button("Send", id="send", variant="primary", disabled=True)
        yield RichLog(id="activity", markup=True, wrap=True)
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#devices", SelectionList).border_title = "Devices"
        self.query_one("#files", ListView).border_title = "Files to send"
        self.query_one("#activity", RichLog).border_title = "Activity"
        self.show_hint()
        for path in self._initial_files:
            self.stage_path(path)
        self.log_line(f"[dim]Receiving into {RECEIVE_DIR}[/dim]")
        self.refresh_devices()
        self.set_interval(10, self.refresh_devices)
        self.receiver_task = asyncio.create_task(
            tailscale.receive_loop(RECEIVE_DIR, self.on_incoming_file, self.on_receiver_error)
        )

    # ---------- activity log ----------

    def log_line(self, markup: str) -> None:
        self.query_one("#activity", RichLog).write(markup)

    async def on_incoming_file(self, name: str) -> None:
        self.log_line(f"[green]⬇ {name}[/green] received → {RECEIVE_DIR}")
        self.notify(f"Received {name}", title="Taildrop")

    async def on_receiver_error(self, message: str) -> None:
        self.log_line(f"[red]{message}[/red]")

    # ---------- devices ----------

    @work(exclusive=True, group="devices")
    async def refresh_devices(self) -> None:
        try:
            devices = await tailscale.get_devices()
        except Exception as exc:
            self.log_line(f"[red]Could not list devices: {exc}[/red]")
            return
        selection = self.query_one("#devices", SelectionList)
        selected = set(selection.selected) if self.devices else set()
        highlighted = selection.highlighted
        self.devices = devices
        selection.clear_options()
        selection.add_option(Selection("[b]Send to ALL[/b]", ALL_KEY, ALL_KEY in selected))
        for device in devices:
            dot = "[green]●[/green]" if device.online else "[dim]○[/dim]"
            label = f"{dot} {device.name}  [dim]{device.os}{'' if device.online else ' · offline'}[/dim]"
            selection.add_option(Selection(label, device.key, device.key in selected))
        if highlighted is not None:
            selection.highlighted = min(highlighted, selection.option_count - 1)
        self.update_send_button()

    def selected_devices(self) -> list[Device]:
        selected = set(self.query_one("#devices", SelectionList).selected)
        if ALL_KEY in selected:
            return list(self.devices)
        return [d for d in self.devices if d.key in selected]

    # ---------- staged files ----------

    def show_hint(self) -> None:
        files = self.query_one("#files", ListView)
        if not self.staged and not files.query(".hint"):
            files.append(ListItem(Static("Drag files here, or press 'a' to add", classes="hint"), disabled=True))

    def stage_path(self, path: Path) -> None:
        path = path.resolve()
        if path in self.staged:
            return
        if path.is_dir():
            self.notify(f"{path.name} is a directory — Taildrop can't send folders (zip it first)",
                        severity="warning")
            return
        if not path.is_file():
            self.notify(f"Not a file: {path}", severity="error")
            return
        files = self.query_one("#files", ListView)
        for hint in files.query(".hint"):
            hint.parent.remove()  # type: ignore[union-attr]
        self.staged.append(path)
        files.append(FileItem(path))
        self.update_send_button()

    def action_add_file(self) -> None:
        box = self.query_one("#path-input", Input)
        box.add_class("visible")
        box.focus()

    @on(Input.Submitted, "#path-input")
    def add_typed_path(self, event: Input.Submitted) -> None:
        if event.value.strip():
            for path in paths_from_drop(event.value):
                self.stage_path(path)
        event.input.value = ""
        event.input.remove_class("visible")

    def on_key(self, event: events.Key) -> None:
        box = self.query_one("#path-input", Input)
        if event.key == "escape" and box.has_focus:
            box.value = ""
            box.remove_class("visible")
            self.set_focus(None)

    def on_paste(self, event: events.Paste) -> None:
        if self.query_one("#path-input", Input).has_focus:
            return  # let the input take the paste
        paths = [p for p in paths_from_drop(event.text) if p.exists()]
        if not paths:
            self.notify("Dropped text contained no existing file paths", severity="warning")
            return
        for path in paths:
            self.stage_path(path)
        event.stop()

    def action_remove_file(self) -> None:
        files = self.query_one("#files", ListView)
        item = files.highlighted_child
        if isinstance(item, FileItem):
            self.staged.remove(item.path)
            item.remove()
            self.show_hint()
            self.update_send_button()

    def action_clear_files(self) -> None:
        self.staged.clear()
        self.query_one("#files", ListView).clear()
        self.show_hint()
        self.update_send_button()

    # ---------- sending ----------

    def update_send_button(self) -> None:
        button = self.query_one("#send", Button)
        button.disabled = self.sending or not (self.staged and self.selected_devices())
        button.label = "Sending…" if self.sending else "Send"

    @on(SelectionList.SelectedChanged, "#devices")
    def devices_changed(self) -> None:
        self.update_send_button()

    @on(Button.Pressed, "#send")
    def send_pressed(self) -> None:
        self.send_staged()

    @work(exclusive=True, group="send")
    async def send_staged(self) -> None:
        targets = self.selected_devices()
        files = list(self.staged)
        if not targets or not files or self.sending:
            return
        self.sending = True
        self.update_send_button()
        names = ", ".join(f.name for f in files)
        self.log_line(f"Sending {names} to {len(targets)} device(s)…")

        async def send_one(device: Device) -> bool:
            ok, message = await tailscale.send_files(files, device)
            if ok:
                self.log_line(f"[green]✓[/green] {names} → {device.name}")
            else:
                self.log_line(f"[red]✗ {device.name}: {message}[/red]")
            return ok

        results = await asyncio.gather(*(send_one(d) for d in targets))
        self.sending = False
        if all(results):
            self.notify(f"Sent to {len(targets)} device(s)")
            self.action_clear_files()
        else:
            self.notify("Some transfers failed — see activity log", severity="error")
            self.update_send_button()


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(
        prog="taildrop",
        description="TUI for Taildrop: drag files in, pick tailnet devices, auto-receive into ~/Downloads/Taildrop.",
    )
    parser.add_argument("files", nargs="*", type=Path, help="files to pre-stage for sending")
    args = parser.parse_args()
    TaildropApp(initial_files=args.files).run()


if __name__ == "__main__":
    main()
