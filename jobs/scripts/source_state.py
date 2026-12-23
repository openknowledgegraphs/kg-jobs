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

# A source's dataset address is a prefix and its key. The second form is from before Task 40.
DATASET_PREFIXES = (
    "https://openknowledgegraphs.com/jobs/source/",
    "https://openknowledgegraphs.com/prototypes/kg-jobs/source/",
)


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
        run = json.loads(path.read_text(encoding="utf-8"))
        history = run.get("sourceRefreshes", {})
    except (ValueError, OSError, AttributeError) as exc:
        raise SourceStateError("saved run.json cannot be read") from exc
    if not isinstance(history, dict):
        raise SourceStateError("saved sourceRefreshes is not an object")
    # The collector also counts this older record as a refresh (enforce_refresh_interval).
    key, retrieved = run.get("sourceKey"), run.get("retrievedAt")
    if isinstance(key, str) and key and isinstance(retrieved, str) and retrieved:
        history = {key: retrieved, **history}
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
    """Drop everything a staged runtime saved about retired sources."""
    if not keys:
        return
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
        _write(path, run)

    # Other sources' jobs, and the history of past jobs, can name a retired source too.
    datasets = {prefix + key for prefix in DATASET_PREFIXES for key in keys}
    for path in [runtime/"jobs.json", *sorted((runtime/"sources").glob("*.json"))]:
        if path.exists():
            rows = json.loads(path.read_text(encoding="utf-8"))
            kept = [_without(row, datasets) for row in rows if row.get("sourceDataset") not in datasets]
            if kept != rows:
                _write(path, kept)
    path = runtime/"identity-history.json"
    if path.exists():
        history = json.loads(path.read_text(encoding="utf-8"))
        records = {}
        for key, record in history["records"].items():
            left = _without(record, datasets)
            # A record without any occurrence cannot be merged with a later job.
            if left == record or left.get("sourceOccurrences"):
                records[key] = left
        if records != history["records"]:
            _write(path, {**history, "records": records})


def _without(record, datasets):
    """Return a saved job without the occurrences that come from these datasets."""
    occurrences = record.get("sourceOccurrences")
    if not occurrences:
        return record
    left = [row for row in occurrences if row.get("sourceDataset") not in datasets]
    if len(left) == len(occurrences):
        return record
    counted = {"sourceOccurrenceCount": len(left)} if "sourceOccurrenceCount" in record else {}
    return {**record, "sourceOccurrences": left, **counted}


def _write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
