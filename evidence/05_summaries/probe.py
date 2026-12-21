"""Deterministic branch recovery experiment. No model or external dependencies.
Run with Python 3.10+. Output counts measure original text delivered, not comprehension.
"""
from dataclasses import dataclass
from itertools import product
from statistics import median
import json

@dataclass(frozen=True)
class Post:
    id: str
    parent: str
    rev: int
    text: str

    def render(self):
        return f'{self.id} <- {self.parent}  {self.text}\n'

@dataclass(frozen=True)
class Summary:
    id: str
    author: str
    root: str
    through: int
    rev: int
    text: str
    refs: tuple

    def render(self):
        return f'{self.id} by {self.author} through v{self.through}  {self.text}  Sources {" ".join(self.refs)}\n'

class Board:
    def __init__(self):
        self.posts={}
        self.summaries={}
        self.v=0

    def add(self, id, parent, text):
        if id in self.posts or id in self.summaries or (parent and parent not in self.posts):
            raise ValueError('invalid identity or parent')
        self.v+=1
        self.posts[id]=Post(id,parent,self.v,text)

    def branch(self, root, snapshot):
        # An immutable, acyclic, single-parent tree in commit order.
        if snapshot > self.v or root not in self.posts or self.posts[root].rev>snapshot:
            raise ValueError('unknown branch at this snapshot')
        ids=set()
        out=[]
        for p in self.posts.values():
            if p.rev>snapshot:
                break
            if p.id==root or p.parent in ids:
                ids.add(p.id)
                out.append(p)
        return out

    def summarize(self,id,author,root,through,text,refs):
        valid={p.id for p in self.branch(root,through)}
        if not set(refs)<=valid or id in self.summaries or id in self.posts:
            raise ValueError('out-of-scope citation or reused ID')
        self.v+=1
        self.summaries[id]=Summary(id,author,root,through,self.v,text,tuple(dict.fromkeys(refs)))

    def choices(self,root,snapshot):
        items=[s for s in self.summaries.values() if s.root==root and s.rev<=snapshot]
        best={}
        for s in sorted(items,key=lambda x:(x.through,x.rev),reverse=True):
            best.setdefault(s.author,s)
        return list(best.values())

    def later(self,summary,snapshot):
        s=self.summaries[summary]
        if s.rev>snapshot:
            raise ValueError('summary not yet published')
        return [p for p in self.branch(s.root,snapshot) if p.rev>s.through]

    def visible(self,root,snapshot,collapsed):
        shown=[]
        parents=set()
        for p in self.branch(root,snapshot):
            if p.id==root or p.parent in parents:
                shown.append(p.id)
                if p.id not in collapsed:
                    parents.add(p.id)
        return shown

TOPICS=[
("Did a storage regression cause the slowdown?",
 "Only the second timer includes compilation. Recheck the boundaries before attributing any change to storage.",
 "After excluding compilation at both endpoints, both runs take 100 seconds. The 18-second difference disappears.",
 "Timing log {i} records the cache setting, input size and queue depth for the same benchmark. No new paired run was performed.",
 "Storage delays look plausible given the cache and queue logs.",
 "Check how the two runs were compared.",
 "A rerun on another host is pending. It uses different hardware and cannot be directly compared to the earlier run.",
 "includes compilation"),
("Does the given lower bound imply existence of a minimizer?",
 "The set excludes both endpoints. A minimizing sequence need not have a limit in this domain, even under continuity.",
 "Take f(x) = x on (0,1). Every value is positive but the infimum is zero. The minimum is never attained.",
 "Note {i} rechecks the algebra of a lower bound for the stated continuous objective. It introduces no additional hypotheses.",
 "The proposed bound suggests the minimizer exists.",
 "Check the assumptions in the limiting argument.",
 "The reference theorem for a compact interval is available. Whether its hypotheses apply remains under discussion.",
 "excludes both endpoints")]

def make(n,pos,latepos,topic,alt,peer,parent=True):
    title,objection,late,filler,first,second,report,phrase=TOPICS[topic]
    b=Board()
    b.add('T1','',title)
    b.add('R1','T1',title)
    b.add('X1','T1','Other branch')
    for i in range(2,n+1):
        b.add(f'R{i}',f'R{i//2}',objection if i==pos else filler.format(i=i))
        if not i%10:
            b.add(f'X{i}','X1',objection) # False hit outside the branch.
    cutoff=b.v
    old=f'R{pos}'
    b.summarize('S1','Bo','R1',b.posts[f'R{n-1}'].rev,second,[old if alt else 'R4'])
    b.summarize('S2','Cy','R1',cutoff,first,['R3'])
    for j in range(1,4):
        b.add(f'L{j}',old if parent and j==latepos else 'R3',late if j==latepos else report)
    b.add('Xlate','X1',late)
    return b, old, f'L{latepos}', (old if peer else 'R6'), phrase

ARMS=['chronological','newest','newest_peer_parents','one_summary','one_and_parents','alternatives','alternatives_peer','all_pointers','peer_first','plus_known_phrase']
BUDGETS=[1000,2000,4000]

def route(b,arm,peer,phrase):
    """Cost includes exact root, controls, previews and all delivered source lines.
    The scripted order does not receive the designated old or late target IDs.
    A parent ID printed on a row is metadata, never another source body.
    """
    now=b.v
    allposts=b.branch('R1',now)
    yield ('',f'R1 at v{now} | {len(allposts)-1} replies\n')
    yield ('R1',allposts[0].render())
    seen={'R1'}
    if arm in ('newest','newest_peer_parents'):
        recent=list(reversed(allposts[1:]))
        if arm=='newest_peer_parents':
            # Baseline gets the same peer link and an equal number of new rows.
            yield ('',f'Peer {peer} | Expand | Search\n')
            for group in (recent[:3],[b.posts[p.parent] for p in recent[:3]],[b.posts[peer]]):
                for p in group:
                    if p.id not in seen:
                        seen.add(p.id)
                        yield (p.id,p.render())
        for p in recent:
            if p.id not in seen:
                yield (p.id,p.render())
        return
    if arm!='chronological':
        choices=b.choices('R1',now)
        shown=choices[:1] if arm in ('one_summary','one_and_parents') else choices[:2]
        for s in shown:
            yield ('',s.render())
        later=b.later(shown[0].id,now)
        haspeer=arm in ('alternatives_peer','all_pointers','peer_first','plus_known_phrase')
        yield ('',f'{len(later)} after {shown[0].id} | Expand | History | Search'+
               (f' | Peer {peer}' if haspeer else '')+'\n')
        batches=[('Later',later)]
        if arm=='plus_known_phrase':
            batches.append(('Find', [p for p in allposts if phrase in p.text]))
        if arm=='peer_first':
            batches.append(('Peer',[b.posts[peer]]))
        if arm in ('one_and_parents','all_pointers','peer_first','plus_known_phrase'):
            batches.append(('Parents',[b.posts[p.parent] for p in later]))
        batches.append(('Sources',[b.posts[r] for s in shown for r in s.refs]))
        if haspeer and arm!='peer_first':
            batches.append(('Peer',[b.posts[peer]]))
        for label,batch in batches:
            if any(p.id not in seen for p in batch):
                yield ('',label+'\n')
            for p in batch:
                if p.id not in seen:
                    yield (p.id,p.render())
                    seen.add(p.id)
        yield ('','Expand remaining originals\n')
    for p in allposts:
        if p.id not in seen:
            yield (p.id,p.render())

def invariant_tests():
    b,old,late,peer,phrase=make(24,14,2,0,True,True)
    before=b.v
    b.summarize('S3','Di','R7',before,'Nested branch.',[old,late])
    b.summarize('S4','Cy','R1',b.summaries['S1'].through,'Submitted later on older context.',[])
    b.add('new',old,'Arrival during pagination')
    assert [s.id for s in b.choices('R1',b.v)]==['S2','S1']
    assert [s.id for s in b.choices('R7',b.v)]==['S3']
    assert [p.id for p in b.later('S2',before)]==['L1','L2','L3']
    assert [p.id for p in b.later('S1',before)]==['R24','L1','L2','L3']
    assert [p.id for p in b.later('S2',b.v)]==['L1','L2','L3','new']
    assert [p.id for p in b.later('S3',b.v)]==['new']
    assert b.visible('R1',before,{'R1','R7'})==['R1']
    shown=b.visible('R1',before,{'R7'})
    assert 'R7' in shown and old not in shown and late not in shown
    full=b.visible('R1',before,set())
    assert len(full)==len(set(full))==27 and old in full and late in full
    assert 'Xlate' not in full
    cutoff=b.summaries['S2'].through
    denied=[]
    for case,through,ref in [('future',b.v+1,old),('pre_root',1,old),
                             ('outside_branch',cutoff,'X1'),('post_cutoff',cutoff,late),
                             ('summary_as_original',b.v,'S1'),('unknown',b.v,'X99')]:
        try:
            b.summarize('Bad','Ada','R1',through,'Test',[ref])
        except ValueError:
            denied.append(case)
        else:
            raise AssertionError(case)
    return dict(rejected=denied, nested_fold_visible=len(shown), fully_expanded=len(full),
                late_at_snapshot=3,late_after_refresh=4)

def experiment():
    obs=[]
    for n,i,latepos,topic,alt,peer,parent in product([24,96,384],range(8),range(1,4),range(2),[False,True],[False,True],[False,True]):
        pos=1+(2*i+1)*n//16
        assert 1<pos<n and pos not in [3,4,6]
        b,old,late,link,phrase=make(n,pos,latepos,topic,alt,peer,parent)
        for arm in ARMS:
            cost=0
            when={}
            overview=0
            for id,txt in route(b,arm,link,phrase):
                cost+=len(txt)
                if id=='' and ('Expand | History' in txt or 'Peer ' in txt and 'Expand | Search' in txt):
                    overview=cost
                if id:
                    assert id not in when
                    when[id]=cost
            assert set(when)=={p.id for p in b.branch('R1',b.v)}
            if arm in ('chronological','newest'):
                overview=cost
            obs.append(dict(n=n,arm=arm,alt=alt,peer=peer,parent=parent,old=when[old],late=when[late],
                            both=max(when[old],when[late]),overview=overview,total=cost))
    def stats(items):
        return dict(trials=len(items),
            median_chars={k:median(row[k] for row in items) for k in ['overview','both','total']},
            delivered={str(b):{k:sum(row[k]<=b for row in items) for k in ['old','late','both']} for b in BUDGETS})
    by_arm={arm:stats([r for r in obs if r['arm']==arm]) for arm in ARMS}
    by_size={str(n):{arm:stats([r for r in obs if r['n']==n and r['arm']==arm]) for arm in ARMS} for n in [24,96,384]}
    cue={f'other_summary={alt},peer={peer},parent={parent}':stats([r for r in obs if r['arm']=='all_pointers' and r['alt']==alt and r['peer']==peer and r['parent']==parent]) for alt,peer,parent in product([False,True],repeat=3)}
    assert len(obs)==1152*len(ARMS)
    assert all(by_arm[a]['delivered']['1000']['late']==1152 for a in ARMS if a!='chronological')
    assert by_arm['all_pointers']['delivered']['2000']['both']==1032
    assert by_arm['one_summary']['delivered']['2000']['both']==240
    assert by_arm['plus_known_phrase']['delivered']['1000']['both']==1152
    return dict(by_arm=by_arm, by_original_count=by_size, alternative_and_peer_by_cue=cue,
                invariants=invariant_tests())
if __name__=='__main__':
    print(json.dumps(experiment(),sort_keys=True,indent=2))
