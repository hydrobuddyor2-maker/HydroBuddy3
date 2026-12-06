"""Exercise the actual packaged WebView2 window and real UI solver, not a headless browser."""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

from p0_local_runtime_probe import LocalClient


def visible_window(pid):
    user32 = ctypes.windll.user32
    handles = []
    callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    @callback_type
    def callback(hwnd, _):
        process_id = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id))
        title = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, title, len(title))
        if process_id.value == pid and user32.IsWindowVisible(hwnd) and title.value == "Agrinest NutriLab GUI":
            handles.append(int(hwnd))
        return True

    user32.EnumWindows(callback, 0)
    return handles[0] if handles else None


def wait_client(binary, process):
    lock = binary.parent / "user/horticalc.lock.json"
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"Native launcher exited {process.returncode}")
        try:
            state = json.loads(lock.read_text(encoding="utf-8"))
            if state["pid"] == process.pid:
                client = LocalClient(f"http://127.0.0.1:{state['port']}", state["activation_token"])
                return client
        except (OSError, ValueError, KeyError):
            pass
        time.sleep(0.25)
    raise RuntimeError("Native API did not start")


def screenshot(path):
    script = (
        "Add-Type -AssemblyName System.Windows.Forms; Add-Type -AssemblyName System.Drawing; "
        "$r=[System.Windows.Forms.Screen]::PrimaryScreen.Bounds; "
        "$b=New-Object System.Drawing.Bitmap($r.Width,$r.Height); "
        "$g=[System.Drawing.Graphics]::FromImage($b); "
        "$g.CopyFromScreen($r.Location,[System.Drawing.Point]::Empty,$r.Size); "
        f"$b.Save('{path.as_posix()}',[System.Drawing.Imaging.ImageFormat]::Png); "
        "$g.Dispose(); $b.Dispose()"
    )
    subprocess.run(["pwsh", "-NoProfile", "-Command", script], check=True)


def run(binary, mode, output):
    env = os.environ.copy()
    env.pop("HORTICALC_NO_GUI", None)
    env.pop("HORTICALC_TEST_DISABLE_SOLVER_HISTORY", None)
    process = subprocess.Popen([str(binary)], cwd=binary.parent, env=env)
    try:
        client = wait_client(binary, process)
        deadline = time.monotonic() + 210
        hwnd = None
        recipe = None
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError("Native window closed unexpectedly")
            hwnd = visible_window(process.pid)
            names = client.request("/recipes")
            if any(row["name"] == "P0_GUI_FAILED" for row in names):
                screenshot(output / "windows-gui-failed.png")
                raise RuntimeError("Actual WebView2 UI scenario failed")
            row = next((item for item in names if item["name"] == "P0_GUI_" + mode), None)
            if hwnd and row:
                recipe = client.request("/recipes/" + row["filename"])
                break
            time.sleep(0.5)
        if not hwnd or recipe is None:
            screenshot(output / "windows-gui-timeout.png")
            raise RuntimeError("Native GUI or actual form solve did not complete")
        entries = client.request("/solver-history")["entries"]
        detail = client.request("/solver-history/" + entries[0]["id"])
        assert detail["setup"]["solver_config"]["solver_model"] == "relative_minimax"
        assert detail["setup"]["liters"] == 1000
        assert detail["setup"]["water_profile"]["mg_per_l"]["NH4"] == "Trace"
        assert detail["result"]["fertilizers"] == recipe["fertilizers"]
        report = {"mode": mode, "hwnd": hwnd, "recipe": recipe, "fingerprint": detail["fingerprint"]}
        (output / (mode + "-gui.json")).write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
        screenshot(output / (mode + "-gui.png"))
        print("P0_WINDOWS_NATIVE_GUI", json.dumps(report, ensure_ascii=True), flush=True)
        ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)
        process.wait(timeout=20)
        assert process.returncode == 0
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=15)
        # Preserve actual launcher/server diagnostics for failed and successful runs.
        logs = binary.parent / "logs"
        if logs.is_dir():
            shutil.copytree(logs, output / (mode + "-native-logs"), dirs_exist_ok=True)


def prepare(binary, fixture):
    root = Path(__file__).resolve().parents[1]
    frontend = binary.parent / "frontend"
    shutil.copy2(root / "scripts/p0_ui_scenario.js", frontend / "p0-ui-scenario.js")
    shutil.copy2(root / "scripts/p0_stock_parity.mjs", frontend / "p0-stock-parity.js")
    shutil.copy2(root / "scripts/p0_windows_ui.js", frontend / "p0-windows-smoke.js")
    shutil.copy2(fixture, frontend / "p0-fixture.json")
    html = frontend / "index.html"
    markup = html.read_text(encoding="utf-8")
    assert "p0-windows-smoke.js" not in markup
    html.write_text(
        markup.replace("</body>", '<script type="module" src="p0-windows-smoke.js"></script>\n</body>'),
        encoding="utf-8",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--mode", choices=["connected", "relaunch"], required=True)
    parser.add_argument("--fixture", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if args.fixture:
        prepare(args.binary.resolve(), args.fixture)
    run(args.binary.resolve(), args.mode, args.output.resolve())
