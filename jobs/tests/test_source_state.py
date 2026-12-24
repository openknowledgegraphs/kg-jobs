import json
import sys
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import source_state
from source_state import SourceStateError, check_saved_state, has_last_good, missing_sources, RECOVERY_MARKERS


def test_timestamp_alone_is_not_retained_state(tmp_path):
    (tmp_path/'run.json').write_text(json.dumps({'sourceRefreshes':{'one':'2026-01-01'}}))
    assert missing_sources(tmp_path)==['one']
    assert not has_last_good(tmp_path,'one')
    (tmp_path/'sources').mkdir();p=tmp_path/'sources/one.json'
    p.write_text('[]')
    assert has_last_good(tmp_path,'one')
    assert missing_sources(tmp_path)==[]
    p.write_text('{}')
    assert not has_last_good(tmp_path,'one')


def test_only_proven_marker_is_exempt(tmp_path):
    (tmp_path/'run.json').write_text(json.dumps({'sourceRefreshes':RECOVERY_MARKERS}))
    assert missing_sources(tmp_path)==[]
    (tmp_path/'run.json').write_text(json.dumps({'sourceRefreshes':{'retained-multi-source-recovery':'2026-12-13'}}))
    assert missing_sources(tmp_path)==['retained-multi-source-recovery']


def test_symlink_is_not_retained_state(tmp_path):
    (tmp_path/'sources').mkdir();p=tmp_path/'data';p.write_text('[]')
    (tmp_path/'sources/one.json').symlink_to(p)
    assert not has_last_good(tmp_path,'one')


def saved(folder, run, *keys):
    (folder/'sources').mkdir()
    for key in keys:
        (folder/'sources'/(key+'.json')).write_text('[]')
    (folder/'run.json').write_text(run if isinstance(run, str) else json.dumps(run))


def test_state_of_registered_sources_passes(tmp_path):
    assert check_saved_state(tmp_path/'new', ['one']) == []
    saved(tmp_path, {'sourceRefreshes': {'one': 'x', **RECOVERY_MARKERS}}, 'one')
    assert check_saved_state(tmp_path, ['one', 'never-fetched']) == []


@pytest.mark.parametrize('run,keys,message', [
    ({'sourceRefreshes': {'gone': 'x'}}, [], 'unregistered sources: gone'),
    ({'sourceRefreshes': {}}, ['gone'], 'unregistered sources: gone'),
    # Any other date is not the one known recovery.
    ({'sourceRefreshes': {'retained-multi-source-recovery': '2026-12-13'}}, [], 'unregistered'),
    ({'sourceRefreshes': {'one': 'x'}}, [], 'no valid saved file: one'),
    # Older state names its last refresh only this way.
    ({'sourceKey': 'one', 'retrievedAt': 'x'}, [], 'no valid saved file: one'),
    ({'sourceKey': 'gone', 'retrievedAt': 'x'}, [], 'unregistered sources: gone'),
    ({'sourceRefreshes': ['one']}, [], 'not an object'), ('[]', [], 'cannot be read'), ('{', [], 'cannot be read')])
def test_lost_or_unknown_state_is_refused(tmp_path, run, keys, message):
    saved(tmp_path, run, *keys)
    with pytest.raises(SourceStateError, match=message):
        check_saved_state(tmp_path, ['one'])


def test_retired_sources_are_returned_while_state_remains(tmp_path, monkeypatch):
    monkeypatch.setattr(source_state, 'RETIRED_SOURCES', {'old': 'reason', 'older': 'reason'})
    saved(tmp_path, {'sourceRefreshes': {'one': 'x', 'old': 'x'}}, 'one')
    assert check_saved_state(tmp_path, ['one']) == ['old']
    with pytest.raises(SourceStateError, match='both registered and retired: old'):
        check_saved_state(tmp_path, ['one', 'old'])


NEW, OLD = source_state.DATASET_PREFIXES


def row(ident, *datasets):
    return {'id': ident, 'sourceDataset': datasets[0], 'sourceOccurrenceCount': len(datasets),
            'sourceOccurrences': [{'sourceDataset': value} for value in datasets]}


def test_forgetting_a_source_keeps_what_other_sources_said(tmp_path):
    saved(tmp_path, {'sourceRefreshes': {'one': 'x', 'old': 'x'}, 'sourceKey': 'old'}, 'one', 'old')
    # 'older' is another source, although its address starts the same way.
    rows = [row('a', NEW+'one', NEW+'old', OLD+'old'), row('b', NEW+'older')]
    records = {'shared': row('shared', OLD+'old', OLD+'one'), 'only': row('only', NEW+'old')}
    (tmp_path/'sources/one.json').write_text(json.dumps(rows))
    (tmp_path/'jobs.json').write_text(json.dumps([*rows, row('c', NEW+'old')]))
    (tmp_path/'identity-history.json').write_text(json.dumps({'schemaVersion': 1, 'records': records}))
    before = {path: path.read_bytes() for path in tmp_path.rglob('*.json')}

    source_state.forget_sources(tmp_path, [])
    assert {path: path.read_bytes() for path in tmp_path.rglob('*.json')} == before

    source_state.forget_sources(tmp_path, ['old'])
    left = [row('a', NEW+'one'), row('b', NEW+'older')]
    assert json.loads((tmp_path/'sources/one.json').read_text()) == left
    assert json.loads((tmp_path/'jobs.json').read_text()) == left
    history = json.loads((tmp_path/'identity-history.json').read_text())
    assert history['schemaVersion'] == 1 and list(history['records']) == ['shared']
    assert history['records']['shared']['sourceOccurrences'] == [{'sourceDataset': OLD+'one'}]
    assert not (tmp_path/'sources/old.json').exists()
    assert json.loads((tmp_path/'run.json').read_text()) == {'sourceRefreshes': {'one': 'x'}}
