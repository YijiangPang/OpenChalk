"""Deterministic retrieval comparison. Python stdlib and SQLite with FTS5 + trigram.
Run: python probe.py > results.json. All data are synthetic and embedded.
"""
from collections import Counter
import json
import re
import sqlite3
import unicodedata as ud

# Each row has group, query, designated evidence, related but non-target distractor.
# No algorithm sees the query grouping or gold ID. Newer distractors challenge recency.
FIXTURE = [
    ("code", "beta_2", "Adam test uses beta_2 = 0.999.", "Ablation beta 2 changes the schedule."),
    ("code", "Δt_ms", "Record Δt_ms in the trace.", "Rename Δt ms after plotting."),
    ("code", "BatchID", "The loader still requires BatchID.", "The new field batchid was retired."),
    ("code", "loss.backward()", "Call loss.backward() after reduction.", "Trace loss backward in the report."),
    ("code", "solver/v2.py", "Restore src/solver/v2.py from revision 31.", "Earlier solver v2 py file in docs."),
    ("code", "A+B", "Check whether A+B is invertible.", "The unrelated A-B is singular."),
    ("math", "x≥0", "Project onto x≥0 at each step.", "Projection onto x≤0 is infeasible."),
    ("math", "ℝ²", "Consider ℝ² with the taxicab metric.", "R2 refers to the second reply."),
    ("math", "η", "Use the smallest η permitted by the lemma.", "Use the stronger assumption if available."),
    ("math", "∇", "Here ∇ denotes the spatial gradient.", "The difference operator is Δ."),
    ("math", "ε→0", "The proof takes ε→0 before averaging.", "Strictly require ε>0 in the loop."),
    ("math", "p<2", "The tail model allows p<2.", "A separate run used p>2."),
    ("fragment", "mpilat", "Compilation accounts for the timing gap.", "Only startup was timed."),
    ("fragment", "rflowE", "The exception was OverflowError.", "A different stack trace is attached."),
    ("fragment", "ader.pref", "Disable loader.prefetch for diagnosis.", "Workers were already disabled."),
    ("fragment", "d9e", "Inspect baseline f0d9e3b.", "I used revision 601b."),
    ("fragment", "预热", "必须排除预热阶段再计时。", "结果仅供参考。"),
    ("fragment", "通信延迟", "初始通信延迟可能较大。", "测量稳态开销。"),
    ("typography", "naïve", "A nai\u0308ve implementation took 3 seconds.", "The baseline is handwritten."),
    ("typography", "STRASSE", "The old label is Straße.", "The directory was moved."),
    ("typography", "CACHE HIT", "No cache hit in run 7.", "Get the stored result."),
    ("typography", "stage 2", "The log says stage ２ completed.", "Check the third stage only."),
    ("typography", "L2", "Use L₂ regularization in this arm.", "The penalty remains optional."),
    ("typography", "resume", "Proceed from the résumé checkpoint.", "A checkpoint is available online."),
    ("words", "warmup timing", "The timing includes kernel warmup.", "Plot separate warmup results."),
    ("words", "gradient variance", "Variance of the gradient fell by half.", "Variance estimates are noisy."),
    ("words", "optimizer memory", "Memory rose after an optimizer change.", "The optimizer ran faster."),
    ("words", "stream overlap", "The trace shows overlap on another stream.", "Create a separate stream."),
    ("words", "bias correction", "Disabling correction introduced measurable bias.", "The estimate shows bias."),
    ("words", "timer boundary", "The boundary moved when we changed the timer.", "The timer has low precision."),
    ("hard", "machine start cost", "Hardware initialization adds 8 seconds.", "We measured latency."),
    ("hard", "data ingestion stall", "The loader blocked on disk reads.", "The network is quiet."),
    ("hard", "learning rate", "The step size was halved.", "The run used a new schedule."),
    ("hard", "syncronize", "Synchronize the GPU before measuring.", "The clock is precise."),
    ("hard", "variance bursts", "Rare spikes dominate the second moment.", "The tail estimate is noisy."),
    ("hard", "checkpoint missing", "The last snapshot disappeared overnight.", "I still have the config."),
]
# No source contains these as the intended exact literals. Detect unwanted relaxations.
ABSENT = ["x<0", "p=2", "A/B", "beta-2", "ε<0", "loss->backward"]
METHODS = ["raw", "nfkc", "fts_and", "trigram", "combined", "no_fts"]


def fold(s):
    return ud.normalize("NFC", ud.normalize("NFC", s).casefold())


def loose(s):
    return ud.normalize("NFKC", s).casefold()


def terms(s):
    return re.findall(r"[^\W_]+", fold(s))


def quote(s):
    return '"' + s.replace('"', '""') + '"'


def make(index=True):
    db = sqlite3.connect(":memory:")
    db.execute("""CREATE TABLE entry (
        rev INTEGER PRIMARY KEY, eid TEXT UNIQUE, kind TEXT, parent TEXT,
        body TEXT, folded TEXT, loose TEXT
    )""")
    def add(eid, kind, parent, body):
        db.execute("INSERT INTO entry(eid,kind,parent,body,folded,loose) VALUES (?,?,?,?,?,?)",
                   (eid, kind, parent, body, fold(body), loose(body)))
    for j in range(1, 7):
        add(f"T{j}", "thread", None, f"Working log {j}")
    for j, (_, _, text, _) in enumerate(FIXTURE, 1):
        add(f"R{j}", "reply", f"T{(j-1)//6+1}", text)
    for j, (_, _, _, distractor) in enumerate(FIXTURE, 1):
        add(f"D{j}", "reply", f"T{(j-1)//6+1}", distractor)
    # Additional near-domain discussion mixed into the same six threads.
    subjects = ["calibration", "metrics", "device", "logger", "memory", "storage", "boundary", "bias"]
    actions = ["trace", "repeat", "interrupt", "report", "record", "compare", "archive", "inspect"]
    for j in range(512):
        add(f"N{j}", "reply", f"T{j%6+1}",
            f"Run #{j} — {actions[(j//8)%8]} {subjects[j%8]} on worker {j//64}.")
    for j, (_, _, text, _) in enumerate(FIXTURE, 1):
        add(f"S{j}", "summary", f"T{(j-1)//6+1}", f"Review note. {text}")
    if index:
        for table, tokenizer in [("words", "unicode61"), ("tri", "trigram")]:
            db.execute(f"CREATE VIRTUAL TABLE {table} USING fts5(text,tokenize='{tokenizer}')")
            db.execute(f"""INSERT INTO {table}(rowid,text)
                         SELECT rev,folded FROM entry WHERE kind!='summary'""")
    db.commit()
    return db


def literal(db, q, mode, include=False):
    col, value = {"raw":("body",q),"nfkc":("loose",loose(q)),"nfc":("folded",fold(q))}[mode]
    sql=f"SELECT eid FROM entry WHERE (? OR kind!='summary') AND instr({col},?)>0 ORDER BY rev DESC"
    return [r[0] for r in db.execute(sql, (include,value))]


def fulltext(db, q, tri=False):
    table = "tri" if tri else "words"
    expr = quote(fold(q)) if tri else ' AND '.join(quote(t) for t in terms(q))
    if not expr:
        return []
    return [r[0] for r in db.execute(
        f"""SELECT e.eid FROM {table} JOIN entry e ON e.rev={table}.rowid
            WHERE {table} MATCH ? ORDER BY bm25({table}), e.rev DESC""", (expr,))]


def combined(db, q, index=True):
    if not q.strip():
        raise ValueError("Empty query")
    ids = literal(db,q,"raw") + literal(db,q,"nfc")
    # Never silently convert an inequality or identifier into a bag of tokens.
    ts = fold(q).split()
    if len(ts)>=2 and all(t.isalnum() for t in ts):
        if index:
            ids += fulltext(db,q)
        else:
            # Only tokenize candidate rows with all typed substrings present.
            where = " AND ".join("instr(folded, ?)>0" for t in ts)
            ids += [eid for eid,s in db.execute(
                f"SELECT eid,folded FROM entry WHERE kind!='summary' AND {where} ORDER BY rev DESC",ts)
                if set(ts) <= set(terms(s))]
    return list(dict.fromkeys(ids))


def run():
    db, plain = make(), make(False)
    methods = dict(raw=lambda q: literal(db,q,"raw"), nfkc=lambda q:literal(db,q,"nfkc"),
                   fts_and=lambda q:fulltext(db,q), trigram=lambda q:fulltext(db,q,True),
                   combined=lambda q:combined(db,q), no_fts=lambda q:combined(plain,q,False))
    assert list(methods)==METHODS
    counts = {m: Counter(top1=0,top3=0,any=0) for m in METHODS}
    groups = {g:Counter({m:0 for m in METHODS}) for g,*_ in FIXTURE}
    absent = {m:{q:f(q)[:3] for q in ABSENT} for m,f in methods.items()}
    pooled, originals = Counter(top1=0,any=0),Counter(top1=0,any=0)
    rows = []
    for j,(group,q,body,_) in enumerate(FIXTURE,1):
        target = f"R{j}"
        assert db.execute("SELECT body FROM entry WHERE eid=?", (target,)).fetchone()==(body,)
        ranks, first = {}, {}
        for m,f in methods.items():
            hits=f(q)
            rank=hits.index(target)+1 if target in hits else None
            ranks[m]=rank
            first[m]=hits[0] if hits else None
            counts[m]["top1"]+=rank==1
            counts[m]["top3"]+=rank is not None and rank<=3
            counts[m]["any"]+=rank is not None
            groups[group][m]+=rank==1
        for include,d in [(True,pooled),(False,originals)]:
            hits=literal(db,q,"raw",include)
            d["top1"]+=hits[:1]==[target]
            d["any"]+=target in hits
        rows.append(dict(group=group,query=q,target=target,ranks=ranks,first=first))
    assert not any(absent["raw"].values()) and not any(absent["combined"].values())
    assert db.execute("SELECT COUNT(*) FROM entry").fetchone()[0] == 626
    for q in ['" OR *', 'index:motif', 'near OR AND', "a%b_", "']) --", "a OR b"]:
        combined(db,q)
    # Source text must survive normalization and a lossy index.
    original = db.execute("SELECT body FROM entry WHERE eid='R19'").fetchone()[0]
    assert original != fold(original) and "nai\u0308ve" in original
    assert not plain.execute("SELECT name FROM sqlite_master WHERE name IN ('words','tri')").fetchall()
    db.close()
    plain.close()
    return dict(records=626,originals=590,queries=len(FIXTURE),id_roundtrips=len(rows),
                counts=counts,group_top1=groups,absent_nonempty={m:sum(bool(v) for v in a.values())
                for m,a in absent.items()},absent_first3=absent,raw_with_summaries=pooled,
                raw_originals_only=originals,details=rows)


if __name__=="__main__":
    print(json.dumps(run(), sort_keys=True, indent=2, ensure_ascii=False))
