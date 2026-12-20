"""Run the headless AI director for one turn.

By default the director is Claude Code in print mode::

    claude -p --output-format json --append-system-prompt <rules> [--resume <id>]

with the turn's prompt on stdin. Claude Code prints one JSON object with
``session_id``, ``result``, ``is_error`` and ``total_cost_usd``.

To use another assistant, set ``FRAMEFORGE_DIRECTOR_CMD`` to a command that
reads the prompt on stdin, the system rules from ``FRAMEFORGE_SYSTEM_PROMPT``,
an optional session id from ``FRAMEFORGE_SESSION_ID``, and prints the same JSON
fields on stdout.

Secrets: the director's environment never carries the runner's own secrets,
and every byte of its output is passed through :func:`redact` before it is
logged.
"""

from __future__ import annotations

import json
import math
import os
import re
import shlex
import signal
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Optional

# Never handed to the director: the runner's and web shell's own secrets.
RUNNER_ONLY_ENV = {
    "FRAMEFORGE_APPROVAL_SECRET",
    "FRAMEFORGE_WORKER_TOKEN",
    "DATABASE_URL",
    "STUDIO_ACCESS_KEY",
    "JWT_SECRET",
    "S3_ACCESS_KEY_ID",
    "S3_SECRET_ACCESS_KEY",
}
# Always allowed through when present: the director's own sign-in.
DIRECTOR_AUTH_ENV = {"ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"}
SECRET_NAME = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL|PRIVATE)", re.IGNORECASE)
SIGNED_URL_PARAM = re.compile(
    r"((?:X-Amz-Signature|X-Amz-Credential|X-Amz-Security-Token|Signature|sig|signature|token|access_token|key)=)[^&\s\"']+",
    re.IGNORECASE,
)
DEFAULT_TOOLS = "Bash Read Write Edit Glob Grep WebSearch WebFetch"
SESSION_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
# The runner's own state folder: the director is never told where it is.
STATE_DIR_ENV = "FRAMEFORGE_STATE_DIR"


def director_env(base: Mapping[str, str] | None = None) -> dict[str, str]:
    """Environment for the director process.

    ``FRAMEFORGE_PROVIDER_KEYS`` (comma-separated names) switches to strict
    mode: only those secret-looking variables, plus the director's own sign-in,
    are passed. Without it every provider key in the environment is passed
    except the runner-only ones.
    """
    base = dict(os.environ if base is None else base)
    allow = {k.strip() for k in base.get("FRAMEFORGE_PROVIDER_KEYS", "").split(",") if k.strip()}
    env = {}
    for name, value in base.items():
        if name in RUNNER_ONLY_ENV or name == STATE_DIR_ENV:
            continue
        if allow and SECRET_NAME.search(name) and name not in allow and name not in DIRECTOR_AUTH_ENV:
            continue
        env[name] = value
    return env


def secret_values(base: Mapping[str, str] | None = None) -> list[str]:
    base = dict(os.environ if base is None else base)
    values = {v for k, v in base.items() if (SECRET_NAME.search(k) or k in RUNNER_ONLY_ENV) and v and len(v) >= 8}
    return sorted(values, key=len, reverse=True)


def redact(text: str, secrets: list[str] | None = None) -> str:
    if not text:
        return text
    for value in secrets if secrets is not None else secret_values():
        text = text.replace(value, "[redacted]")
    return SIGNED_URL_PARAM.sub(r"\1[redacted]", text)


@dataclass
class TurnResult:
    ok: bool
    session_id: Optional[str]
    result_text: str
    cost_usd: float
    exit_code: int
    raw: dict[str, Any] = field(default_factory=dict)
    stderr: str = ""
    stopped: bool = False
    cost_valid: bool = True


def state_deny_rules(state_dir: Optional[Path]) -> list[str]:
    """Claude Code permission rules that keep its file tools out of the runner's state.

    Defence in depth only: a director that can run shell commands as the same
    OS user can still reach the folder. The real boundary is running the
    director as another OS user or in a container (see frameforge/README.md).
    """
    if state_dir is None:
        return []
    root = "/" + str(Path(state_dir).resolve()).lstrip("/")
    return [f"{tool}(/{root}/**)" for tool in ("Read", "Edit", "Write")]


def build_command(system_prompt: str, session_id: Optional[str], state_dir: Optional[Path] = None) -> list[str]:
    custom = os.environ.get("FRAMEFORGE_DIRECTOR_CMD")
    if custom:
        return shlex.split(custom)
    cmd = [
        os.environ.get("FRAMEFORGE_CLAUDE_BIN", "claude"),
        "-p",
        "--output-format",
        "json",
        "--append-system-prompt",
        system_prompt,
        "--permission-mode",
        os.environ.get("FRAMEFORGE_PERMISSION_MODE", "acceptEdits"),
        "--allowedTools",
        *os.environ.get("FRAMEFORGE_ALLOWED_TOOLS", DEFAULT_TOOLS).split(),
    ]
    deny = state_deny_rules(state_dir)
    if deny:
        cmd += ["--disallowedTools", *deny]
    if os.environ.get("FRAMEFORGE_MAX_TURNS"):
        cmd += ["--max-turns", os.environ["FRAMEFORGE_MAX_TURNS"]]
    if os.environ.get("FRAMEFORGE_MODEL"):
        cmd += ["--model", os.environ["FRAMEFORGE_MODEL"]]
    if session_id:
        cmd += ["--resume", session_id]
    return cmd


def _parse_output(stdout: str) -> dict[str, Any]:
    stdout = stdout.strip()
    if not stdout:
        return {}
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError:
        # stream-json or extra lines: take the last JSON object that parses
        for line in reversed(stdout.splitlines()):
            try:
                data = json.loads(line)
                break
            except json.JSONDecodeError:
                continue
        else:
            return {"result": stdout}
    if isinstance(data, list):
        data = next((d for d in reversed(data) if isinstance(d, dict) and d.get("type") == "result"), {})
    return data if isinstance(data, dict) else {}


def run_turn(
    prompt: str,
    *,
    system_prompt: str,
    session_id: Optional[str],
    cwd: Path,
    timeout_seconds: float,
    should_stop=lambda: False,
    state_dir: Optional[Path] = None,
) -> TurnResult:
    """Run one director turn. ``should_stop`` is polled; True kills the turn."""
    env = director_env()
    env["FRAMEFORGE_SYSTEM_PROMPT"] = system_prompt
    if session_id:
        env["FRAMEFORGE_SESSION_ID"] = session_id
    secrets = secret_values()
    proc = subprocess.Popen(
        build_command(system_prompt, session_id, state_dir),
        cwd=str(cwd),
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    stopped = False
    step = 2.0
    deadline = time.monotonic() + max(0.0, timeout_seconds)
    stdout = stderr = ""
    first = True
    try:
        while True:
            remaining = deadline - time.monotonic()
            if should_stop() or remaining <= 0:
                stopped = should_stop()
                os.killpg(proc.pid, signal.SIGTERM)
                try:
                    stdout, stderr = proc.communicate(timeout=20)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    stdout, stderr = proc.communicate()
                break
            try:
                stdout, stderr = proc.communicate(prompt if first else None, timeout=min(step, remaining))
                break
            except subprocess.TimeoutExpired:
                first = False
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)

    data = _parse_output(stdout or "")
    result_text = redact(str(data.get("result", "")), secrets)
    cost, cost_valid = _parse_cost(data)
    sid = data.get("session_id")
    if not (isinstance(sid, str) and SESSION_ID.match(sid) and redact(sid, secrets) == sid):
        sid = None
    return TurnResult(
        ok=proc.returncode == 0 and not data.get("is_error") and not stopped and cost_valid,
        session_id=sid or session_id,
        result_text=result_text,
        cost_usd=cost,
        exit_code=proc.returncode if proc.returncode is not None else -1,
        raw=json.loads(redact(json.dumps(data, default=str), secrets)) if data else {},
        stderr=redact(stderr or "", secrets)[-4000:],
        stopped=stopped,
        cost_valid=cost_valid,
    )


def _parse_cost(data: dict[str, Any]) -> tuple[float, bool]:
    """The turn's reported cost. Missing means 0; anything else unreadable is invalid."""
    raw = data.get("total_cost_usd", data.get("cost_usd"))
    if raw is None:
        return 0.0, True
    if isinstance(raw, bool):
        return 0.0, False
    try:
        cost = float(raw)
    except (TypeError, ValueError):
        return 0.0, False
    if not math.isfinite(cost) or cost < 0:
        return 0.0, False
    return cost, True
