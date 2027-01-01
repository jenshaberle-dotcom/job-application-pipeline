"""Frozen scheduler comparison. Substitute only public responses, other sensors and time."""
from contextlib import closing
from datetime import datetime, timedelta
from email.message import Message
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import tempfile
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_social_local_tls as fixture
from test_social_local_tls import daily, members, wire, server


START = datetime.fromisoformat('2027-01-01T08:00:00+01:00')


class VirtualWire:
    """Exercise Reader including pacing and status guards, without DNS or sockets."""
    def __init__(self, rows):
        self.seconds = 1000
        self.requests = []
        self.names = {members.domain(seed):seed[0] for seed in rows}
        self.stops = {}
        self.normal = SimpleNamespace(pages={})
        self.large = SimpleNamespace(pages={})
        fixture.CareerWire.listing(self.normal, fixture.ONE, {'a':fixture.OTHER})
        fixture.CareerWire.listing(self.large, fixture.ONE, dict.fromkeys('abcdef', fixture.OTHER))
        body = ''.join(f'<div class="memberOrg-art-info-name"><li>{n}</li><li>{p}</li></div>'
                       f'<div class="memberOrg-art-info-web"><a href="{u}">Web</a></div>'
                       for n,p,u in rows)
        self.directory = fixture.html(wire.DIRECTORY, body)

    def monotonic(self):
        return self.seconds

    def sleep(self, seconds):
        self.seconds += seconds

    def connect(self, host, *, timeout):
        def request(method, path, headers):
            assert method=='GET' and 0 < timeout <= 4 and 'Authorization' not in headers
            self.requests.append((host,path,self.seconds))
            status, value = 200, fixture.ROBOTS
            robots = path=='/robots.txt'
            if host==fixture.INDEX:
                if not robots:
                    assert path==wire.endpoint(wire.DIRECTORY).path
                    value = self.directory
            else:
                assert host in self.names
                if not robots:
                    pages = self.large if self.stops.get(host)=='partial' else self.normal
                    _, raw = pages.pages[fixture.WIRE[fixture.ONE],path]
                    value = raw.replace(fixture.ONE,host).replace(fixture.NAMES[fixture.ONE],self.names[host])
                    if path=='/' and self.stops.get(host) in (429,304):
                        status, value = self.stops[host], ''
            stream = BytesIO(value.encode())
            fields = Message()
            fields['Content-Length'] = str(len(stream.getvalue()))
            fields['Content-Type'] = 'text/plain' if robots else 'text/html'
            if status==429:
                fields['Retry-After'] = '86400'
            response.status, response.headers = status, fields
            response.read1, response.getheader = stream.read1, fields.get

        response = SimpleNamespace()
        return SimpleNamespace(request=request,getresponse=lambda:response,close=lambda:None)


def replay(due, new, *, failures=False):
    seeds = [(f'Testverein {i:03} e. V.',fixture.PLACE,f'https://qa-werk-{i:03}.de/')
             for i in range(due+new)]
    clock = VirtualWire(seeds)
    prior = {}
    times = []
    check = members.check

    def measured(*args, **kw):
        before = clock.seconds
        try:
            return check(*args, **kw)
        finally:
            times.append(clock.seconds-before)

    with (tempfile.TemporaryDirectory(prefix='JAP-Social-QA-') as tmp,
          patch.object(wire, 'PinnedHTTPS',clock.connect),
          patch.object(wire, 'time',clock),
          patch.object(daily.research,'choose_local',return_value=None),
          patch.object(daily, 'market'), patch.object(daily, 'refresh'),
          patch.object(daily, 'now',return_value=START) as now):
        db = Path(tmp)/'fixture.sqlite3'
        (Path(tmp)/"assets").mkdir()
        for i,seed in enumerate(seeds[:due]):
            stamp = START-timedelta(days=1+(due-1-i)//5)
            # All prior proofs predate the run. Use publication within their validity window.
            stamp = max(stamp,START-timedelta(days=3))+timedelta(seconds=i)
            result = check(members.Session(member_guard=True),seed,stamp.date(),[])
            assert result[1] and result[2]
            prior[members.key_for(seed)] = members.merge(seed,{},stamp.isoformat(),result)
        with closing(sqlite3.connect(db)) as conn, conn:
            daily.setup(conn)
            conn.execute('CREATE TABLE preview_member(id TEXT PRIMARY KEY,data TEXT NOT NULL)')
            conn.executemany('INSERT INTO preview_member VALUES (?,?)',
                             [(k,json.dumps(v)) for k,v in prior.items()])
            assert len(members.due(members.records(conn),str(START.date())))==due
        clock.requests.clear()
        if failures:
            clock.stops = dict(zip(list(clock.names)[:3],(429,304,'partial')))
        freeze = sha256(json.dumps([seeds,prior,clock.stops],sort_keys=True).encode()).hexdigest()
        t0 = clock.seconds
        now.side_effect = lambda: START+timedelta(seconds=clock.seconds-t0)
        batch_ends = []
        with patch.object(members,'check',measured):
            for _ in range(12):
                # Reopen the actual Preview service and SQLite connection every time.
                with server(Path(tmp),db,native=True) as api:
                    summary = api.daily(Event())
                    assert summary and not summary.get('member_stopped')
                    batch_ends.append(clock.seconds-t0)
                with server(Path(tmp),db,native=True) as restarted:
                    count = len(clock.requests)
                    assert restarted.daily(Event()) is None and len(clock.requests)==count
                if not summary['resume_at']:
                    break
                delay = (datetime.fromisoformat(summary['resume_at'])-now()).total_seconds()
                assert delay>=300
                clock.sleep(delay)
            else:
                raise AssertionError('unbounded continuation')
        with closing(sqlite3.connect(db)) as conn:
            states = members.records(conn)
        ids = [v['id'] for v in summary['member_runs']]
        assert len(ids)==len(set(ids))==len(times)
        visited = [states[k] for k in ids]
        waiting = members.due(states,str(START.date()))
        if failures:
            for key in list(prior)[:3]:
                assert states[key]['snapshot']==prior[key]['snapshot'] and states[key]['delta'] is None
            for host in list(clock.stops)[:2]:
                assert [p for h,p,_ in clock.requests if h==host]==['/robots.txt','/']
        last = {}
        for h,_,at in clock.requests:
            assert at-last.get(h,0)>=1
            last[h] = at
        requests = [r['requests'] for r in summary['member_runs']]
        assert sum(requests)==sum(h!=fixture.INDEX for h,_,_ in clock.requests)
        assert max(requests)<=14 and max(times)<=40
        return dict(frozen=freeze, eligible=summary['member_eligible'],due=due,discovery=new,
                    batches=len(batch_ends),planned=len(ids),rechecks=sum(k in prior for k in ids),
                    complete_comparable=sum(bool(v['delta'] and not v['delta']['baseline']) for v in visited),
                    baseline=sum(bool(v['delta'] and v['delta']['baseline']) for v in visited),
                    blocked=sum(v['status']=='rot' for v in visited),
                    incomplete=sum(v['status']=='gelb' for v in visited),
                    deferred=due+new-len(ids),due_deferred=len(waiting),
                    oldest_deferred_due_days=max(((START.date()-datetime.fromisoformat(
                        states[k]['attempt']).date()).days-1 for k in waiting), default=None),
                    requests=sum(requests),directory_requests=len(clock.requests)-sum(requests),
                    max_requests=max(requests),max_simulated_visit_s=max(times),
                    batch_ends_simulated_s=batch_ends)


class CapacityReplay(unittest.TestCase):
    def test_due_eight_then_one_discovery(self):
        r = replay(8,1)
        self.assertEqual((9,8,1,0),(r['planned'],r['complete_comparable'],r['baseline'],r['deferred']))
        self.assertEqual(5,r['batches'])
        self.assertEqual('541b9e9b364ea15b38c511ef8edb98ddbcdde1815a044d92e19057e1b0dddf92',r['frozen'])
        self.assertGreaterEqual(r['batch_ends_simulated_s'][-1],1200)

    def test_partial_304_and_429_never_count_as_comparisons(self):
        r = replay(274,68,failures=True)
        self.assertEqual('13ec5731c0c770af4d12ed5227573bd2fb2dd1077cb86db6c84e7095c349b861',r['frozen'])
        self.assertEqual((20,17,2,1,322),(r['planned'],r['complete_comparable'],r['blocked'],
                                          r['incomplete'],r['deferred']))
        self.assertEqual((342,254,2),(r['eligible'],r['due_deferred'],r['oldest_deferred_due_days']))
        self.assertGreaterEqual(r['batch_ends_simulated_s'][-1],2700)

    def test_shared_origin_is_neither_two_visits_nor_one_merged_identity(self):
        rows = {(name,fixture.PLACE):'https://qa-board.de/' for name in fixture.NAMES.values()}
        self.assertEqual([],members.prospective(rows))
        self.assertEqual(2,len({members.key_for((*key,url)) for key,url in rows.items()}))
