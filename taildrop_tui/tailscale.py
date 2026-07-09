"""All interaction with the tailscale CLI lives here. No UI code."""

from __future__ import annotations

import asyncio
import json
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable


def find_tailscale() -> str:
    found = shutil.which("tailscale")
    if found:
        return found
    candidates = []
    if sys.platform == "darwin":
        # App Store build doesn't add the CLI to PATH
        candidates.append("/Applications/Tailscale.app/Contents/MacOS/Tailscale")
    elif sys.platform == "win32":
        candidates.append(r"C:\Program Files\Tailscale\tailscale.exe")
    for candidate in candidates:
        if Path(candidate).is_file():
            return candidate
    return "tailscale"


TAILSCALE = find_tailscale()

# On macOS and Windows the Tailscale GUI client receives Taildrop files itself
# (saving them to Downloads), so `tailscale file get` is expected to fail there
# unless the user runs the open-source tailscaled variant.
GUI_RECEIVE_PLATFORMS = {"darwin", "win32"}


class TailscaleError(Exception):
    pass


@dataclass(frozen=True)
class Device:
    name: str
    dns_name: str
    ip: str
    os: str
    online: bool
    taildrop_code: int

    @property
    def key(self) -> str:
        return self.ip


async def _run(*args: str) -> tuple[int, str, str]:
    try:
        proc = await asyncio.create_subprocess_exec(
            TAILSCALE,
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError as exc:
        raise TailscaleError(f"could not run the tailscale CLI ({exc}) — is Tailscale installed?") from exc
    stdout, stderr = await proc.communicate()
    return proc.returncode or 0, stdout.decode(errors="replace"), stderr.decode(errors="replace")


def parse_status(raw: str) -> list[Device]:
    data = json.loads(raw)
    devices = []
    for peer in (data.get("Peer") or {}).values():
        ips = peer.get("TailscaleIPs") or []
        if not ips:
            continue
        devices.append(
            Device(
                name=peer.get("DNSName", "").split(".")[0] or peer.get("HostName") or ips[0],
                dns_name=peer.get("DNSName", ""),
                ip=ips[0],
                os=peer.get("OS", "?"),
                online=bool(peer.get("Online")),
                taildrop_code=int(peer.get("TaildropTarget") or 0),
            )
        )
    devices.sort(key=lambda d: (not d.online, d.name.lower()))
    return devices


async def get_devices() -> list[Device]:
    code, out, err = await _run("status", "--json")
    if code != 0:
        raise TailscaleError(err.strip() or f"tailscale status exited with {code}")
    return parse_status(out)


async def send_files(files: list[Path], device: Device) -> tuple[bool, str]:
    """Send files to one device. Returns (ok, message)."""
    try:
        code, out, err = await _run("file", "cp", *[str(f) for f in files], f"{device.ip}:")
    except TailscaleError as exc:
        return False, str(exc)
    if code == 0:
        return True, "sent"
    message = (err.strip() or out.strip() or f"exit code {code}").splitlines()[-1]
    return False, message


async def receive_loop(
    dest: Path,
    on_file: Callable[[str], Awaitable[None]],
    on_error: Callable[[str], Awaitable[None]],
) -> None:
    """Run `tailscale file get --loop` forever, restarting on failure.

    The CLI's output format isn't a stable interface, so arriving files are
    detected by watching `dest` for new entries rather than parsing output.
    """
    dest.mkdir(parents=True, exist_ok=True)
    backoff = 1.0
    quick_failures = 0
    while True:
        started = time.monotonic()
        seen = {p.name for p in dest.iterdir()}
        try:
            proc = await asyncio.create_subprocess_exec(
                TAILSCALE,
                "file",
                "get",
                "--loop",
                "--wait",
                "--conflict=rename",
                str(dest),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError as exc:
            await on_error(f"auto-receive is off: could not run the tailscale CLI ({exc})")
            return
        stderr_lines: list[str] = []

        async def drain_stderr() -> None:
            assert proc.stderr is not None
            async for line in proc.stderr:
                text = line.decode(errors="replace").strip()
                if text:
                    stderr_lines.append(text)

        drainer = asyncio.create_task(drain_stderr())
        try:
            while proc.returncode is None:
                await asyncio.sleep(2)
                current = {p.name for p in dest.iterdir()}
                for name in sorted(current - seen):
                    await on_file(name)
                seen = current
                backoff = 1.0
                try:
                    await asyncio.wait_for(asyncio.shield(proc.wait()), timeout=0.01)
                except asyncio.TimeoutError:
                    pass
        finally:
            if proc.returncode is None:
                proc.terminate()
                await proc.wait()
            await drainer
        last = stderr_lines[-1] if stderr_lines else f"exit code {proc.returncode}"
        quick_failures = quick_failures + 1 if time.monotonic() - started < 5 else 0
        if sys.platform in GUI_RECEIVE_PLATFORMS and quick_failures >= 2:
            await on_error(
                "Auto-receive is off: on this OS the Tailscale app receives files itself "
                "and saves them to your Downloads folder."
            )
            return
        await on_error(f"receiver stopped ({last}); retrying in {backoff:.0f}s")
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, 30.0)
