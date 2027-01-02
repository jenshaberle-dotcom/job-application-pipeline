"""Public employer PDFs are comparison evidence, not original actions."""
import json
from datetime import datetime, timezone
from email.message import Message
from time import monotonic
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import quote

from src.search_intelligence import social_discovery as d, social_handoff as hand, social_transport as t
from src.search_intelligence.social_research import Signal


class DocumentTests(TestCase):
    ref = '12345-12345678-S'
    root = 'https://testverein.de/'
    homepage = 'http://www.testverein.de'
    board = root+'stellenangebote/'
    legal = root+'impressum/'
    detail = root+'uploads/first.pdf'
    other = root+'uploads/second.pdf'
    signal = Signal('Bildungszentrum Nord','Beratung Schule','Hannover')

    def setUp(self):
        key = 'B'*43+'='
        org = self.signal.employer
        self.desc = ('Bildungszentrum Nord Beratung Schule 30 Wochenstunden Oberschule Nordstadt '
                     'Ihre Aufgaben: '+' '.join('Aufgabe'+str(i) for i in range(85))+' ist vorerst befristet.')
        self.job = {'@type':'JobPosting','url':d.SENSOR+self.ref,'title':self.signal.title,
                    'hiringOrganization':{'@type':'Organization','name':org,'sameAs':d.PROFILE+key,'logo':d.LOGO+key},
                    'identifier':{'name':org,'value':self.ref},'description':self.desc,
                    'jobLocation':{'address':{'addressLocality':'Hannover'}}}
        nav = ''.join('<a href="'+u+'">Link</a>' for u in (self.board,self.root,self.legal))
        self.pages = {d.PROFILE+key:(
            '<h1 id="agdarstellung-heading">Unternehmensdarstellung: '+org+'</h1>'
            '<a href="'+d.BACK+key+'__del__'+quote(org)+'">Jobs</a>'
            '<a id="agdarstellung-websitelink-0" href="'+self.homepage+'">Homepage</a>')}
        for url,title in ((self.board,'Offene Stellen'),(self.root,org),(self.legal,'Impressum')):
            self.pages[url]='<meta property="og:url" content="'+url.rstrip('/')+'"><h1>'+title+'</h1>'+nav
        self.pages[self.legal]+='Angaben gemäß § 5 DDG:<br>'+org+'<br>30159 Hannover'
        self.first='<h2>Beratung</h2>'+self.desc+'<a href="'+self.detail+'">Zum Stellenangebot</a>'
        self.second=self.first.replace(self.detail,self.other).replace('Nordstadt','Weststadt').replace('30 Wochen','20 Wochen')
        self.pages[self.board]+=self.second+self.first
        self.calls=[]
        self.extract=Mock(return_value=self.desc)
        self.policy='User-agent: *\nDisallow:'
        self.ba_link=self.homepage
        self.options={'public_boards':{self.ref:self.board},'extract_pdf':self.extract}

        def read(url, asset=None):
            self.calls.append(url)
            if asset=='robots':
                return url,self.policy
            if url==self.detail and asset=='vacancy-pdf':
                self.session.reader.deadline=monotonic()+3
                return url,b'%PDF-fixture'
            return url,self.pages[url]
        self.enterContext(patch.object(t.Reader,'read',side_effect=read))
        self.enterContext(patch.object(d,'unbound_search',return_value=[]))

    def run_case(self):
        url=self.job['url']
        self.pages[url]=('<link rel="canonical" href="'+url+'"><script type="application/ld+json">'
                         +json.dumps(self.job)+'</script>Befristung unbefristet <a href="'+self.ba_link+'">Home</a>')
        self.calls.clear()
        self.session=d.Session(**self.options)
        return d.discover(self.signal,self.ref,self.session)[0]

    def project(self,ev):
        row={}
        d.project(row,self.ref,datetime.now(timezone.utc).isoformat(),ev)
        return row

    def test_signed_parent_only_and_contract_conflict(self):
        ev=self.run_case()
        self.assertEqual(self.calls[-1],self.detail)
        self.assertNotIn(self.other,self.calls)
        self.assertNotIn(self.homepage,self.calls)
        self.assertNotIn(self.board,self.session.pages)
        self.assertEqual(ev['document_check']['status'],'matched')
        self.assertEqual(ev['disposition'],d.REVIEW)
        row=self.project(ev)
        self.assertNotIn('source_url',row)
        self.assertIn('Vertragswiderspruch',row['review_reason'])
        self.assertNotIn(self.detail,json.dumps(row))
        context=(self.signal,self.ref,row['parent_evidence'],d.PORTAL)
        self.calls.clear()
        hand.validate_parent(context)
        self.assertNotIn(self.detail,self.calls)
        self.pages[self.legal]=self.pages[self.legal].replace('30159 Hannover','29221 Celle')
        self.assertRaises(ValueError,hand.validate_parent,context)
        self.assertRaises(ValueError,self.project,dict(ev,disposition=d.ORIGINAL))

    def test_never_guess_or_promote_untrusted_hints(self):
        for hint in (self.detail,self.homepage,'https://other.de/jobs/','https://127.0.0.1/jobs/',
                     self.board+'?token=1',self.root+'login/',self.root+'a/../jobs/'):
            self.options['public_boards']={self.ref:hint}
            self.assertIsNone(self.run_case()['verification'])
            self.assertFalse(any('testverein.de' in u for u in self.calls))
        self.options['public_boards']={'other':self.board}
        self.assertIsNone(self.run_case()['verification'])
        self.options['public_boards']={self.ref:self.board}
        self.ba_link='http://other.de/'
        self.assertIsNone(self.run_case()['verification'])
        self.assertNotIn(self.board,self.calls)

    def test_missing_or_competing_identity_evidence(self):
        for url,old,new in (
            (self.legal,'Bildungszentrum Nord','Bildungszentrum Nord GmbH'),
            (self.root,'og:url','wrong'),(self.root,self.board,self.root+'wrong/'),
            (self.board,'<h1>','<link rel="canonical" href="https://other.de/"><h1>'),
            (self.board,'<h1>','<base href="https://other.de/"><h1>'),
            (self.board,'<h1>','<iframe src="https://other.de/"></iframe><h1>'),
            (self.board,'Offene Stellen','Captcha')):
            with self.subTest(old=old),patch.dict(self.pages):
                self.pages[url]=self.pages[url].replace(old,new)
                self.assertIsNone(self.run_case()['verification'])
                self.extract.assert_not_called()

    def test_school_or_hours_or_employer_conflict_despite_same_duties(self):
        for old,new in (('Nordstadt','Weststadt'),('Oberschule','Grundschule'),
                        ('30 Wochen','20 Wochen'),('30 Wochen','20 bis 30 Wochen'),('Bildungszentrum','Träger'),
                        ('Beratung Schule','Verwaltung'),('vorerst','bereits besetzt')):
            with self.subTest(old=old):
                self.extract.return_value=self.desc.replace(old,new)
                ev=self.run_case()
                self.assertEqual(ev['document_check']['status'],'mismatch')
                self.assertNotIn('pdf',ev['document_check'])
                self.assertNotIn('original',ev)

    def test_ambiguous_sections_never_fetch_document(self):
        self.pages[self.board]+=self.first.replace(self.detail,self.root+'uploads/new.pdf')
        ev=self.run_case()
        self.assertEqual(ev['document_check']['status'],'unclear')
        self.extract.assert_not_called()

    def test_optional_extractor_and_denied_document(self):
        self.options.pop('extract_pdf')
        self.assertEqual(self.run_case()['document_check']['status'],'manual')
        self.assertNotIn(self.detail,self.calls)
        self.options['extract_pdf']=self.extract
        self.policy+=' /uploads/'
        ev=self.run_case()
        self.assertEqual(ev['obstacle'],d.RESTRICTED)
        self.assertEqual(ev['verification'],d.PORTAL)
        self.assertNotIn(self.detail,self.calls)
        self.extract.assert_not_called()

    def test_reverse_contract_conflict_and_failed_extractor(self):
        self.extract.return_value=self.desc.replace('vorerst befristet','unbefristet')
        ev=self.run_case()
        self.assertEqual(ev['document_check']['pdf'],'unbefristet')
        self.assertIn('Vertragswiderspruch',self.project(ev)['source_warning'])
        self.extract.side_effect=OSError('unavailable')
        self.assertEqual(self.run_case()['document_check']['status'],'manual')
        self.assertEqual(self.calls.count(self.detail),1)

    def test_rejected_persisted_document(self):
        ev=self.run_case()
        ev['document_check']['url']='https://wrong.de/uploads/first.pdf'
        self.assertRaises(ValueError,self.project,ev)

    def test_normal_canonical_portal_needs_no_external_observation(self):
        self.options={}
        self.ba_link=self.board
        for url in (self.board,self.legal):
            self.pages[url]='<link rel="canonical" href="'+url+'">'+self.pages[url]
        ev=self.run_case()
        self.assertNotIn('document_route',ev)
        self.assertEqual(ev['verification'],d.PORTAL)
        self.assertEqual(ev['document_check']['status'],'manual')
        self.assertNotIn(self.detail,self.calls)
        self.assertIn('Vertragswiderspruch',self.project(ev)['source_warning'])

    def test_expired_ba_never_follows_hint(self):
        self.job['validThrough']='2000-01-01'
        self.assertIsNone(self.run_case()['verification'])
        self.assertNotIn(self.board,self.calls)

    def test_default_page_stays_strict(self):
        self.assertRaises(t.Blocked,d.Session().page,self.board)


class TransportTests(TestCase):
    url='https://verein.de/uploads/job.pdf'

    def read(self,url,body=b'%PDF-1.7\n%%EOF',mime='application/pdf',status=200,headers=()):
        response=Mock(status=status,headers=Message())
        response.headers['Content-Type']=mime
        for name,value in headers:
            response.headers[name]=value
        response.getheader.side_effect=response.headers.get
        response.read1.side_effect=[body,b'']
        session=d.Session()
        with patch.object(t,'PinnedHTTPS') as conn:
            conn.return_value.getresponse.return_value=response
            return session.request(url,'vacancy-pdf')

    def test_binary_is_bounded_and_not_redirected(self):
        self.assertIsInstance(self.read(self.url),bytes)
        for options in ({'status':302},{'mime':'text/html'},{'body':b'<html>'},
                        {'body':b'%PDF-1.7 /JavaScript %%EOF'},{'body':b'%PDF-'+b'x'*1000000+b'%%EOF'}):
            self.assertRaises(t.Blocked,self.read,self.url,**options)

    def test_ambiguous_response(self):
        for headers in ([('Content-Length','5')],[('Content-Length','5000000')],
                        [('Content-Encoding','gzip')],[('Content-Type','text/plain')],
                        [('Content-Length','5'),('Content-Length','10')]):
            self.assertRaises(t.Blocked,self.read,self.url,headers=headers)

    def test_scope(self):
        for url in ('http://verein.de/uploads/job.pdf','https://127.0.0.1/uploads/a.pdf',
                    self.url+'?token=1', self.url.replace('job','bewerben'), self.url.replace('job','%2Flogin'),
                    self.url.replace('uploads','uploads/../admin')):
            self.assertRaises(t.Blocked,self.read,url)


class BoardSignalTests(TestCase):
    def flags(self, head='', body='', header=None):
        from src.search_intelligence.social_documents import MemberBoard, board_signals
        url = 'https://organisation.de/jobs/'
        doc = MemberBoard(url, f'<html><head><link rel="canonical" href="{url}">{head}</head>'
                          f'<body><h1>Jobs</h1>{body}</body></html>')
        return board_signals(doc,header,lambda _: True)

    def test_literal_alternates_only(self):
        link = '<link rel="alternate" type="application/json" href="/public.json">'
        header = '</public.json>; rel=alternate; type="application/json"'
        self.assertEqual(self.flags(link,header=header),['html_json','http_json'])
        self.assertEqual(self.flags(body=link),[])
        for target in ('//other.de/data.json','http://organisation.de/data.json','https://organisation.de:444/data.json',
                       'https://user@organisation.de/data.json','/x/../data.json','/apply.json','/x.json?token=x',
                       '/x%2Fy','/jobs/','https://127.0.0.1/demo','/x.json#fragment','not-a-link'):
            with self.subTest(target=target):
                self.assertEqual(self.flags(link.replace('/public.json',target)),[])
        for invalid in (link*2,link.replace('href=', 'href="/other" href='),link.replace('alternate','canonical alternate')):
            self.assertEqual(self.flags(invalid),[])
        for invalid in (header.replace('public','other'),header+', '+header,header+'; anchor="/other"',header+'; rel="next"'):
            self.assertEqual(self.flags(link,header=invalid),[])
        self.assertEqual(self.flags(link,body='captcha'),[])

    def test_itemlist_must_be_structured_and_linked(self):
        item = '{"@type":"JobPosting","url":"/stellen/a"}'
        data = '{"@context":"https://schema.org","@type":"ItemList","itemListElement":['+item+']}'
        link = '<a href="/stellen/a">Job A</a>'
        def script(content):
            return '<script type="application/ld+json">'+content+'</script>'
        self.assertEqual(self.flags(script(data),link),['job_item_list'])
        self.assertEqual(self.flags(script(data)),[])
        for invalid in (data[:-1],data.replace(item,''),data.replace('{','{"numberOfItems":2,',1),
                        data.replace(item,item+','+item),
                        data.replace('JobPosting','Product'),data.replace('schema.org','other.test'),
                        data.replace('"url":','"url":"/x","url":'),data.replace('/stellen/a','/stellen/b')):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.flags(script(invalid),link),[])
