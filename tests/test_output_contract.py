import copy
import json
from pathlib import Path
import subprocess
import sys

import pytest
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import RDF
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import kg_jobs_contract as c


def runtime(root):
    root.mkdir()
    rows = [{'id': 'fixture', 'title': 'Engineer', 'description': 'Python required.',
             'active': True, 'firstSeenAt': '2026-12-01T00:00:00Z'}]
    c.write(root/'jobs.json', rows)
    g = Graph(); owner = URIRef('https://openknowledgegraphs.com/jobs/live/job/fixture')
    g.add((owner, RDF.type, c.SCHEMA.JobPosting))
    for key, pred in [('id', c.SCHEMA.identifier), ('title', c.SCHEMA.title), ('description', c.SCHEMA.description)]:
        g.add((owner, pred, Literal(rows[0][key])))
    g.serialize(root/'jobs.ttl', format='turtle')
    c.write(root/'run.json', {'runId': 'fixture-run', 'retrievedAt': '2026-12-01T00:00:00Z', 'sourceRefreshes': {'fixture': '2026-12-01T00:00:00Z'}, 'private': 'not exported'})
    c.write(root/'identity-history.json', {'schemaVersion': 1, 'records': {'fixture': {'firstSeenAt': rows[0]['firstSeenAt']}}})
    c.write(root/'nightly-run.json', {'sourceResults': [{'sourceKey': 'fixture', 'status': 'retained-last-good',
        'error': 'secret URL must not escape', 'rawPayload': 'private'}]})
    c.write(root/'input-provenance.json', {'schemaVersion': '2', 'producerRepository': c.INPUT_PRODUCER,
        'producerCommit': 'a'*40, 'generationId': 'catalog-1', 'files': {}})
    c.write(root/'raw/private.json', {'secret': 'not exported'})
    return root


def request(m, commit):
    return {**{k: m[k] for k in ('producerRepository', 'code', 'snapshotId', 'inputCatalog')},
            'ref': c.REF, 'commit': commit}


def reseal(root):
    m = c.read(root/'snapshot.json')
    m['files'] = {p: c.checksum(root/p) for p in c.FILES}
    m['effectiveDigest'] = c.digest(m['files']); m.pop('snapshotId')
    m['snapshotId'] = c.digest(m); c.write(root/'snapshot.json', m)
    return m


def test_public_bundle_preserves_identity_and_retained_freshness(tmp_path):
    r = runtime(tmp_path/'runtime'); b = tmp_path/'bundle'
    m = c.seal(r, b, 'b'*40)
    assert c.verify(b) == m
    assert c.read(b/'data/jobs/jobs.json') == c.read(r/'jobs.json')
    assert m['sourceRetrievedAt'] == '2026-12-01T00:00:00Z'
    assert m['sourceHealth'][0]['status'] == 'retained-last-good'
    assert m['sourceHealth'][0]['completeSourceSnapshot'] is None
    assert 'secret URL' not in (b/'data/jobs/run.json').read_text()
    assert not (b/'raw').exists()
    assert set(m['files']) == c.FILES


@pytest.mark.parametrize('change', ['tamper', 'extra', 'missing', 'schema', 'producer', 'mutable', 'symlink', 'rdf', 'duplicate', 'count', 'freshness', 'health', 'input'])
def test_rejects_invalid_outputs(tmp_path, change):
    b=tmp_path/'bundle'; c.seal(runtime(tmp_path/'runtime'), b, 'b'*40)
    m=c.read(b/'snapshot.json')
    if change=='tamper': (b/'data/jobs/jobs.json').write_text('[]')
    elif change=='extra': c.write(b/'raw/response.json', {})
    elif change=='missing': (b/'data/jobs/jobs.ttl').unlink()
    elif change=='schema': m['schemaVersion']=99
    elif change=='producer': m['producerRepository']='attacker/jobs'
    elif change=='mutable': m['code']='main'
    elif change=='symlink':
        p=b/'data/jobs/jobs.json'; p.unlink(); p.symlink_to(tmp_path/'runtime/jobs.json')
    elif change=='rdf':
        rows=c.read(b/'data/jobs/jobs.json'); rows[0]['description']='Different evidence'; c.write(b/'data/jobs/jobs.json',rows); m=reseal(b)
    elif change=='duplicate':
        rows=c.read(b/'data/jobs/jobs.json'); c.write(b/'data/jobs/jobs.json',rows*2); m=reseal(b);m['recordCount']=2
    elif change=='count': m['recordCount']=12
    elif change=='freshness': m['sourceRetrievedAt']='2026-12-02T00:00:00Z'
    elif change=='health':
        run=c.read(b/'data/jobs/run.json');run['sourceHealth'][0]['status']='success';c.write(b/'data/jobs/run.json',run);m=reseal(b)
    elif change=='input': m['inputCatalog']['generationId']='wrong'
    if change not in {'tamper','extra','missing','symlink'}:
        m.pop('snapshotId',None);m['snapshotId']=c.digest(m);c.write(b/'snapshot.json',m)
    with pytest.raises((ValueError, KeyError)): c.verify(b)


@pytest.mark.parametrize('key,value', [('code','c'*40),('snapshotId','0'*64),('inputCatalog',{}),('producerRepository','other/jobs')])
def test_requires_reviewed_pins(tmp_path,key,value):
    b=tmp_path/'bundle';m=c.seal(runtime(tmp_path/'runtime'), b, 'b'*40)
    pin=request(m,'c'*40);pin[key]=value
    with pytest.raises(ValueError): c.verify(b,pin)


def test_store_fetch_duplicate_and_out_of_order_offline(tmp_path, monkeypatch):
    remote=tmp_path/'remote.git';subprocess.run(['git','init','--bare','-q',str(remote)],check=True)
    monkeypatch.setattr(c,'URL',str(remote))
    r=runtime(tmp_path/'runtime');b=tmp_path/'b1';m=c.seal(r,b,'b'*40)
    commit=c.store_snapshot(b);pin=request(m,commit)
    c.fetch_snapshot(pin,tmp_path/'download')
    previous={'producerRepository':c.PRODUCER,'commit':commit,'createdAt':m['createdAt']}
    c.fetch_snapshot(pin,tmp_path/'duplicate',previous)
    assert c.read(tmp_path/'duplicate/snapshot.json')==m
    b2=tmp_path/'b2';m2=c.seal(r,b2,'b'*40,commit);commit2=c.store_snapshot(b2)
    c.fetch_snapshot(request(m2,commit2),tmp_path/'newer',previous)
    with pytest.raises(ValueError,match='stale'): c.fetch_snapshot(pin,tmp_path/'old',previous)
    with pytest.raises(ValueError,match='head changed'): c.store_snapshot(b)
    # A separate root commit simulates a rewritten producer branch.
    b3=tmp_path/'b3';m3=c.seal(r,b3,'b'*40)
    c.git(remote,'update-ref','-d',c.REF)
    rewritten=c.store_snapshot(b3)
    with pytest.raises(ValueError,match='rewritten'): c.fetch_snapshot(request(m3,rewritten),tmp_path/'rewritten',previous)


def test_unknown_ref_rejected_before_network(tmp_path):
    with pytest.raises(ValueError, match='Untrusted'):
        c.fetch_snapshot({'producerRepository':c.PRODUCER,'ref':'refs/heads/main'}, tmp_path/'out')
