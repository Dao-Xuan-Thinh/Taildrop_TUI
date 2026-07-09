# Taildrop TUI

A friendly terminal UI for [Taildrop](https://tailscale.com/kb/1106/taildrop) (Tailscale file transfer).

- **Drop files in** — drag files from your file manager onto the terminal window (or press `a` to type a path, or pass files as CLI arguments).
- **Pick targets** — all devices in your tailnet are listed automatically (refreshed every 10 s). Check specific devices or **Send to ALL**.
- **Auto-receive** — incoming Taildrop files are saved to `~/Downloads/Taildrop` automatically while the app is running, with a notification in the activity log.

## One-time setup

Sending/receiving files needs the Tailscale *operator* permission (device listing works without it):

```bash
sudo tailscale set --operator=$USER
```

## Install & run

```bash
python3 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/taildrop-tui              # optionally: .venv/bin/taildrop-tui file1 file2 ...
```

To run it from anywhere as `taildrop` or `td`, symlink the entry point onto your PATH:

```bash
ln -sf "$PWD/.venv/bin/taildrop-tui" ~/.local/bin/taildrop
ln -sf "$PWD/.venv/bin/taildrop-tui" ~/.local/bin/td
```

## Keys

| Key | Action |
|-----|--------|
| `a` | Add a file by path |
| `d` | Remove highlighted staged file |
| `c` | Clear staged files |
| `r` | Refresh device list now |
| `Enter` / Send button | Send staged files to selected devices |
| `q` | Quit |

## Cross-platform

The app runs on Linux, macOS, and Windows (use Windows Terminal). The `tailscale` CLI is
located automatically, including the macOS App Store install where it isn't on the PATH.

- **Linux:** full functionality; needs the one-time operator setup above.
- **macOS / Windows:** sending and device listing work identically; no operator setup needed.
  Incoming files are handled by the Tailscale GUI app itself (saved to Downloads), so this
  app's auto-receive steps aside with a note in the activity log. (Exception: if you run the
  open-source `tailscaled` variant on macOS, auto-receive works as on Linux.)

## Notes

- Offline devices are shown and selectable; sends to them will fail with an error in the activity log (Taildrop has no store-and-forward between most platforms).
- Taildrop cannot send directories — zip them first.
- Received files land in `~/Downloads/Taildrop`; name conflicts get a numeric suffix.
