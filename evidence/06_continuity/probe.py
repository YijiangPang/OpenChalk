"""Deterministic continuity lab. Run with Python 3.10+ from any directory.

Uses temporary, local SQLite files, two live connections for the pagination
experiment, and a connection drop/reopen at every injected interruption.
No network, wall-clock inputs, credentials or external packages.
"""
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import sqlite3


def connect(path):
    return sqlite3.connect(path, isolation_level=None)


def check_ids(r):
    return [x[0] for x in r]


def collect(d, after, high, size, reader=None):
    """A page is full only when an extra eligible row proves there is more."""
    assert size > 0 and 0 <= after <= high
    query = """SELECT seq FROM item i WHERE seq>:after AND seq<=:high """
    if reader is not None:
        query += """ AND author != :reader AND (
          i.parent_author=:reader OR EXISTS (
            SELECT 1 FROM follows f WHERE f.participant=:reader
            AND f.thread=i.thread AND i.seq>f.lo AND
            (f.hi IS NULL OR i.seq<=f.hi))) """
    query += " ORDER BY seq LIMIT :fetch"
    result = check_ids(d.execute(query, dict(after=after, high=high,
                                             reader=reader, fetch=size + 1)))
    more = len(result) > size
    return result[:size], result[size-1] if more else high, more


def head(d):
    return d.execute('SELECT COALESCE(max(seq),0) FROM item').fetchone()[0]


def pagination(path):
    w = connect(path)
    r = connect(path)
    w.execute("CREATE TABLE item(seq INTEGER PRIMARY KEY, stamp INTEGER)")

    def add(n):
        start = head(w)
        with w:
            w.execute("BEGIN IMMEDIATE")
            w.executemany("INSERT INTO item(stamp) VALUES (?)",
                          [((i-1)//8,) for i in range(start+1, start+1+n)])

    # Initial population of 48. One burst of 3 after each of the first 11 reads.
    add(48)
    H = head(r)
    views = {k: [] for k in ('timestamp_gt','newest_offset','bounded_revision','timestamp_id_bounded')}
    stamp = -1
    stamp_key = (-1,0)
    after = 0
    for i in range(12):
        rows = list(r.execute("SELECT seq,stamp FROM item WHERE stamp>? ORDER BY stamp,seq LIMIT 4", (stamp,)))
        if rows:
            stamp = rows[-1][1]
        views['timestamp_gt'].extend(check_ids(rows))
        timed = list(r.execute('''SELECT seq,stamp FROM item WHERE (stamp,seq)>(?,?) AND seq<=?
                                   ORDER BY stamp,seq LIMIT 4''', (*stamp_key,H)))
        views['timestamp_id_bounded'].extend(check_ids(timed))
        stamp_key = (timed[-1][1],timed[-1][0])
        views['newest_offset'].extend(check_ids(r.execute(
            "SELECT seq FROM item ORDER BY seq DESC LIMIT 4 OFFSET ?", (4*i,))))
        ids, after, more = collect(r, after, H, 4)
        views['bounded_revision'].extend(ids)
        if i < 11:
            assert more
            add(3)
    initial = set(range(1, H+1))
    summary = {}
    for k, ids in views.items():
        summary[k] = dict(returned=len(ids), repeated=len(ids)-len(set(ids)),
                          distinct_initial=len(set(ids)&initial),
                          missed_initial=len(initial-set(ids)), later=len(set(ids)-initial))
    assert summary['timestamp_gt']['missed_initial'] == 24
    assert summary['newest_offset']['missed_initial'] == 33
    assert views['bounded_revision'] == list(range(1, H+1))
    assert not more and after == H
    pending, end, more = collect(r, H, head(r), 100)
    assert pending == list(range(49,82)) and end == 81 and not more
    assert views["timestamp_id_bounded"]==views["bounded_revision"]
    newest_stamp = r.execute("SELECT stamp,seq FROM item ORDER BY stamp DESC,seq DESC LIMIT 1").fetchone()
    w.execute("INSERT INTO item(seq,stamp) VALUES (84,0)")  # simulated late import and sequence gap
    stamp_after = check_ids(r.execute("SELECT seq FROM item WHERE (stamp,seq)>(?,?)",newest_stamp))
    rev_after, resume, more = collect(r,end,head(r),4)
    assert stamp_after == [] and rev_after==[84] and resume==84 and not more
    w.close()
    r.close()
    return dict(initial=H, page_size=4, polls=12, interleaved_appends=len(pending), methods=summary,
                late_backdated_import=dict(timestamp_id=stamp_after, revision=rev_after))


def crash_sweep(path):
    """Interrupt a single page after j effects and before the post-page ack.

    The previously completed prefix is seeded by its checkpoint. Every test
    reopens the database, resumes from that checkpoint, and drains the suffix.
    """
    d = connect(path)
    d.executescript("""
    CREATE TABLE item(seq INTEGER PRIMARY KEY);
    CREATE TABLE state(done INTEGER);
    CREATE TABLE local_effect(seq INTEGER);
    INSERT INTO state VALUES(0);
    """)
    H = 24
    d.executemany("INSERT INTO item VALUES(?)", [(i,) for i in range(1,H+1)])
    totals = []

    def ack(db, pos):
        db.execute("UPDATE state SET done=?", (pos,))

    def effects(db, ids):
        db.executemany("INSERT INTO local_effect VALUES(?)", [(i,) for i in ids])

    for size in (1, 2, 4, 8):
        for mode in ('ack_before','ack_after','atomic_local'):
            stats = Counter(cases=0, missed=0, repeated=0, cases_affected=0, largest_error=0)
            for start in range(0, H, size):
                suffix = set(range(start+1,H+1))
                for cut in range(size+1):
                    d.execute("DELETE FROM local_effect")
                    ack(d, start)
                    ids, end, _ = collect(d, start, H, size)
                    if mode == 'ack_before':
                        ack(d, end)
                    if mode == 'atomic_local':
                        d.execute("BEGIN IMMEDIATE")
                    effects(d, ids[:cut])
                    if mode == 'atomic_local' and cut == size:
                        ack(d, end)  # interrupt before committing both
                    # Disconnect: autocommit statements survive, an open transaction rolls back.
                    d.close()
                    d = connect(path)
                    after = d.execute("SELECT done FROM state").fetchone()[0]
                    while after < H:
                        ids, end, _ = collect(d, after, H, size)
                        with d:
                            if mode == 'atomic_local':
                                d.execute("BEGIN IMMEDIATE")
                            if mode == 'ack_before':
                                ack(d, end)
                            effects(d, ids)
                            if mode != 'ack_before':
                                ack(d, end)
                        after = end
                    delivered = check_ids(d.execute("SELECT seq FROM local_effect"))
                    missed = len(suffix - set(delivered))
                    duplicates = len(delivered) - len(set(delivered))
                    assert set(delivered) <= suffix
                    assert missed == (size-cut if mode=='ack_before' else 0)
                    assert duplicates == (cut if mode=='ack_after' else 0)
                    stats.update(dict(cases=1,missed=missed,repeated=duplicates,
                                      cases_affected=int(missed+duplicates>0)))
                    stats['largest_error'] = max(stats['largest_error'],missed+duplicates)
            totals.append(dict(page_size=size,method=mode,**stats))
    d.close()
    assert sum(t['cases'] for t in totals)==423
    return dict(updates=H, runs=totals)


def inbox(path):
    d = connect(path)
    d.executescript("""
      CREATE TABLE item(seq INTEGER PRIMARY KEY, thread TEXT, author TEXT, parent_author TEXT, body TEXT,
                        request TEXT, UNIQUE(author,request));
      CREATE TABLE follows(participant TEXT, thread TEXT, lo INTEGER, hi INTEGER);
      CREATE UNIQUE INDEX active ON follows(participant,thread) WHERE hi IS NULL;
      CREATE TABLE checkpoints(participant TEXT, consumer TEXT, stream TEXT, done INTEGER,
        PRIMARY KEY(participant,consumer,stream));
    """)

    def publish(thread, author, parent, body, request=None):
        # This fixture represents parent authors explicitly for brevity.
        # A production writer resolves the parent via its stable entry ID.
        request = request or body
        with d:
            d.execute('BEGIN IMMEDIATE')
            stored = d.execute('SELECT seq,thread,parent_author,body FROM item WHERE author=? AND request=?',
                               (author,request)).fetchone()
            if stored:
                if stored[1:] != (thread,parent,body):
                    raise ValueError('request reused with a different payload')
                return stored[0]
            return d.execute("INSERT INTO item(thread,author,parent_author,body,request) VALUES(?,?,?,?,?)",
                             (thread,author,parent,body,request)).lastrowid

    def follow(enable):
        with d:
            d.execute('BEGIN IMMEDIATE')
            if enable:
                d.execute("INSERT OR IGNORE INTO follows VALUES ('A','T2',?,NULL)",(head(d),))
            else:
                d.execute("UPDATE follows SET hi=? WHERE thread='T2' AND participant='A' AND hi IS NULL",
                          (head(d),))

    publish('T1','A',None,'T1')
    publish('T1','C','A','R1')   # 2 direct
    publish('T2','B',None,'T2')
    publish('T2','C','B','R2')   # 4 before initial follow
    follow(True)
    publish('T2','B','C','R3')   # 5 followed
    follow(True)                # repeated follow must not shift start
    publish('T2','A','B','R4')   # 6 own
    publish('T2','C','A','R5')   # 7 direct plus followed
    publish('T2','C',None,'S1')  # 8 summary
    follow(False)
    publish('T2','C','B','R6')   # 9 gap
    publish('T2','C','A','R7')   # 10 direct in gap
    follow(True)
    publish('T2','C','B','R8')   # 11 followed
    publish('T2','A','B','R9')   # 12 own
    publish('T1','C','C','R10')  # 13 other thread, not direct
    H = head(d)
    expected = [2,5,7,8,10,11]
    active_now = check_ids(d.execute("""SELECT seq FROM item WHERE author!='A'
       AND (parent_author='A' OR (thread='T2' AND seq>3)) ORDER BY seq"""))
    last_follow = check_ids(d.execute("""SELECT seq FROM item WHERE author!='A'
       AND (parent_author='A' OR (thread='T2' AND seq>10)) ORDER BY seq"""))
    assert sorted(set(active_now)-set(expected))==[4,9]
    assert sorted(set(expected)-set(last_follow))==[5,8]
    pages = []
    after = 0
    while True:
        ids, after, more = collect(d,after,H,2,'A')
        pages.append((ids,after))
        if len(pages)==1:
            assert publish('T2','C','B','R11','retry')==14
            follow(False)
            publish('T2','C','B','R12')
        if not more:
            break
    assert [x for p,_ in pages for x in p] == expected
    assert pages[-1][1]==H and H==13
    assert collect(d,H,head(d),2,'A')==([14],15,False)
    publish('T1','B','C','R13')
    assert collect(d,15,head(d),2,'A')==([],16,False)
    d.close()
    d = connect(path)
    for _ in range(100):
        assert publish('T2','C','B','R11','retry')==14
    try:
        publish('T2','C','B','different','retry')
    except ValueError:
        pass
    else:
        raise AssertionError('request collision accepted')
    assert head(d)==16

    streams=[('worker','inbox'), ('observer','inbox'), ('worker','changes')]
    d.executemany("INSERT INTO checkpoints VALUES('A',?,?,0)",streams)
    def advance(new,old):
        return d.execute("""UPDATE checkpoints SET done=? WHERE participant='A' AND consumer='worker'
            AND stream='inbox' AND done=? AND done<?""",(new,old,new)).rowcount
    assert advance(H,0)==1 and advance(7,0)==0
    state = {f'{consumer}/{stream}':d.execute("SELECT done FROM checkpoints WHERE consumer=? AND stream=?",
              (consumer,stream)).fetchone()[0] for consumer,stream in streams}
    assert list(state.values()) == [13,0,0]
    d.close()
    return dict(through=H, expected=expected, current_follow=active_now, latest_start=last_follow,
                event_time_pages=pages, next_batch=[14], empty_batch_checkpoint=16,
                checkpoints=state, retried_writes=100, extra_entries=0,
                conflicting_request_rejected=True, stale_ack_rejected=True)


if __name__=='__main__':
    with TemporaryDirectory() as temp:
        path = Path(temp)
        data = dict(pagination=pagination(path/'pages.db'),
                    interrupted_pages=crash_sweep(path/'crashes.db'),
                    follow_and_retry=inbox(path/'inbox.db'))
        print(json.dumps(data,indent=2,sort_keys=True))
