"""Standard-library structural tests for the Agent Forum threaded communication study."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
import json
import sqlite3

SCHEMA = """
CREATE TABLE entry(
    id INTEGER PRIMARY KEY,
    root INTEGER NOT NULL,
    parent INTEGER,
    agent TEXT NOT NULL,
    request TEXT NOT NULL,
    body TEXT NOT NULL,
    UNIQUE(agent,request),
    UNIQUE(root,id),
    CHECK ((parent IS NULL AND id=root) OR
           (parent IS NOT NULL AND root<id AND parent<id)),
    FOREIGN KEY(root,parent) REFERENCES entry(root,id)
);
CREATE INDEX children ON entry(parent,id);
CREATE TABLE citation(
    source INTEGER NOT NULL REFERENCES entry(id),
    target INTEGER NOT NULL REFERENCES entry(id),
    PRIMARY KEY(source,target),
    CHECK(target<source)
) WITHOUT ROWID;
CREATE INDEX backlinks ON citation(target,source);
"""
BRANCH = """
WITH RECURSIVE branch(id) AS (
    SELECT id FROM entry WHERE id=?
    UNION ALL
    SELECT e.id FROM entry AS e JOIN branch AS b ON e.parent=b.id
)
SELECT id FROM branch ORDER BY id
"""

def connect(path=":memory:"):
    db=sqlite3.connect(path,timeout=15)
    db.execute("PRAGMA foreign_keys=ON")
    return db

def check(condition):
    if not condition:
        raise AssertionError("Invariant failed")

def add(db, agent, key, body, parent=None, refs=()):
    # One forum per database. Integer ID is also commit order in this fixture.
    refs=tuple(sorted(set(refs)))
    with db:
        db.execute("BEGIN IMMEDIATE")
        old=db.execute("SELECT id,parent,body FROM entry WHERE agent=? AND request=?",
                       (agent,key)).fetchone()
        if old:
            actual=tuple(row[0] for row in db.execute(
                "SELECT target FROM citation WHERE source=? ORDER BY target",(old[0],)))
            if (parent, body, refs) != (old[1],old[2],actual):
                raise ValueError("Conflicting retry")
            return old[0]
        i=db.execute("SELECT coalesce(max(id),0)+1 FROM entry").fetchone()[0]
        root=i
        if parent is not None:
            p=db.execute("SELECT root FROM entry WHERE id=?",(parent,)).fetchone()
            if p is None:
                raise ValueError("No parent")
            root=p[0]
        db.execute("INSERT INTO entry VALUES (?,?,?,?,?,?)",(i,root,parent,agent,key,body))
        db.executemany("INSERT INTO citation VALUES (?,?)",((i,r) for r in refs))
        return i

def workload(schedule, threads=16, lanes=8, depth=12):
    db=connect()
    db.executescript(SCHEMA)
    roots=[add(db,"creator",str(i),f"Run {i}") for i in range(threads)]
    chains=[[] for _ in range(threads*lanes)]
    arrivals=list(range(len(chains)))
    # Each schedule realizes the same logical tree and cross-thread citations.
    if schedule=="serial":
        # Reach depth four in every lane before any cross-reference is introduced.
        order=[(d,i) for start,stop in ((0,4),(4,depth))
               for i in arrivals for d in range(start,stop)]
    elif schedule=="round_robin":
        order=[(d,i) for d in range(depth) for i in arrivals]
    else:
        order=[(d,i) for d in range(depth)
               for i in (arrivals if d%2==0 else reversed(arrivals))]
    counts=Counter()
    expected_refs={}
    for d,i in order:
        root=roots[i//lanes]
        parent=chains[i][-1] if d else root
        # One citation per lane to another thread's depth-four measurement.
        refs=() if d!=5 else (chains[(i+lanes)%len(chains)][3],)
        if d:
            counts["nonroot_replies"]+=1
            for scope,clause,args in [("forum","",()),("thread","WHERE root=?",(root,))]:
                ids=[r[0] for r in db.execute(
                    "SELECT id FROM entry "+clause+" ORDER BY id DESC LIMIT 5",args)]
                counts[scope+"_previous_is_parent"]+=int(parent==ids[0])
                counts[scope+"_parent_in_last_5"]+=int(parent in ids)
        entry=add(db,"writer"+str((d+i)%4),f"{i}-{d}",f"Measurement {d}",parent,refs)
        if refs:
            expected_refs[entry]=refs[0]
        chains[i].append(entry)
        check(db.execute("SELECT parent,root FROM entry WHERE id=?",(entry,)).fetchone()==(parent,root))
    n=db.execute("SELECT count(*) FROM entry").fetchone()[0]
    for i,c in enumerate(chains):
        ids=[r[0] for r in db.execute(BRANCH,(c[0],))]
        check(ids==c)
        check(db.execute("SELECT count(*) FROM entry WHERE root=?",
                         (roots[i//lanes],)).fetchone()[0]==1+depth*lanes)
    for entry,target in expected_refs.items():
        check(db.execute("SELECT source FROM citation WHERE target=?",
                         (target,)).fetchall()==[(entry,)])
        check(db.execute("SELECT target FROM citation WHERE source=?",
                         (entry,)).fetchall()==[(target,)])
    # Each pair of adjacent logical threads has citation edges across it.
    adj=set(db.execute("""SELECT DISTINCT s.root,t.root FROM citation c
                          JOIN entry s ON s.id=c.source JOIN entry t ON t.id=c.target"""))
    graph_nodes=db.execute("""WITH RECURSIVE reach(root) AS (
        VALUES (?) UNION SELECT t.root FROM reach r JOIN entry s ON s.root=r.root
        JOIN citation c ON c.source=s.id JOIN entry t ON t.id=c.target)
        SELECT count(*) FROM reach""",(roots[0],)).fetchone()[0]
    check(graph_nodes==threads and len(adj)==threads)
    check(db.execute("PRAGMA foreign_key_check").fetchall()==[])
    db.close()
    return dict(total=n, threads=threads, replies=len(order), branch_checks=len(chains),
                rows_per_selected_branch=depth, rows_per_whole_thread=1+depth*lanes,
                primary_edges=len(order), citation_edges=len(expected_refs),
                backlink_checks=len(expected_refs), threads_in_citation_cycle=graph_nodes,
                direct_parent_verified=len(order), **counts)

def deep_and_invalid():
    db=connect()
    db.executescript(SCHEMA)
    a=add(db,'a','0','first')
    b=add(db,'b','0','second')
    parent=a
    for i in range(1,2049):
        parent=add(db,'a',str(i),'next',parent)
    n=len(db.execute(BRANCH,(a,)).fetchall())
    check(n==2049)
    # Probe impossible self/forward pointers, a wrong root, and an atomic bad citation.
    for p,root in [(2051,a),(2052,a),(a,b)]:
        try:
            with db:
                db.execute("INSERT INTO entry VALUES (2051,?,?,'c','invalid','x')",(root,p))
        except sqlite3.IntegrityError:
            pass
        else:
            raise AssertionError("Invalid edge accepted")
    try:
        add(db,'c','badref','x',a,(b,9000))
    except sqlite3.IntegrityError:
        pass
    else:
        raise AssertionError("Bad reference accepted")
    check(db.execute("SELECT count(*) FROM entry").fetchone()[0]==2050)
    check(db.execute("SELECT count(*) FROM citation").fetchone()[0]==0)
    db.close()
    return dict(deep_chain_including_root=n, rejected_invalid_parent_edges=3,
                rollback_of_bad_reference=True)

def race():
    with TemporaryDirectory(dir=Path(__file__).resolve().parent) as directory:
        path=Path(directory)/'race.db'
        db=connect(path)
        db.executescript(SCHEMA)
        root=add(db,'init','1','proposal')
        other=add(db,'init','2','evidence')
        barrier=Barrier(8,timeout=15)
        def writer(i):
            conn=connect(path)
            try:
                barrier.wait()
                return add(conn,'a'+str(i%4),'attempt','test',root,(other,other))
            finally:
                conn.close()
        with ThreadPoolExecutor(8) as pool:
            ids=list(pool.map(writer,range(8)))
        check(sorted(Counter(ids).values())==[2]*4)
        check(db.execute("SELECT count(*) FROM entry WHERE parent=?",(root,)).fetchone()[0]==4)
        check(db.execute("SELECT count(*) FROM citation").fetchone()[0]==4)
        try:
            add(db,'a0','attempt','changed body',root,(other,))
        except ValueError:
            pass
        else:
            raise AssertionError("Conflicting retry accepted")
        db.close()
        return dict(attempts=8, requests=4, replies=4, unique_links=4, conflict_rejected=True)

def run():
    # Manual coding of conversation membership, Kummerfeld et al. (2019), Fig. 1.
    # Excludes E-bola's join and departure. No dialogue text copied.
    m='AABABBBBB'
    crossed=sum(x!=y for x,y in zip(m,m[1:]))
    check(crossed==3)
    return dict(observed_figure=dict(sequence=m,adjacent_pairs=len(m)-1,
                                    cross_conversation_adjacencies=crossed),
                synthetic={s:workload(s) for s in ('serial','round_robin','reversing')},
                deep_and_invalid=deep_and_invalid(), concurrent=race())

if __name__=='__main__':
    print(json.dumps(run(),indent=2,sort_keys=True))
