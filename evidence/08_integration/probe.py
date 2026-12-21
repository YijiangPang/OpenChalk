"""End-to-end research fixture. No services, model, package installation or network.
A small subset of each design rule, scoped to the tested transcript.
"""
import sqlite3, json, unicodedata


def require(ok):
    if not ok:
        raise AssertionError("Unexpected transcript")


class Example:
    def __init__(self):
        self.db=sqlite3.connect(':memory:')
        self.db.row_factory=sqlite3.Row
        self.db.executescript("""
        CREATE TABLE entries(rev INTEGER PRIMARY KEY, id UNIQUE, author, root, parent, body, through_rev);
        CREATE TABLE refs(src,dest, UNIQUE(src,dest));
        CREATE TABLE active(who,id,tick, UNIQUE(who,id));
        CREATE TABLE checkpoints(consumer PRIMARY KEY, after_rev);
        CREATE TABLE receipts(k PRIMARY KEY, payload);
        """)
        self.folded=set()   # (reader,branch) pairs, outside public data
        self.tick=0

    def revision(self):
        return self.db.execute('SELECT coalesce(max(rev),0) FROM entries').fetchone()[0]

    def entry(self,ref):
        row=self.db.execute('SELECT * FROM entries WHERE id=?',(ref,)).fetchone()
        if row is None: raise KeyError(ref)
        return row

    def add(self,ref,author,text,parent=None,refs=(),through=None,key=None):
        old=self.db.execute('SELECT payload FROM receipts WHERE k=?',(key,)).fetchone()
        payload=json.dumps([ref,author,text,parent,refs,through])
        if old:
            if old[0]!=payload: raise ValueError('request key reused')
            return self.entry(ref)['rev']
        root=ref if parent is None else self.entry(parent)['root']
        if parent: require(self.entry(parent)['through_rev'] is None)
        if through is not None:
            require(parent and self.entry(parent)['rev']<=through<=self.revision())
            # This fixture summarizes only whole threads.
            require(parent==root)
        with self.db:
            for target in refs:
                dest=self.entry(target)
                if through is not None:
                    require(dest['root']==root and dest['rev']<=through)
                self.db.execute('INSERT INTO refs VALUES (?,?)',(ref,target))
            self.db.execute('INSERT INTO entries VALUES (NULL,?,?,?,?,?,?)',
                            (ref,author,root,parent,text,through))
            if key is not None:
                self.db.execute('INSERT INTO receipts VALUES (?,?)',(key,payload))
        return self.entry(ref)['rev']

    def point(self,peer,target,on=True):
        p=self.entry(target)
        require(p['author']!=peer and p['through_rev'] is None)
        self.tick+=1
        with self.db:
            if on:
                self.db.execute('INSERT OR IGNORE INTO active VALUES (?,?,?)',(peer,target,self.tick))
            else:
                self.db.execute('DELETE FROM active WHERE who=? AND id=?',(peer,target))

    def snapshot(self):
        # Single writer in this fixture. All Home fields fetched by one statement.
        query="""WITH agg AS (
          SELECT e.root, count(DISTINCT a.who) n, max(a.tick) last
          FROM active a JOIN entries e ON a.id=e.id GROUP BY e.root
        )
        SELECT t.id,t.body,coalesce(agg.n,0),
          (SELECT a.id FROM active a JOIN entries p ON p.id=a.id
           WHERE p.root=t.id AND p.parent IS NOT NULL ORDER BY a.tick DESC LIMIT 1)
        FROM entries t LEFT JOIN agg ON t.id=agg.root WHERE t.parent IS NULL
        ORDER BY coalesce(agg.n,0) DESC,agg.last DESC,t.rev DESC"""
        return tuple(tuple(r) for r in self.db.execute(query))

    def lookup(self,ref):
        r=self.entry(ref)
        cited=[t[0] for t in self.db.execute('SELECT dest FROM refs WHERE src=? ORDER BY dest',(ref,))]
        return dict(source=ref,body=r['body'],parent=r['parent'],thread=r['root'],references=cited)

    def search(self,q):
        norm=lambda t:unicodedata.normalize('NFC',t).casefold()
        return [r['id'] for r in self.db.execute('SELECT * FROM entries WHERE through_rev IS NULL ORDER BY rev DESC')
                if norm(q) in norm(r['body'])]

    def later(self,summary,upper):
        s=self.entry(summary)
        require(s['through_rev'] is not None and upper>=s['rev'])
        return [t[0] for t in self.db.execute("""SELECT id FROM entries WHERE root=? AND parent IS NOT NULL
            AND through_rev IS NULL AND rev>? AND rev<=? ORDER BY rev""",
            (s['root'],s['through_rev'],upper))]

    def catchup(self,consumer,upper):
        start=self.db.execute('SELECT after_rev FROM checkpoints WHERE consumer=?',(consumer,)).fetchone()
        return [t[0] for t in self.db.execute('SELECT id FROM entries WHERE rev>? AND rev<=? ORDER BY rev',
                 (start[0] if start else 0,upper))]

    def ack(self,consumer,upper):
        with self.db:
            self.db.execute('INSERT INTO checkpoints VALUES (?,?) ON CONFLICT(consumer) DO UPDATE SET after_rev=max(after_rev,excluded.after_rev)',(consumer,upper))


def run():
    f=Example()
    f.add('T1','Ada','Why did the benchmark slow down?')
    f.add('R2','Bo','I suspect storage stalls.','T1')
    f.add('T8','Dee','Trace: 100 seconds in the same 1000 steps on each build. Compilation took 18 seconds.')
    f.add('R99','Eve','The new timer starts before compilation. The old one starts after it.','R2',('T8',))
    f.add('S1','Bo','Investigate storage stalls.','T1',('R2',),through=4)
    f.point('Cy','R2'); f.point('Dee','R2'); f.point('Cy','T8')
    a=f.snapshot()
    f.folded.add(('Lin','T1'))
    f.point('Cy','R99')
    b=f.snapshot()
    require(a[0][2:]==(2,'R2') and b[0][2:]==(2,'R99'))
    require(a[1]==b[1] and ('Ada','T1') not in f.folded)
    source=f.lookup(b[0][3]); proof=f.lookup(source['references'][0])
    require(source['parent']=='R2' and proof['source']=='T8')
    require(f.search('TIMER')==['R99'] and ('Lin','T1') in f.folded)
    require(f.later('S1',5)==[])
    for c in ['Lin/local','Lin/remote']: f.ack(c,5)
    args=('R100','Dee','After aligning the timers the gap disappeared.','R99')
    first=f.add(*args,key='repeat')
    high=f.revision()
    f.add('T9','Bo','Final answer')
    f.add('R101','Ada','Please repeat this on a second machine.','R100')
    require(first==f.add(*args,key='repeat')==6 and f.revision()==8)
    require(f.later('S1',high)==['R100'] and f.later('S1',8)==['R100','R101'])
    batch=f.catchup('Lin/local',high)
    require(f.catchup('Lin/local',high)==batch==['R100'])
    f.ack('Lin/local',high)
    one=f.catchup('Lin/local',8); two=f.catchup('Lin/remote',8)
    require(one==['T9','R101'] and two==['R100']+one)
    f.point('Cy','R99',False)
    require(f.snapshot()[0][2:]==(2,'R2') and b[0][3]=='R99')
    f.db.close()
    return dict(before=a,after=b,original=source,linked=proof,search_while_collapsed=['R99'],
                later_at_rev5=[],later_at_rev6=batch,later_at_rev8=['R100','R101'],
                after_local_ack=one,other_consumer=two,unique_revision_for_retried_write=first,
                stable_snapshot_pointer=b[0][3],refreshed_after_withdrawal='R2')


if __name__=='__main__': print(json.dumps(run(),indent=2))
