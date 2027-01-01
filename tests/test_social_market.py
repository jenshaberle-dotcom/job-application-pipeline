"""Synthetic checks for the public market boundary, loss counters and retention."""
import json
import sqlite3
from unittest import TestCase
from unittest.mock import patch

from src.search_intelligence import social_market as m, social_transport as t
from src.search_intelligence.social_preview import preview_payload, save_review
from src.search_intelligence.social_search import now


def place(town='Hannover',postcode='30159'):
    return dict(adresse=dict(ort=town,plz=postcode,region='NIEDERSACHSEN',land='DEUTSCHLAND'))


def row(ref='ref',**overrides):
    fields=dict(referenznummer=ref,stellenangebotsTitel='Sozialarbeiter/in',firma='Verein',
                stellenlokationen=[place()],stellenangebotsart='ARBEIT')
    return {**fields,**overrides}


class MarketTests(TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.cursor=m.resume(self.db)
        self.stats={}

    @patch.object(t, 'ba_authorized', new=lambda: True)  # Offline response fixtures
    def run_market(self,read):
        self.stats={}
        with patch.object(m,'read_page',side_effect=read):
            return m.collect('client',cursor=self.cursor,stats=self.stats,progress=lambda phase: None)

    def test_workplace_postal_evidence_is_reference_specific(self):
        def signal(postal,until):
            from datetime import date,timedelta
            period={'bis':(date.today()+timedelta(days=until)).isoformat()}
            return m.classify(row(stellenlokationen=[place(postcode=postal)],
                                  veroeffentlichungszeitraum=period),'Sozialarbeit','Hannover',1)[1]
        first=signal('30159',30)
        self.assertEqual(dict(first.sensor_fields)['Arbeitsort-PLZ'],'30159')
        for other in [signal('30161',30),signal('30159',31),signal(None,30)]:
            fields=dict(m.combine(first,other).sensor_fields)
            self.assertEqual(fields['Sensorabgleich'],'Widerspruch')
        combined=m.combine(first,first)
        self.assertNotIn('Sensorabgleich',dict(combined.sensor_fields))
        multi=m.classify(row(stellenlokationen=[place(),place(postcode='30161')]),
                         'Sozialarbeit','Hannover',1)[1]
        self.assertNotIn('Arbeitsort-PLZ',dict(multi.sensor_fields))

    def test_bounded_pages_and_resumption(self):
        calls=[]
        def read(reader,key,term,town,page):
            calls.append((term,town,page))
            if term==t.BA_TERMS[0] and town=='Hannover':
                return [row(str((page-1)*100+i)) for i in range(100)],1000
            return [],0
        signals=self.run_market(read)
        self.assertEqual(len(calls),12)
        self.assertEqual(len(signals),400)
        self.assertIn(('Sozialarbeit','Neustadt am Rübenberge',1),calls)
        self.assertIn(('Sozialarbeit','Stadthagen',1),calls)
        self.assertEqual(self.cursor['next']['Sozialarbeit|Hannover'],5)
        m.checkpoint(self.db,self.cursor,self.stats,now())
        self.cursor=m.resume(self.db)
        self.run_market(read)
        self.assertEqual(calls[12],('Sozialarbeit','Hannover',5))
        self.assertFalse(set(calls[6:12]) & set(calls[18:24]))

    def test_counted_filter_stages_and_idempotence(self):
        samples=[row('new'),row('new'),row('other'),row('other',firma='Fremd'),
                 row('wrong',stellenangebotsart='AUSBILDUNG'),row('none',firma=None),
                 row('wrong-town',stellenlokationen=[place('Celle','29221')]),
                 row('conflict',stellenlokationen=[place('Hannover','29221')]),
                 row('tech',stellenangebotsTitel='Programmierer'),
                 row('old',veroeffentlichungszeitraum={'bis':'2000-01-01'}),
                 row('several',stellenlokationen=[place('Stadthagen','31655'),place()])]
        signals=self.run_market([(samples,len(samples))]+[([],0)]*11)
        self.assertEqual([ref for ref,_ in signals],['new','several'])
        self.assertEqual(self.stats['multi'],1)
        self.assertEqual(self.stats['raw'],sum(self.stats[k] for k in m.REASONS)+len(signals))
        for k in m.REASONS:
            self.assertEqual(self.stats[k],2 if k=='conflict' else 1)
        self.assertEqual(len(m.store(self.db,signals,now(),self.stats)),1)
        m.store(self.db,signals,now(),self.stats)
        self.assertEqual(len(preview_payload(self.db)['job_readiness']),2)

    def test_prior_evidence_and_exclusions_remain(self):
        sig=m.classify(row(),'Jugendhilfe','Hannover',1)[1]
        for ref in ('hold','excluded','mismatch'):
            save_review(self.db,'BA',ref,sig,now(),'prior',excluded=ref=='excluded')
        different=m.Signal('Fremd','Beratung','Hannover')
        before=self.db.execute('select * from social_reviews').fetchall()
        work=m.store(self.db,[('hold',sig),('excluded',sig),('mismatch',different)],now(),self.stats)
        self.assertFalse(work)
        self.assertEqual(self.stats['changed'],1)
        self.assertEqual(before,self.db.execute('select * from social_reviews').fetchall())

    def test_partial_failure_retains_previous_page_and_stops(self):
        signals=self.run_market([([row()],1),t.Blocked('access restriction')])
        self.assertEqual(len(signals),1)
        self.assertEqual(len(self.stats['pages']),2)
        self.assertEqual(self.stats['errors'],1)

    def test_location_pairs_and_specialisms(self):
        for town,postcode in [('Neustadt am Rübenberge','31535'),('Langenhagen, Han','30851'),
                              ('Bückeburg','31675'),('Rinteln','31737')]:
            for term in t.BA_TERMS:
                result=m.classify(row(stellenlokationen=[place(town,postcode)],
                                      stellenangebotsTitel=term),term,town,1)
                self.assertIsInstance(result,tuple,(town,term))
        for loc in (place('Neustadt','31535'),place('Burgdorf','38272'),place('Garbsen','30159')):
            self.assertIsInstance(m.classify(row(stellenlokationen=[loc]),'Sozialarbeit','Hannover',1),str)

    def test_key_never_leaves_fixed_sensor(self):
        url=t.ba_url('Sozialpädagogik','Hannover',2)
        self.assertTrue(t.ba_endpoint(url))
        with patch.object(t,'PinnedHTTPS') as https:
            for bad in (url.replace('rest.','proxy.'),url+'&q=x',url.replace('page=2','page=0'),
                        url.replace('size=100','size=500'),url.replace('umkreis=50','umkreis=80'),
                        url.replace('angebotsart=1','angebotsart=2'),url.replace('https:','http:')):
                self.assertRaises(t.Blocked,t.Reader([bad]).read,bad,api_key='fixture')
            https.assert_not_called()

    def test_wrong_page_and_town_fail_closed(self):
        reader=t.Reader([])
        target=t.ba_url('Sozialarbeit','Hannover',1)
        for page,town in [(2,'Hannover'),(1,'Hannover, USA')]:
            data=dict(ergebnisliste=[row()],maxErgebnisse=1,size=100,page=page,woOutput=dict(bereinigterOrt=town))
            with patch.object(reader,'read',return_value=(target,json.dumps(data))):
                self.assertRaises(ValueError,m.read_page,reader,'client','Sozialarbeit','Hannover',1)

    def test_explicit_zero_without_list_is_valid_but_missing_nonempty_list_is_not(self):
        reader=t.Reader([])
        target=t.ba_url('Elternberatung','Hannover',1)
        data=dict(maxErgebnisse=0,size=100,page=1,woOutput=dict(bereinigterOrt='Hannover'))
        with patch.object(reader,'read',return_value=(target,json.dumps(data))):
            self.assertEqual(m.read_page(reader,'client','Elternberatung','Hannover',1),([],0))
        data['maxErgebnisse']=1
        with patch.object(reader,'read',return_value=(target,json.dumps(data))):
            self.assertRaises(ValueError,m.read_page,reader,'client','Elternberatung','Hannover',1)

    def test_same_reference_multiple_search_locations_kept_for_review_only(self):
        samples=[row(),row(stellenlokationen=[place('Neustadt am Rübenberge','31535')]),
                 row(stellenlokationen=[place('Lehrte bei Hannover','31275')])]
        signals=self.run_market([([item],1) for item in samples]+[([],0)]*9)
        self.assertEqual((self.stats['duplicate'],self.stats['multi'],self.stats['neustadt']),(2,1,1))
        self.assertEqual(self.stats['conflict'],0)
        self.assertFalse(m.store(self.db,signals,now(),self.stats))
        self.assertFalse(m.store(self.db,[m.classify(row(),'Sozialarbeit','Hannover',1)],now(),self.stats))
        job,=preview_payload(self.db)['job_readiness']
        self.assertEqual(job['product_readiness_status'],'review')
        self.assertEqual(job['source_details']['BA-Suche']['Mehrere Arbeitsorte'],
                         'Hannover · Lehrte · Neustadt am Rübenberge')
        self.assertIsNone(job['source_url'])

    def test_note_bound_to_prior_observation_is_protected(self):
        from src.search_intelligence import social_fit
        signals=[m.classify(row(),'Sozialarbeit','Hannover',1)]
        m.store(self.db,signals,now(),self.stats)
        job,=social_fit.enrich(self.db,preview_payload(self.db))['job_readiness']
        social_fit.store(self.db,dict(key=job['local_key'],values=dict(social_fit.FACTS,note='fixture')))
        self.assertFalse(m.store(self.db,signals,now(),self.stats))
        saved,=social_fit.enrich(self.db,preview_payload(self.db))['job_readiness']
        self.assertEqual(saved['local_facts']['note'],'fixture')
        self.assertEqual(saved['local_key'],job['local_key'])
        self.assertEqual(self.stats['retained'],1)

    def test_short_page_does_not_advance_cursor(self):
        signals=self.run_market([([row()],175)]+[([],0)]*11)
        self.assertEqual(len(signals),1)
        self.assertEqual(self.stats['errors'],1)
        self.assertNotIn('Sozialarbeit|Hannover',self.cursor['next'])

    def test_count_reconciliation_and_last_success_after_error(self):
        signals=self.run_market([([row(),row('other')],2),([row(firma='Anderer Verein')],1)]+[([],0)]*10)
        self.assertEqual(sum(x['added'] for x in self.stats['pages']),len(signals))
        stamp=now()
        m.checkpoint(self.db,self.cursor,self.stats,stamp)
        self.run_market([t.Blocked('fixture')])
        m.checkpoint(self.db,self.cursor,self.stats,now())
        saved=preview_payload(self.db)['ba_market']
        self.assertEqual(saved['last_success'],stamp)
        self.assertEqual(saved['errors'],1)
        self.assertTrue(saved['stopped'])

    def test_all_public_term_area_pairs_reached_with_rotating_pages(self):
        calls=set()
        def read(reader,key,term,town,page):
            calls.add((term,town))
            return [],0
        for _ in range(4):
            self.run_market(read)
            self.assertEqual(len(self.stats['pages']),12)
            m.checkpoint(self.db,self.cursor,self.stats,now())
            self.cursor=m.resume(self.db)
        self.assertEqual(calls,set(t.BA_ROUTES))

    def test_cursor_is_not_a_search_or_credential_input(self):
        bad={'offset':0,'next':{'foreign|Hannover':2,'Sozialarbeit|Hannover':1000,
                               'Jugendhilfe|Stadthagen':True,'Elternberatung|Hannover':2}}
        m.checkpoint(self.db,bad,{},now())
        self.assertEqual(m.resume(self.db),{'offset':0,'next':{'Elternberatung|Hannover':2}})

    def test_two_queues_resume_without_replaying_completed_pages(self):
        calls=[]
        def read(reader,key,term,town,page):
            calls.append((term,town,page))
            if (term,town) in (m.BASE[0],m.VARIANTS[0]):
                return [row(str(i)) for i in range(100)],10000
            return [],0
        for _ in range(2):
            self.run_market(read)
            m.checkpoint(self.db,self.cursor,self.stats,now())
            self.cursor=m.resume(self.db)
        self.assertEqual(len(set(calls)),24)
        self.assertEqual(calls[12:14],[(*m.BASE[0],5),(*m.VARIANTS[0],2)])
        self.assertEqual({pair[:2] for pair in calls[18:]},set(m.VARIANTS[6:12]))
        self.assertEqual(self.stats['pending'],2)
        self.assertEqual(self.stats['remaining'],len(m.ROUTES)-13)

    def test_legacy_checkpoint_recovers_only_proven_completions(self):
        self.run_market(lambda *args: ([],0))
        pages=self.stats['pages']
        pages[0]['error']='failed'
        self.cursor.pop('done')
        m.checkpoint(self.db,self.cursor,self.stats,now())
        self.cursor=m.resume(self.db)
        self.assertEqual(len(self.cursor['done']),11)
        self.run_market(lambda *args: ([],0))
        actual=[(p['term'],p['town']) for p in self.stats['pages']]
        self.assertEqual(actual[0],m.BASE[0])
        self.assertFalse(set(actual)&{(p['term'],p['town']) for p in pages[1:]})

    def test_rotation_closes_without_filler_and_requires_explicit_new_cycle(self):
        from src.search_intelligence.social_search import acquire
        calls=[]
        def read(reader,key,term,town,page):
            calls.append((term,town,page))
            return [],0
        for remaining in (24,12,0):
            self.run_market(read)
            self.assertEqual(self.stats['remaining'],remaining)
            m.checkpoint(self.db,self.cursor,self.stats,now())
            self.cursor=m.resume(self.db)
        self.assertEqual(len(set(calls)),36)
        with patch.object(m,'read_page') as blocked,self.assertRaises(ValueError):
            acquire(self.db,None,lambda _:None,continuation=True)
        blocked.assert_not_called()

    @patch('src.search_intelligence.social_transport.ba_authorized', new=lambda: True)  # Historical fixture only
    def test_followup_inserts_once_without_changing_prior_observation(self):
        from src.search_intelligence import social_fit, social_search
        sig=m.classify(row(),'Sozialarbeit','Hannover',1)
        m.store(self.db,[sig],now(),{})
        job,=social_fit.enrich(self.db,preview_payload(self.db))['job_readiness']
        social_fit.store(self.db,dict(key=job['local_key'],values=dict(social_fit.FACTS,note='fixture',review='interesting')))
        previous=self.db.execute("SELECT * FROM social_reviews").fetchone()
        cursor=dict(offset=0,next={},done=list(m.ROUTES)[1:])
        m.checkpoint(self.db,cursor,{},now())
        with patch.object(m,'read_page',return_value=([row(),row('second')],2)) as read, \
                patch.object(social_search,'import_preview') as census, patch.object(social_search,'Portal') as portal:
            result=social_search.acquire(self.db,None,lambda _:None,continuation=True)
        read.assert_called_once()
        census.assert_not_called()
        portal.assert_not_called()
        stats=result['market']
        self.assertEqual((stats['remaining'],stats['attempted'],stats['stored'],stats['retained']),(0,0,2,1))
        self.assertEqual(stats['inserted_areas'],{'Region Hannover':1})
        self.assertEqual(stats['pages'][0]['inserted'],1)
        self.assertEqual(previous,self.db.execute("SELECT * FROM social_reviews WHERE ref='ref'").fetchone())
        jobs=social_fit.enrich(self.db,preview_payload(self.db))['job_readiness']
        self.assertEqual([(j['local_key'],j['local_facts']['review']) for j in jobs if j['local_facts']['note']],
                         [(job['local_key'],'interesting')])

    @patch('src.search_intelligence.social_transport.ba_authorized', new=lambda: True)  # Historical fixture only
    def test_http_continue_is_bodyless_local_and_rate_limited(self):
        from http.client import HTTPResponse
        from socket import create_connection
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from threading import Thread
        from scripts.social_preview_server import server
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'assets').mkdir()
            db=root/'market.sqlite3'
            db.touch()
            with server(root,db) as srv, patch.object(m,'read_page',return_value=([],0)) as read:
                Thread(target=srv.serve_forever,daemon=True).start()
                host='127.0.0.1:'+str(srv.server_port)
                def request(body='',origin='http://'+host,path='continue'):
                    # Header rejection may race a separate body write on Windows.
                    raw = (f'POST /api/v1/product-v1/{path} HTTP/1.1\r\nHost: {host}\r\n'
                           f'Origin: {origin}\r\nX-JAP-Action: continue\r\n'
                           f'Content-Length: {len(body)}\r\nConnection: close\r\n\r\n{body}')
                    with create_connection(srv.server_address,timeout=5) as sock:
                        sock.sendall(raw.encode('ascii'))
                        with HTTPResponse(sock) as response:
                            response.begin()
                            response.read()
                            self.assertEqual(sock.recv(1),b'')
                            return response.status
                try:
                    self.assertEqual(request(body='{}'),403)
                    self.assertEqual(request(origin='https://other.example'),403)
                    self.assertEqual(request(path='continue?page=2'),403)
                    self.assertEqual(request(),409)
                    read.assert_not_called()
                    seed=sqlite3.connect(db)
                    try:
                        m.resume(seed)
                        m.checkpoint(seed,dict(offset=0,next={'Sozialarbeit|Hannover':2},
                                              done=list(m.ROUTES)[1:]),{},now())
                    finally:
                        seed.close()
                    self.assertEqual(request(),200)
                    self.assertEqual(request(),429)
                    read.assert_called_once()
                    self.assertEqual(read.call_args.args[-3:],('Sozialarbeit','Hannover',2))
                finally:
                    srv.shutdown()
