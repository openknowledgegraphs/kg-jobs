"""Store the recorded nights compactly, and list where two runs differ.

A night mostly repeats the night before (the run through the production command
repeats the night at the same time), and ``jobs.json`` mostly repeats the
per-source snapshots. The file keeps only what changed; ``unpack`` restores all
of it before anything is compared.

To review a new recording, list what changed, by night, file, job and field:
python tests/parity/baseline.py OLD.json NEW.json
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASELINE = HERE / "baseline.json"
EXPECTED = HERE / "expected_differences.json"
ROWS = "jobs.json"
MISSING = "<missing>"


def same(old, new) -> bool:
    """Equal in value and type at every depth: 1, 1.0 and true all differ."""

    if type(old) is not type(new):
        return False
    if isinstance(old, dict):
        return old.keys() == new.keys() and all(same(old[key], new[key]) for key in old)
    if isinstance(old, list):
        return len(old) == len(new) and all(map(same, old, new))
    return old == new


def change(old, new):
    """What turns ``old`` into ``new``; dictionaries are compared key by key."""

    if not (isinstance(old, dict) and isinstance(new, dict)):
        return {"is": new}
    return {
        "drop": sorted(old.keys() - new.keys()),
        "keys": {key: change(old.get(key), value) for key, value in new.items()
                 if key not in old or not same(old[key], value)},
    }


def apply(old, delta):
    if "is" in delta:
        return delta["is"]
    kept = {key: value for key, value in old.items() if key not in delta["drop"]}
    return {**kept, **{key: apply(old.get(key), inner)
                       for key, inner in delta["keys"].items()}}


def _snapshot_rows(state: dict) -> dict:
    return {key: row for name, value in sorted(state.items())
            if name.startswith("sources/") and "rows" in value
            for key, row in value["rows"].items()}


def pack(result: dict) -> dict:
    packed, before, states = [], {}, {}
    for night in [*result["nights"], result["entry"]]:
        state = dict(night["state"])
        known = _snapshot_rows(state)
        state[ROWS] = {"order": state[ROWS]["order"], "rows": {
            key: change(known.get(key), row) for key, row in state[ROWS]["rows"].items()}}
        before = states.get(night["at"], before)
        packed.append({**night, "state": change(before, state)})
        before = states[night["at"]] = state
    return {**result, "nights": packed[:-1], "entry": packed[-1]}


def unpack(packed: dict) -> dict:
    nights, before, states = [], {}, {}
    for night in [*packed["nights"], packed["entry"]]:
        before = apply(states.get(night["at"], before), night["state"])
        states[night["at"]] = before
        state, known = dict(before), _snapshot_rows(before)
        state[ROWS] = {"order": state[ROWS]["order"], "rows": {
            key: apply(known.get(key), delta) for key, delta in state[ROWS]["rows"].items()}}
        nights.append({**night, "state": state})
    return {**packed, "nights": nights[:-1], "entry": nights[-1]}


def differences(recorded, produced, path: str = "") -> list[tuple[str, object, object]]:
    """Every place where the two differ, as (path, recorded, produced)."""

    if same(recorded, produced):
        return []
    if isinstance(recorded, dict) and isinstance(produced, dict):
        return [row for key in sorted(recorded.keys() | produced.keys())
                for row in differences(recorded.get(key, MISSING), produced.get(key, MISSING),
                                       f"{path} > {key}" if path else key)]
    if isinstance(recorded, list) and isinstance(produced, list) \
            and len(recorded) == len(produced):
        return [row for number, pair in enumerate(zip(recorded, produced))
                for row in differences(*pair, f"{path} > {number}")]
    return [(path, recorded, produced)]


def compare(recorded: dict, produced: dict) -> list[tuple[str, object, object]]:
    """Compare two results by night. File hashes come last; they explain the least."""

    found = differences(*({"problems": side["problems"], "production command": side["entry"],
                           **{night["name"]: night for night in side["nights"]}}
                          for side in (recorded, produced)))
    return sorted(found, key=lambda row: " > bytes > " in row[0])


def unexpected(found: list[tuple], allowed: list[dict]) -> list[str]:
    """What the list of expected differences does not explain, one line each.

    An entry explains one path and one produced value, so it cannot hide a later
    change in the same place. An entry that no longer applies is reported too.
    """

    lines, unused = [], list(allowed)
    for path, old, new in found:
        entry = next((row for row in unused
                      if row["path"] == path and same(row["produced"], new)), None)
        if entry:
            unused.remove(entry)
        else:
            lines.append(f"{path}: recorded {_short(old)}, produced {_short(new)}")
    return lines + [f"expected difference did not happen: {row['path']}" for row in unused]


def dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, indent=0, sort_keys=True) + "\n"


def _short(value, limit: int = 160) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return text if len(text) <= limit else f"{text[:limit]}... ({len(text)} characters)"


if __name__ == "__main__":
    print("\n".join(unexpected(compare(*(
        unpack(json.loads(Path(name).read_text(encoding="utf-8")))
        for name in sys.argv[1:3])), [])) or "no differences")
