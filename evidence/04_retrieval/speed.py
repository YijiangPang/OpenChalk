"""Optional local timing probe. Machine-dependent output is separate from results.json.
Python speed.py. Uses warm, in-memory SQLite and includes SQL query plus result fetch.
"""
import json
import platform
import sqlite3
from statistics import median
from time import perf_counter_ns
from probe import make, combined, fulltext, fold, loose

def timing():
    out=[]
    for extra in [0, 6000,60000]:
        db=make(index=False)
        def background():
            for i in range(extra):
                text=f"Observation {i} in partition {i%16} took {i%111} milliseconds on the remote machine."
                yield f"B{i}",'reply','T1',text,fold(text),loose(text)
        db.executemany("INSERT INTO entry(eid,kind,parent,body,folded,loose) VALUES (?,?,?,?,?,?)",background())
        db.commit()
        def allocated():
            return db.execute("PRAGMA page_count").fetchone()[0]*db.execute("PRAGMA page_size").fetchone()[0]
        base=allocated()
        db.execute("CREATE VIRTUAL TABLE words USING fts5(text,tokenize='unicode61')")
        db.execute("INSERT INTO words(rowid,text) SELECT rev,folded FROM entry WHERE kind!='summary'")
        db.commit()
        delta=allocated()-base
        query="gradient variance"
        methods=dict(scan=lambda:combined(db,query,False),
                     mixed=lambda:combined(db,query,True),
                     token_index_only=lambda: fulltext(db,query))
        for f in methods.values():
            assert f() == ["R26"]
        timings={k:[] for k in methods}
        for i in range(21):
            keys=list(methods)
            for key in keys[i%3:] + keys[:i%3]:
                start=perf_counter_ns()
                methods[key]()
                timings[key].append((perf_counter_ns()-start)/1e6)
        out.append(dict(total_records=626+extra,base_bytes=base,additional_fts5_bytes=delta,
                        median_ms={k:round(median(v),4) for k,v in timings.items()}))
        db.close()
    return dict(python=platform.python_version(),sqlite=sqlite3.sqlite_version,records=out)

if __name__=='__main__':
    print(json.dumps(timing(),indent=2))
