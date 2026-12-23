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
