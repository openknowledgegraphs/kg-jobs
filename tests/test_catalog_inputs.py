import hashlib,json,sys
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'jobs/scripts'))
from catalog_inputs import FILES,PRODUCER,CatalogInputError,verify,eligible_pages


def bundle(root):
    for name in FILES:
        p=root/name;p.parent.mkdir(parents=True,exist_ok=True)
        p.write_text(json.dumps({'resource':{'Q1':'one'},'software':{}}) if name in ['data/page_qids.json','data/eligible-pages.json'] else '{}')
    manifest={'schemaVersion':'2','producerRepository':PRODUCER,'producerCommit':'a'*40,'generationId':'test-generation','files':{n:hashlib.sha256((root/n).read_bytes()).hexdigest() for n in FILES}}
    (root/'okg-input.json').write_text(json.dumps(manifest));return manifest


def test_verified_eligibility_needs_no_html_tree(tmp_path):
    bundle(tmp_path);assert eligible_pages(tmp_path)['resource']=={'Q1':'one'};assert not (tmp_path/'site').exists()

@pytest.mark.parametrize('change',['checksum','missing','extra','producer','schema','commit','eligibility','symlink'])
def test_rejects_incompatible_or_tampered_bundle(tmp_path,change):
    m=bundle(tmp_path)
    if change=='checksum':(tmp_path/'ontology.ttl').write_text('tampered')
    elif change=='missing':del m['files']['ontology.ttl']
    elif change=='extra':m['files']['../escape']='0'*64
    elif change=='producer':m['producerRepository']='untrusted/producer'
    elif change=='schema':m['schemaVersion']='99'
    elif change=='commit':m['producerCommit']='main'
    elif change=='eligibility':
        p=tmp_path/'data/eligible-pages.json';p.write_text(json.dumps({'resource':{'Q2':'unpublished'},'software':{}}));m['files']['data/eligible-pages.json']=hashlib.sha256(p.read_bytes()).hexdigest()
    elif change=='symlink':
        p=tmp_path/'ontology.ttl';p.unlink();p.symlink_to(tmp_path/'organizations.ttl')
    (tmp_path/'okg-input.json').write_text(json.dumps(m))
    with pytest.raises(CatalogInputError):verify(tmp_path)


def test_rejects_unexpected_pinned_commit(tmp_path):
    bundle(tmp_path)
    with pytest.raises(CatalogInputError):verify(tmp_path,expected_commit='b'*40)


def test_rdf_job_link_uses_pinned_okg_identity_and_page_eligibility(tmp_path):
    from catalog_mentions import load_match_index, add_catalog_mentions
    m = bundle(tmp_path)
    rdf = {'title': 'Resource Description Framework', 'aliases': ['RDF'],
           'wikidataId': 'https://www.wikidata.org/wiki/Q54872',
           'canonicalUrl': 'https://openknowledgegraphs.com/resource/resource-description-framework/'}
    values = {'data/ontologies.json': {'items': [rdf]}, 'data/software.json': {'items': []},
              'data/page_qids.json': {'resource': {'Q54872': 'resource-description-framework'}, 'software': {}},
              'data/eligible-pages.json': {'resource': {'Q54872': 'resource-description-framework'}, 'software': {}}}
    for name,value in values.items():
        (tmp_path/name).write_text(json.dumps(value))
        m['files'][name]=hashlib.sha256((tmp_path/name).read_bytes()).hexdigest()
    (tmp_path/'okg-input.json').write_text(json.dumps(m))
    policy=tmp_path/'policy.json'
    policy.write_text(json.dumps({'schemaVersion':1,'shortAcronymAllowlist':['RDF'],'denylist':[],
                                 'disambiguationOverrides':{},'reviewedAliases':{},'pageGatedAliases':{}}))
    rows=[{'id':'fixture','title':'Knowledge graph engineer','description':'Build knowledge graphs using RDF.'}]
    mentions=add_catalog_mentions(rows,load_match_index(tmp_path,policy))[0]['catalogMentions']
    assert [(v['qid'],v['canonicalUrl']) for v in mentions]==[('Q54872',rdf['canonicalUrl'])]
    assert not (tmp_path/'site').exists()  # no parent checkout or generated HTML required
    # Same identity exists in the catalog but has no verified published page.
    name='data/eligible-pages.json';(tmp_path/name).write_text(json.dumps({'resource':{},'software':{}}))
    m['files'][name]=hashlib.sha256((tmp_path/name).read_bytes()).hexdigest()
    (tmp_path/'okg-input.json').write_text(json.dumps(m))
    assert add_catalog_mentions(rows,load_match_index(tmp_path,policy))[0]['catalogMentions']==[]
