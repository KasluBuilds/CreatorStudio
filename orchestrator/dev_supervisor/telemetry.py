"""Telemetry for Claude Code sessions: session files, context pressure, usage-provider interface.

IMPORTANT: nothing here is an account-usage reading (plan limits, reset windows) unless a UsageProvider
supplies one (RateLimitEventProvider reads Claude Code's own stream-json ``rate_limit_event`` from worker logs). With no provider, usage is UNAVAILABLE with the reason. Context pressure is a per-session
figure computed from the last assistant usage record in the transcript against a configured model window;
it is not an account figure. No transcript text is ever returned: only token counts and the model id.

Stdlib only. No network.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from .evidence import Evidence, inferred, now_iso, observed, parse_ts, reported, unavailable

SCHEMA_VERSION = 1

# Documented defaults. Windows are configuration, not facts about any account; unknown model -> UNAVAILABLE.
DEFAULT_CONTEXT_WINDOWS = {
    # Claude 5 family: 1M context. Observed locally: opus-5-5 at 419,585 and sonnet-5-5 at 898,255 tokens (issue #58).
    # The ids of December 2026 are from the public model overview (platform.claude.com, read 2026-12-26).
    "claude-fable-5-2": 1_000_000,
    "claude-opus-5-6": 1_000_000,
    "claude-sonnet-5-6": 1_000_000,
    "claude-fable-5-1": 1_000_000,
    "claude-opus-5-5": 1_000_000,
    "claude-sonnet-5-5": 1_000_000,
    "claude-haiku-5-5": 1_000_000,
    "claude-opus-4-5": 200_000,
    "claude-sonnet-4-5": 200_000,
    "claude-haiku-4-5": 200_000,
}
# Ratios of the window (T-DEV-030): warn 60%, prepare a durable handoff at 70%, native compaction at 80%, replace the
# session at 90%. ``compact_tokens`` is an absolute cost guard: context size drives account usage, so native compaction
# fires at min(compact ratio, compact_tokens / window).
DEFAULT_THRESHOLDS = {"warn": 0.60, "prepare_handoff": 0.70, "compact": 0.80, "replace": 0.90}
DEFAULT_COMPACT_TOKENS = 400_000
OBSERVED_MAX_AGE_S = 600.0        # a statusLine file older than this is not used
CONTEXT_SUBDIR = "context"        # <state>/context/<session_id>.json written by context_monitor.py statusline
AUTOCOMPACT_ENV = "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"

TAIL_BYTES = 256 * 1024           # initial tail window
MAX_TAIL_BYTES = 8 * 1024 * 1024  # never read more than this from the end
ANCHOR_BYTES = 256                # UsageTailCache: bytes before the scanned offset that must be unchanged (append-only)
_SESSION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")


@dataclass
class PressureConfig:
    windows: dict = field(default_factory=lambda: dict(DEFAULT_CONTEXT_WINDOWS))
    thresholds: dict = field(default_factory=lambda: dict(DEFAULT_THRESHOLDS))
    compact_tokens: Optional[int] = DEFAULT_COMPACT_TOKENS

    @classmethod
    def from_config(cls, cfg) -> "PressureConfig":
        """From a ``config.Config`` (duck typed: no import of config here)."""
        return cls(windows={**DEFAULT_CONTEXT_WINDOWS, **dict(getattr(cfg, "context_windows", {}) or {})},
                   thresholds=dict(cfg.thresholds), compact_tokens=getattr(cfg, "compact_tokens", DEFAULT_COMPACT_TOKENS))

    def window_for(self, model: Optional[str]) -> Optional[int]:
        """Exact model-id lookup only; no guessing for unknown ids."""
        if not model:
            return None
        return self.windows.get(model)

    def effective(self, window: Optional[int] = None) -> dict:
        """Thresholds with the absolute cost guard applied. When ``compact_tokens / window`` is below the compact ratio
        the compact ratio drops to it and warn/prepare_handoff scale down with it (so the order is kept). Without a
        known window the configured ratios are returned unchanged."""
        t = dict(self.thresholds)
        c = t.get("compact")
        if window and self.compact_tokens and c and self.compact_tokens / window < c:
            scale = (self.compact_tokens / window) / c
            for k in ("warn", "prepare_handoff", "compact"):
                if k in t:
                    t[k] = round(t[k] * scale, 6)
        return t

    def level(self, ratio: float, window: Optional[int] = None) -> str:
        t = self.effective(window)
        if ratio >= t["replace"]:
            return "replace"
        if ratio >= t["compact"]:
            return "compact"
        if "prepare_handoff" in t and ratio >= t["prepare_handoff"]:
            return "prepare_handoff"
        if ratio >= t["warn"]:
            return "warn"
        return "ok"

    def compact_percent(self, window: Optional[int] = None) -> int:
        """Integer percent (1..100) for CLAUDE_AUTOCOMPACT_PCT_OVERRIDE: the effective compact ratio, rounded down."""
        pct = int(round(self.effective(window)["compact"] * 100, 6))
        return max(1, min(100, pct))


def default_pid_alive(pid: int) -> bool:
    """Liveness probe. On Windows os.kill(pid, 0) is unreliable, so OpenProcess is used."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            if not k.GetExitCodeProcess(h, ctypes.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            k.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _iso_from_ms(ms) -> Optional[str]:
    if isinstance(ms, bool) or not isinstance(ms, (int, float)):
        return None
    try:
        return datetime.fromtimestamp(ms / 1000.0, timezone.utc).isoformat()
    except (OverflowError, OSError, ValueError):
        return None


def _str(raw, key, src, ts):
    v = raw.get(key)
    return observed(v, src, ts) if isinstance(v, str) and v else unavailable("%s missing" % key, src, ts)


def read_sessions(sessions_dir, pid_alive: Callable[[int], bool] = default_pid_alive,
                  stale_after_seconds: float = 300.0, now: Optional[datetime] = None) -> list:
    """Read per-process session files (<pid>.json). Missing dir -> []. Corrupt files yield an entry with
    an `error` Evidence instead of raising. `stale` is True when the status was last updated more than
    stale_after_seconds ago, or no update time exists. `alive` is the (injectable) pid probe result."""
    d = Path(sessions_dir)
    out = []
    try:
        files = sorted(p for p in d.iterdir() if p.suffix == ".json")
    except (OSError, ValueError):
        return out
    now = now or datetime.now(timezone.utc)
    ts = now.isoformat()
    for p in files:
        src = "session_file:" + p.name
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("not an object")
        except (OSError, ValueError) as e:
            out.append({"file": p.name, "error": unavailable("unreadable session file: %s" % type(e).__name__,
                                                             src, ts)})
            continue
        pid = raw.get("pid")
        pid = pid if isinstance(pid, int) and not isinstance(pid, bool) else None
        try:
            alive = bool(pid_alive(pid)) if pid is not None else False
        except Exception:
            alive = False
        upd = _iso_from_ms(raw.get("statusUpdatedAt") or raw.get("updatedAt"))
        status = raw.get("status")
        if status in ("busy", "idle"):
            status_ev = observed(status, src, upd or ts)
        elif isinstance(status, str) and status:
            status_ev = reported(status, src, upd or ts)
        else:
            status_ev = unavailable("status missing", src, ts)
        started = _iso_from_ms(raw.get("startedAt"))
        upd_ev = observed(upd, src, upd) if upd else unavailable("no update timestamp", src, ts)
        out.append({
            "file": p.name,
            "pid": observed(pid, src, ts) if pid is not None else unavailable("pid missing", src, ts),
            "session_id": _str(raw, "sessionId", src, ts),
            "cwd": _str(raw, "cwd", src, ts),
            "name": _str(raw, "name", src, ts),
            "status": status_ev,
            "started_at": observed(started, src, ts) if started else unavailable("startedAt missing", src, ts),
            "messaging_socket": _str(raw, "messagingSocketPath", src, ts),
            "alive": observed(alive, "pid_probe", ts),
            "updated_at": upd_ev,
            "stale": inferred(True if not upd else upd_ev.is_stale(stale_after_seconds, now), src, ts),
        })
    return out


def _tail(path: Path, nbytes: int):
    size = path.stat().st_size
    start = max(0, size - nbytes)
    with open(path, "rb") as f:
        f.seek(start)
        data = f.read()
    return data, start > 0


def _usage_from_line(line: bytes) -> Optional[dict]:
    if b'"usage"' not in line:
        return None
    try:
        rec = json.loads(line)
    except ValueError:
        return None
    if not isinstance(rec, dict):
        return None
    msg = rec.get("message")
    if not isinstance(msg, dict) or (rec.get("type") != "assistant" and msg.get("role") != "assistant"):
        return None
    usage = msg.get("usage")
    if not isinstance(usage, dict):
        return None
    keys = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
    vals = [usage.get(k, 0) for k in keys]
    if any(not isinstance(v, int) or isinstance(v, bool) or v < 0 for v in vals):
        return None
    model = msg.get("model")
    out = dict(zip(keys, vals))
    out["total"] = sum(vals)
    out["model"] = model if isinstance(model, str) and model else None
    return out


def read_last_usage(transcript_path) -> Optional[dict]:
    """Return token counts and model id from the LAST assistant record that has usage, reading only the file
    tail (growing up to MAX_TAIL_BYTES). Never returns text. None if not found. Raises OSError if unreadable."""
    path = Path(transcript_path)
    nbytes = TAIL_BYTES
    while True:
        data, truncated = _tail(path, nbytes)
        lines = data.split(b"\n")
        if truncated:
            lines = lines[1:]  # first line is probably partial
        for line in reversed(lines):
            u = _usage_from_line(line)
            if u:
                return u
        if not truncated or nbytes >= MAX_TAIL_BYTES:
            return None
        nbytes = min(nbytes * 4, MAX_TAIL_BYTES)


class UsageTailCache:
    """Per-transcript memo of the last assistant usage record (T-DEV-029, supervisor tick latency).

    ``read_last_usage`` re-reads the tail of the transcript on every call, growing it 256 KiB -> 8 MiB when the last
    usage record is far back, and JSON-parses every candidate line. A supervisor tick did that for the multi-MB Main
    transcript each poll. This cache is keyed by (path, size, mtime_ns): an unchanged file costs one ``stat``; a file
    that only grew is read from the end of the last complete line already scanned (appended bytes only); anything
    else (first sight, truncation, rotation, a huge append) falls back to ``read_last_usage``. The answer is the same
    as ``read_last_usage`` would give, except that it can also remember a usage record older than the 8 MiB window.
    Not thread-safe (the supervisor loop is single-threaded)."""

    def __init__(self) -> None:
        self._entries: dict = {}
        self.full_reads = 0          # observable by tests: how many times the whole-tail path ran
        self.incremental_reads = 0

    @staticmethod
    def _complete_end(path: str, size: int) -> int:
        """Offset just after the last newline (0 when none in the last MAX_TAIL_BYTES): never scan a partial line."""
        start = max(0, size - MAX_TAIL_BYTES)
        with open(path, "rb") as f:
            f.seek(start)
            data = f.read(size - start)
        i = data.rfind(b"\n")
        return start + i + 1 if i >= 0 else (0 if start == 0 else size)

    def last_usage(self, transcript_path) -> Optional[dict]:
        path = str(transcript_path)
        st = os.stat(path)                      # OSError propagates like read_last_usage
        ent = self._entries.get(path)
        if ent is not None and (ent["size"], ent["mtime_ns"]) == (st.st_size, st.st_mtime_ns):
            return ent["usage"]
        data = None
        if ent is not None and st.st_size >= ent["scanned"] and st.st_size - ent["scanned"] <= MAX_TAIL_BYTES \
                and st.st_size >= ent["size"]:
            k = len(ent["anchor"])               # append-only check: the bytes before the scanned offset must be intact
            with open(path, "rb") as f:
                f.seek(ent["scanned"] - k)
                head = f.read(k)
                if head == ent["anchor"]:
                    data = f.read(st.st_size - ent["scanned"])
        if data is not None:
            cut = data.rfind(b"\n")
            usage, scanned, anchor = ent["usage"], ent["scanned"], ent["anchor"]
            if cut >= 0:
                for line in reversed(data[:cut].split(b"\n")):
                    u = _usage_from_line(line)
                    if u:
                        usage = u
                        break
                scanned += cut + 1
                anchor = (anchor + data[:cut + 1])[-ANCHOR_BYTES:]
            self.incremental_reads += 1
        else:
            usage = read_last_usage(path)
            scanned = self._complete_end(path, st.st_size)
            anchor = self._anchor(path, scanned)
            self.full_reads += 1
        self._entries[path] = {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "scanned": scanned, "usage": usage,
                               "anchor": anchor}
        return usage

    @staticmethod
    def _anchor(path: str, scanned: int) -> bytes:
        k = min(ANCHOR_BYTES, scanned)
        if k <= 0:
            return b""
        with open(path, "rb") as f:
            f.seek(scanned - k)
            return f.read(k)


def _all_unavailable(reason, src, ts):
    r = unavailable(reason, src, ts)
    return {"tokens": r, "model": r, "window": r, "ratio": r, "level": r}


def observed_path(context_dir, session_id) -> Optional[Path]:
    if not context_dir or not isinstance(session_id, str) or not _SESSION_ID.match(session_id):
        return None
    return Path(context_dir) / (session_id + ".json")


def read_observed(context_dir, session_id, now: Optional[datetime] = None,
                  max_age_s: float = OBSERVED_MAX_AGE_S) -> tuple:
    """(data, reason). ``data`` is the statusLine record for exactly this session when it is fresh and well formed,
    else None with the reason (missing, unreadable, session mismatch, stale, malformed). Never raises."""
    p = observed_path(context_dir, session_id)
    if p is None:
        return None, "no context dir or session id"
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, "no readable statusLine record for this session"
    if not isinstance(raw, dict):
        return None, "statusLine record is not an object"
    if raw.get("session_id") != session_id:
        return None, "statusLine record belongs to another session"
    pct, size, utc = raw.get("used_percentage"), raw.get("context_window_size"), raw.get("utc")
    if (isinstance(pct, bool) or not isinstance(pct, (int, float)) or not 0 <= pct <= 100
            or isinstance(size, bool) or not isinstance(size, int) or size <= 0):
        return None, "statusLine record has no usable used_percentage / context_window_size"
    t = parse_ts(utc) if isinstance(utc, str) else None
    if t is None:
        return None, "statusLine record has no timestamp"
    age = ((now or datetime.now(timezone.utc)) - t).total_seconds()
    if age > max_age_s or age < -60:
        return None, "statusLine record is stale (%ds old, limit %ds)" % (int(age), int(max_age_s))
    model = raw.get("model")
    return {"used_percentage": float(pct), "context_window_size": size, "utc": t.isoformat(),
            "model": model if isinstance(model, str) and model else None}, ""


def latest_observed_window(context_dir) -> Optional[int]:
    """context_window_size of the newest well-formed statusLine record of any session (used to size the native
    compaction percentage before a new Main has produced its own). None when there is none."""
    best = None
    try:
        files = list(Path(context_dir).glob("*.json"))
    except (OSError, ValueError, TypeError):
        return None
    for f in files:
        try:
            raw = json.loads(f.read_text(encoding="utf-8"))
            size, t = raw["context_window_size"], parse_ts(raw["utc"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if isinstance(size, int) and not isinstance(size, bool) and size > 0 and t is not None \
                and (best is None or t > best[0]):
            best = (t, size)
    return best[1] if best else None


def _pressure_from_observed(obs: dict, cfg: PressureConfig, sid: str) -> dict:
    ts, src = obs["utc"], "statusline:" + sid[:8]
    size = obs["context_window_size"]
    ratio = round(obs["used_percentage"] / 100.0, 4)
    return {"tokens": inferred(int(round(ratio * size)), src, ts),
            "model": observed(obs["model"], src, ts) if obs["model"] else unavailable("model id missing", src, ts),
            "window": observed(size, src, ts), "ratio": observed(ratio, src, ts),
            "level": inferred(cfg.level(ratio, size), "config", ts)}


def context_pressure(transcript_path, config: Optional[PressureConfig] = None,
                     cache: Optional[UsageTailCache] = None, *, context_dir=None,
                     session_id: Optional[str] = None, now: Optional[datetime] = None) -> dict:
    """Labelled per-session context pressure. Fields tokens, model, window, ratio, level (each Evidence).
    ``cache`` (a long-lived ``UsageTailCache``) avoids re-reading the transcript on every call.

    With ``context_dir`` and ``session_id`` the statusLine record Claude Code itself reported for this session is
    preferred when it is fresh (younger than OBSERVED_MAX_AGE_S): ratio and window are then OBSERVED. Otherwise the
    transcript estimate is used (ratio INFERRED), and when that is missing too everything is UNAVAILABLE."""
    cfg = config or PressureConfig()
    if context_dir is not None and session_id:
        obs, _why = read_observed(context_dir, session_id, now)
        if obs is not None:
            return _pressure_from_observed(obs, cfg, session_id)
    ts = now_iso()
    src = "transcript_tail"
    if transcript_path is None or not Path(transcript_path).is_file():
        return _all_unavailable("transcript not found (an interactive claude started with inherited parent-session markers such as CLAUDE_CODE_CHILD_SESSION writes none; see issue #58)", src, ts)
    try:
        u = cache.last_usage(transcript_path) if cache is not None else read_last_usage(transcript_path)
    except OSError as e:
        return _all_unavailable("transcript unreadable: %s" % type(e).__name__, src, ts)
    if u is None:
        return _all_unavailable("no assistant usage record found", src, ts)
    tokens = observed(u["total"], src, ts)
    model = observed(u["model"], src, ts) if u["model"] else unavailable("model id missing", src, ts)
    win = cfg.window_for(u["model"])
    if win is None:
        why = "no model id" if not u["model"] else "model not in configured window table"
        r = unavailable("pressure unavailable: " + why, src, ts)
        return {"tokens": tokens, "model": model, "window": r, "ratio": r, "level": r}
    if u["total"] > win:
        # A session cannot hold more than its window: the configured window is wrong. Never turn that into REPLACE.
        r = unavailable("pressure unavailable: observed tokens exceed configured window %d (window table wrong)" % win, src, ts)
        return {"tokens": tokens, "model": model, "window": r, "ratio": r, "level": r}
    ratio = u["total"] / win
    return {"tokens": tokens, "model": model, "window": inferred(win, "config", ts),
            "ratio": inferred(round(ratio, 4), src, ts), "level": inferred(cfg.level(ratio, win), "config", ts)}


def _boundary_ts(line: bytes) -> Optional[float]:
    if b"compact_boundary" not in line:
        return None
    try:
        rec = json.loads(line)
    except ValueError:
        return None
    if not isinstance(rec, dict) or "compact_boundary" not in (rec.get("subtype"), rec.get("type")):
        return None
    t = parse_ts(rec.get("timestamp")) if isinstance(rec.get("timestamp"), str) else None
    return t.timestamp() if t else None


def last_compact_boundary(transcript_path) -> Optional[float]:
    """Epoch seconds of the newest ``compact_boundary`` system record that carries a timestamp, reading only the file
    tail (growing up to MAX_TAIL_BYTES). None when there is none or the file cannot be read. Never returns text."""
    try:
        path = Path(transcript_path)
        nbytes = TAIL_BYTES
        while True:
            data, truncated = _tail(path, nbytes)
            lines = data.split(b"\n")
            if truncated:
                lines = lines[1:]
            for line in reversed(lines):
                t = _boundary_ts(line)
                if t is not None:
                    return t
            if not truncated or nbytes >= MAX_TAIL_BYTES:
                return None
            nbytes = min(nbytes * 4, MAX_TAIL_BYTES)
    except (OSError, ValueError, TypeError):
        return None


def cwd_slug(cwd: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "-", cwd)


def find_transcript(projects_dir, session_id: str, cwd: Optional[str] = None) -> Optional[Path]:
    """Locate <projects_dir>/<slug>/<sessionId>.jsonl; fall back to scanning project dirs."""
    if not session_id or not re.fullmatch(r"[A-Za-z0-9._-]+", session_id):
        return None
    base = Path(projects_dir)
    if cwd:
        p = base / cwd_slug(cwd) / (session_id + ".jsonl")
        if p.is_file():
            return p
    try:
        for d in base.iterdir():
            p = d / (session_id + ".jsonl")
            if p.is_file():
                return p
    except OSError:
        pass
    return None


# ---- account usage: pluggable provider ---------------------------------------------------------------

class UsageProvider:
    """Interface. get_usage() returns a dict of Evidence (e.g. five_hour_used_percentage) or None."""
    name = "provider"

    def get_usage(self) -> Optional[dict]:
        raise NotImplementedError


class UnavailableProvider(UsageProvider):
    name = "none"

    def __init__(self, reason="no account-usage source is configured"):
        self.reason = reason

    def get_usage(self):
        return None


class StatuslineProvider(UsageProvider):
    """Ingests a statusline JSON payload (dict or JSON string) supplied by the caller. Values are REPORTED:
    taken as stated, only keys present are returned. Optional shape:
    {"rate_limits": {"five_hour": {"used_percentage": n, "resets_at": t}, "seven_day": {...}}}.
    Anything else yields no usage (UNAVAILABLE at snapshot level)."""
    name = "statusline"

    def __init__(self, payload=None):
        self.payload = payload
        self.reason = "statusline payload missing, invalid or without rate_limits"

    def get_usage(self):
        p = self.payload
        if isinstance(p, (str, bytes)):
            try:
                p = json.loads(p)
            except ValueError:
                return None
        if not isinstance(p, dict):
            return None
        rl = p.get("rate_limits")
        if not isinstance(rl, dict):
            return None
        ts = now_iso()
        out = {}
        for key, name in (("five_hour", "five_hour"), ("seven_day", "weekly")):
            w = rl.get(key)
            if not isinstance(w, dict):
                continue
            pct, rs = w.get("used_percentage"), w.get("resets_at")
            if isinstance(pct, (int, float)) and not isinstance(pct, bool):
                out[name + "_used_percentage"] = reported(pct, "statusline", ts)
            if isinstance(rs, (int, float, str)) and not isinstance(rs, bool) and rs != "":
                out[name + "_resets_at"] = reported(rs, "statusline", ts)
        return out or None


RATE_LIMIT_WINDOWS = (("five_hour", "five_hour"), ("seven_day", "weekly"))


def _epoch_iso(v) -> Optional[str]:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0:
        return None
    try:
        return datetime.fromtimestamp(v, tz=timezone.utc).isoformat()
    except (OverflowError, OSError, ValueError):
        return None


def parse_rate_limit_event(event, source: str = "rate_limit_event", observed_at: Optional[str] = None) -> Optional[dict]:
    """Account usage from one Claude Code stream-json ``rate_limit_event`` (``claude -p --output-format stream-json``).

    Shape observed 2026-11-18 (claude 2.1.x): {"type": "rate_limit_event", "rate_limit_info": {"status", "resetsAt",
    "rateLimitType", "unifiedWindows": {"five_hour": {"utilization": 0.17, "resetsAt": <epoch s>, "status"},
    "seven_day": {...}}}}. Values are OBSERVED (machine-readable output of Claude Code itself), timestamped with
    ``observed_at`` (when the event was written), so the snapshot's freshness rules apply. Only keys present and
    well-typed are returned; anything else yields None. Utilization is converted to a percentage."""
    if not isinstance(event, dict) or event.get("type") != "rate_limit_event":
        return None
    info = event.get("rate_limit_info")
    if not isinstance(info, dict):
        return None
    ts = observed_at or now_iso()
    out = {}
    windows = info.get("unifiedWindows")
    if isinstance(windows, dict):
        for key, name in RATE_LIMIT_WINDOWS:
            w = windows.get(key)
            if not isinstance(w, dict):
                continue
            u = w.get("utilization")
            if isinstance(u, (int, float)) and not isinstance(u, bool) and 0 <= u <= 10:
                out[name + "_used_percentage"] = observed(round(u * 100, 1), source, ts)
            rs = _epoch_iso(w.get("resetsAt"))
            if rs:
                out[name + "_resets_at"] = observed(rs, source, ts)
            st = w.get("status")
            if isinstance(st, str) and st:
                out[name + "_status"] = observed(st, source, ts)
    st = info.get("status")
    if out and isinstance(st, str) and st:
        out["status"] = observed(st, source, ts)
    return out or None


class RateLimitEventProvider(UsageProvider):
    """Latest ``rate_limit_event`` found in the supervisor's worker stream-json logs (``<state>/logs/<worker>/
    run-<n>.stream.jsonl``). Reads only the tail of the most recently written logs, never transcript text, and keeps
    only the parsed usage fields. Interactive Main emits no stream-json, so usage is only as fresh as the last worker
    run: the evidence timestamp is the log's last write time."""
    name = "rate_limit_event"

    def __init__(self, logs_dir, max_files: int = 20, tail_bytes: int = TAIL_BYTES):
        self.logs_dir = Path(logs_dir) if logs_dir else None
        self.max_files, self.tail_bytes = max_files, tail_bytes
        self.reason = "no rate_limit_event in worker stream-json logs (no worker has run yet)"

    def _candidates(self):
        if self.logs_dir is None or not self.logs_dir.is_dir():
            return []
        files = []
        for f in self.logs_dir.glob("*/*.stream.jsonl"):
            try:
                files.append((f.stat().st_mtime, f))
            except OSError:
                continue
        files.sort(key=lambda t: t[0], reverse=True)
        return files[: self.max_files]

    def get_usage(self):
        for mtime, f in self._candidates():
            try:
                with open(f, "rb") as fh:
                    size = fh.seek(0, os.SEEK_END)
                    fh.seek(max(0, size - self.tail_bytes))
                    lines = fh.read().splitlines()
            except OSError:
                continue
            for line in reversed(lines):
                if b'"rate_limit_event"' not in line:
                    continue
                try:
                    ev_ = json.loads(line.decode("utf-8", "replace"))
                except ValueError:
                    continue
                at = datetime.fromtimestamp(mtime, tz=timezone.utc).isoformat()
                u = parse_rate_limit_event(ev_, "rate_limit_event:%s/%s" % (f.parent.name, f.name), at)
                if u:
                    return u
        return None


def account_usage(provider: Optional[UsageProvider]) -> dict:
    ts = now_iso()
    if provider is None:
        provider = UnavailableProvider()
    try:
        u = provider.get_usage()
    except Exception as e:
        return {"provider": provider.name,
                "usage": unavailable("provider failed: %s" % type(e).__name__, provider.name, ts)}
    if not u:
        reason = getattr(provider, "reason", "provider returned no usage data")
        return {"provider": provider.name, "usage": unavailable(reason, provider.name, ts)}
    return {"provider": provider.name, "usage": u}


def _ser(x):
    if isinstance(x, Evidence):
        return x.to_dict()
    if isinstance(x, dict):
        return {k: _ser(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_ser(v) for v in x]
    return x


def snapshot(sessions_dir, projects_dir=None, config: Optional[PressureConfig] = None,
             usage_provider: Optional[UsageProvider] = None,
             pid_alive: Callable[[int], bool] = default_pid_alive, stale_after_seconds: float = 300.0,
             now: Optional[datetime] = None) -> dict:
    """JSON-serialisable snapshot: {schema_version, generated_at, sessions[], account_usage}."""
    sessions = []
    for s in read_sessions(sessions_dir, pid_alive, stale_after_seconds, now):
        if "error" not in s:
            sid = s["session_id"].value if s["session_id"].available else None
            cwd = s["cwd"].value if s["cwd"].available else None
            if projects_dir and sid:
                s["context"] = context_pressure(find_transcript(projects_dir, sid, cwd), config)
            else:
                s["context"] = _all_unavailable("no projects dir or session id", "config", now_iso())
        sessions.append(s)
    return _ser({"schema_version": SCHEMA_VERSION, "generated_at": (now or datetime.now(timezone.utc)).isoformat(),
                 "sessions": sessions, "account_usage": account_usage(usage_provider)})
