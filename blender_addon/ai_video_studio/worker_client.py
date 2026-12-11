"""Non-blocking external worker runner using subprocess.Popen + bpy.app.timers."""

from __future__ import annotations

import json
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional

import bpy

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_LOG_FILE = _REPO_ROOT / "_logs" / "last_run.log"


class _AsyncWorkerState:
    def __init__(self) -> None:
        self.process: Optional[subprocess.Popen] = None
        self.result_file: Optional[Path] = None
        self.progress_file: Optional[Path] = None
        self.on_complete: Optional[Callable[[Dict], Optional[str]]] = None
        self.description: str = ""
        self.status_text: str = "就绪"
        self.is_running: bool = False
        self.start_time: float = 0.0
        self.last_cmd: List[str] = []


_STATE = _AsyncWorkerState()


def get_status() -> tuple[bool, str]:
    return _STATE.is_running, _STATE.status_text


def _redraw_vse() -> None:
    wm = getattr(bpy.context, "window_manager", None)
    if not wm:
        return
    for window in wm.windows:
        for area in window.screen.areas:
            if area.type == "SEQUENCE_EDITOR":
                area.tag_redraw()


def cancel_current_job() -> bool:
    if not _STATE.is_running or _STATE.process is None:
        return False
    try:
        _STATE.process.terminate()
    except Exception:
        pass
    _STATE.process = None
    _STATE.is_running = False
    _STATE.status_text = "已取消"
    _redraw_vse()
    return True


def _poll_timer() -> Optional[float]:
    if not _STATE.is_running or _STATE.process is None:
        return None

    ret = _STATE.process.poll()
    if ret is None:
        elapsed = int(time.monotonic() - _STATE.start_time)
        step_msg = ""
        if _STATE.progress_file and _STATE.progress_file.exists():
            try:
                step_msg = _STATE.progress_file.read_text(encoding="utf-8").strip()
            except Exception:
                pass
        if step_msg:
            _STATE.status_text = f"{step_msg} ({elapsed}s)"
        else:
            _STATE.status_text = f"运行中：{_STATE.description}... ({elapsed}s)"
        _redraw_vse()
        return 0.4

    proc = _STATE.process
    result_file = _STATE.result_file
    progress_file = _STATE.progress_file
    callback = _STATE.on_complete

    _STATE.process = None
    _STATE.is_running = False

    stdout_txt = proc.stdout.read() if proc.stdout else ""
    stderr_txt = proc.stderr.read() if proc.stderr else ""

    try:
        _LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        _LOG_FILE.write_text(
            f"CMD: {' '.join(_STATE.last_cmd)}\n"
            f"EXIT: {ret}\n"
            f"--- STDERR ---\n{stderr_txt}\n"
            f"--- STDOUT ---\n{stdout_txt[:4000]}\n",
            encoding="utf-8",
        )
    except Exception:
        pass

    if progress_file:
        try:
            progress_file.unlink(missing_ok=True)
        except Exception:
            pass

    payload: Dict = {}
    if result_file and result_file.exists():
        try:
            payload = json.loads(result_file.read_text(encoding="utf-8"))
        except Exception as exc:
            payload = {"ok": False, "error": f"Failed to parse worker output: {exc}"}
        finally:
            try:
                result_file.unlink(missing_ok=True)
            except Exception:
                pass
    else:
        payload = {
            "ok": False,
            "error": stderr_txt.strip() or f"Worker exited with code {ret}",
        }

    if payload.get("ok"):
        _STATE.status_text = f"已完成：{_STATE.description}"
    else:
        _STATE.status_text = f"失败：{payload.get('error', '未知错误')[:120]}"

    if callback:
        try:
            custom_msg = callback(payload)
            if isinstance(custom_msg, str) and custom_msg.strip():
                _STATE.status_text = custom_msg.strip()
        except Exception as exc:
            _STATE.status_text = f"写入时间线失败：{exc}"

    _redraw_vse()
    return None


def launch_worker_async(
    python_executable: str,
    backend_cli_path: str,
    cli_args: List[str],
    description: str,
    on_complete: Callable[[Dict], Optional[str]],
) -> None:
    """Launch backend/cli.py asynchronously without blocking Blender UI."""
    if _STATE.is_running:
        raise RuntimeError("A background job is already running.")

    tmp = tempfile.NamedTemporaryFile(prefix="ai_studio_", suffix=".json", delete=False)
    tmp.close()
    result_file = Path(tmp.name)

    prog_tmp = tempfile.NamedTemporaryFile(prefix="ai_studio_prog_", suffix=".txt", delete=False)
    prog_tmp.close()
    progress_file = Path(prog_tmp.name)

    cmd = [
        python_executable,
        backend_cli_path,
        "--result-file",
        str(result_file),
        "--progress-file",
        str(progress_file),
        *cli_args,
    ]
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )

    _STATE.process = proc
    _STATE.result_file = result_file
    _STATE.progress_file = progress_file
    _STATE.on_complete = on_complete
    _STATE.description = description
    _STATE.status_text = f"运行中：{description}..."
    _STATE.is_running = True
    _STATE.start_time = time.monotonic()
    _STATE.last_cmd = cmd

    _redraw_vse()
    bpy.app.timers.register(_poll_timer, first_interval=0.25)
