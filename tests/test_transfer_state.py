import hashlib
import importlib.util
import json
from pathlib import Path
import pytest

spec=importlib.util.spec_from_file_location('transfer_state',Path(__file__).resolve().parents[1]/'tools/transfer_state.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)

def setup(tmp):
    snapshot=tmp/'snapshot';diag=tmp/'diagnostics'
    values={'jobs.json':[{'id':'stable','firstSeenAt':'2020-01-01'}],
            'jobs.ttl':'fixture RDF','run.json':{'sourceRefreshes':{'one':'2026-01-01'}},
            'identity-history.json':{'records':{'stable':{'firstSeenAt':'2020-01-01'}}}}
    hashes={}
    for name,value in values.items():
        p=snapshot/'data/jobs'/name;p.parent.mkdir(parents=True,exist_ok=True)
        p.write_text(value if isinstance(value,str) else json.dumps(value));hashes['data/jobs/'+name]=m.digest(p)
        if name in ('jobs.json','run.json'):
            diag.mkdir(exist_ok=True);(diag/name).write_bytes(p.read_bytes())
    (snapshot/'snapshot.json').write_text(json.dumps({'schemaVersion':2,'dataset':'jobs','snapshotId':'fixture','files':hashes}))
    (diag/'sources').mkdir();(diag/'sources/one.json').write_text('[{"id":"stable"}]')
    return snapshot,diag

def test_transfer_and_restore_are_byte_exact(tmp_path):
    s,d=setup(tmp_path);a=tmp_path/'new';b=tmp_path/'rollback'
    first=m.transfer(s,d,a);second=m.transfer(s,a,b)
    assert first==second
    for name,digest in first['files'].items():assert m.digest(b/name)==digest

@pytest.mark.parametrize('fault',['checksum','wrong-run','identity','missing','symlink'])
def test_reject_before_install(tmp_path,fault):
    s,d=setup(tmp_path)
    if fault=='checksum':(s/'data/jobs/identity-history.json').write_text('{}')
    if fault=='wrong-run':(d/'run.json').write_text('{}')
    if fault=='identity':(d/'jobs.json').write_text('[]')
    if fault=='missing':(d/'sources/one.json').unlink()
    if fault=='symlink':
        (d/'sources/one.json').unlink();(d/'sources/one.json').symlink_to(d/'jobs.json')
    with pytest.raises(ValueError):m.transfer(s,d,tmp_path/'new')
    assert not (tmp_path/'new').exists()

def test_existing_runtime_is_never_overwritten(tmp_path):
    s,d=setup(tmp_path);target=tmp_path/'runtime';target.mkdir();(target/'sentinel').write_text('keep')
    with pytest.raises(ValueError):m.transfer(s,d,target)
    assert (target/'sentinel').read_text()=='keep'


def test_documented_marker_preserves_history_and_is_reported(tmp_path):
    s,d=setup(tmp_path)
    value={'sourceRefreshes':{'one':'2026-01-01',**m.RECOVERY_MARKERS}}
    for p in [s/'data/jobs/run.json',d/'run.json']:p.write_text(json.dumps(value))
    manifest=m.read(s/'snapshot.json');manifest['files']['data/jobs/run.json']=m.digest(s/'data/jobs/run.json')
    (s/'snapshot.json').write_text(json.dumps(manifest))
    report=m.transfer(s,d,tmp_path/'new')
    assert report['recognizedRecoveryMarkers']==m.RECOVERY_MARKERS
    assert (tmp_path/'new/run.json').read_bytes()==(s/'data/jobs/run.json').read_bytes()
