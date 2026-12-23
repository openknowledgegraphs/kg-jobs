"""Validate retained source state without confusing recovery markers with sources."""
import json
from pathlib import Path

# PR78 reconciled saved records locally; this was never a source refresh.
# https://github.com/openknowledgegraphs/open-knowledge-graphs/commit/1a2810f77b19ba6c6af104eb8b6574d8c491a759
RECOVERY_MARKERS = {"retained-multi-source-recovery": "2026-09-17T08:21:53Z"}

# Sources removed from the registry on purpose: key -> the date and the reason.
# The next night that refreshes any source drops their saved state and their jobs.
# Without an entry here, saved state of an unregistered source stops the run.
RETIRED_SOURCES: dict[str, str] = {}


class SourceStateError(ValueError):
    """The saved source state cannot be used safely. Messages name only source keys."""


def expected_sources(history):
    return {key for key, value in history.items() if RECOVERY_MARKERS.get(key) != value}


def has_last_good(runtime, key):
    path = Path(runtime)/"sources"/(key+".json")
    if not path.is_file() or path.is_symlink():
        return False
    try:
        rows = json.loads(path.read_text())
    except (ValueError, OSError):
        return False
    return isinstance(rows, list) and all(isinstance(row, dict) and row.get("id") for row in rows)


def _history(runtime):
    path = Path(runtime)/"run.json"
    if not path.exists():
        return {}
    try:
        history = json.loads(path.read_text(encoding="utf-8")).get("sourceRefreshes", {})
    except (ValueError, OSError, AttributeError) as exc:
        raise SourceStateError("saved run.json cannot be read") from exc
    if not isinstance(history, dict):
        raise SourceStateError("saved sourceRefreshes is not an object")
    return history


def missing_sources(runtime):
    history = _history(runtime)
    return sorted(key for key in expected_sources(history) if not has_last_good(runtime, key))


def check_saved_state(runtime, registered):
    """Stop on lost or unknown source state; return the retired sources still saved.

    A runtime with no refresh history passes: it cannot be told from a first run.
    """
    folder = Path(runtime)/"sources"
    saved = expected_sources(_history(runtime)) | {path.stem for path in folder.glob("*.json")}
    both = sorted(set(RETIRED_SOURCES) & set(registered))
    if both:
        raise SourceStateError(f"sources are both registered and retired: {', '.join(both)}")
    unknown = sorted(saved - set(registered) - set(RETIRED_SOURCES))
    if unknown:
        raise SourceStateError(
            f"saved state names unregistered sources: {', '.join(unknown)}. Register them "
            "again, or add a reviewed entry to RETIRED_SOURCES")
    missing = sorted(set(missing_sources(runtime)) - set(RETIRED_SOURCES))
    if missing:
        raise SourceStateError(
            f"sources were refreshed before but have no valid saved file: {', '.join(missing)}. "
            "Restore the saved state before running again")
    return sorted(saved & set(RETIRED_SOURCES))


def forget_sources(runtime, keys):
    """Drop the refresh record and saved files of retired sources from a staged runtime."""
    runtime = Path(runtime)
    for key in keys:
        for folder in ("sources", "raw"):
            (runtime/folder/(key+".json")).unlink(missing_ok=True)
    path = runtime/"run.json"
    if path.exists():
        run = json.loads(path.read_text(encoding="utf-8"))
        run["sourceRefreshes"] = {
            key: value for key, value in run.get("sourceRefreshes", {}).items() if key not in keys}
        if run.get("sourceKey") in keys:
            del run["sourceKey"]  # or the refresh history would be rebuilt from it
        path.write_text(json.dumps(run, indent=2) + "\n", encoding="utf-8")
