"""A deterministic replay of exogenous discussion events. Python 3.10+, no dependencies."""
from collections import Counter, defaultdict
from math import ceil
from random import Random
import json

# Each visit admits one independent reader, unrelated to the contributing accounts.
# All policies replay identical histories. The only private state is the exposure queue.
SEEDS = 48
TICKS = 36
N0 = 12
POLICIES = ('newest','respondents','breadth','last_mark','decay4','decay16',
            'shuffle','oldest1','freshest1','alternate','drain','marked_drain')
PROFILE = {
    # visible rows, new threads per visit, initial votes, extra chat pair, correction every n
    'reference': (4,1,True,False,3),
    'two_rows': (2,1,True,False,3),
    'six_rows': (6,1,True,False,3),
    'chatty': (4,1,True,True,3),
    'sparse': (4,1,False,False,3),
    'burst': (4,3,True,False,3),
    'reverse': (4,1,True,False,3),
    'quiet': (4,1,False,False,0),
}

def history(seed, rows, arrivals, initial, chatty, interval, reverse=False):
    rng = Random(3871+seed)
    top = rng.sample(range(N0), N0)  # avoid coupling 'strongest' with creation order
    anchors = set(top[:2])
    next_two = set(top[2:4])
    busy = top[-1]
    active = defaultdict(dict)  # root -> participant -> latest retained activation
    replies = defaultdict(dict)
    pointer = {}                # root -> newest recommended reply
    seq = 0
    if initial:
        for i, count in enumerate([5,4,3,3,2,2,1,1]):
            for agent in range(count):
                seq += 1
                active[top[i]][agent] = (-1,seq)
    schedule = list(range(N0))
    rng.shuffle(schedule)
    random_order = Random(7919+seed)
    size=N0
    opportunities=[]
    frames=[]
    for tick in range(TICKS):
        batch=[]
        for _ in range(arrivals):
            batch.append((size,None,tick))
            size += 1
        if interval and tick % interval == 0:
            # Exactly one late objection per old thread, order shuffled. A previous
            # recommender (when available) points at the new peer-authored reply.
            root = schedule[tick//interval]
            seq += 1
            pointer[root]=seq
            active[root][0] = (tick,seq)
            replies[root][11]=(tick,seq)
            batch.append((root,seq,tick))
        # Other respondents are independent of marks. Root authors are outside
        # this pool. These replies carry no recommendation.
        for j in range(3):
            seq+=1
            replies[rng.randrange(size)][rng.randrange(6,11)]=(tick,seq)
        if chatty:
            for j in range(20):
                seq+=1
                replies[busy][12+j%2]=(tick,seq)
        # Stable timestamps, latest receipt then newest thread as tie breaker.
        ids=range(size)
        newest=list(reversed(ids))
        def vote_key(t):
            return (len(active[t]),max(active[t].values(),default=(-2,-1)),t)
        def activity_key(t):
            fresh=[(s,n) for s,n in replies[t].values() if s>tick-4]
            return (len(fresh),max(fresh,default=(-2,-1)),t)
        def weighted(t,h):
            return (sum(2**((s-tick)/h) for s,n in active[t].values()),
                    max(active[t].values(),default=(-2,-1)), t)
        orders=dict(newest=newest,
           respondents=sorted(ids,key=activity_key,reverse=True),
           breadth=sorted(ids,key=vote_key,reverse=True),
           last_mark=sorted(ids,key=lambda t:(max(active[t].values(),default=(-2,-1)),t),reverse=True),
           shuffle=random_order.sample(newest,size))
        for h in (4,16):
            orders['decay'+str(h)]=sorted(ids,key=lambda t:weighted(t,h),reverse=True)
        if reverse:
            batch.reverse()
        frames.append((batch,orders,pointer.copy()))
        opportunities.extend(batch)
    return frames,opportunities,anchors,next_two,busy

def render(policy,orders,ptr,queue,k):
    baseline=orders.get(policy,orders['breadth'])
    if policy not in ('oldest1','freshest1','alternate','drain','marked_drain') or not queue:
        return [(root,ptr.get(root)) for root in baseline[:k]]
    # One row may discharge a thread and its earliest pending reply together.
    pending=queue[::-1] if policy=='freshest1' else queue
    if policy=='marked_drain':
        pending=sorted(queue,key=lambda q:q[1] is None)
    owed={}
    for root,reply,_ in pending:
        if owed.get(root) is None:
            owed[root]=reply
    roots=[]
    for i in range(k):
        discovery=(i%2==1) if policy=='alternate' else (i==k-1)
        if policy in ('drain','marked_drain'):
            discovery=i>0
        candidate=next((t for t in owed if t not in roots),None) if discovery else None
        if candidate is None:
            candidate=next(t for t in baseline if t not in roots)
        roots.append(candidate)
    return [(t,owed.get(t) or ptr.get(t)) for t in roots]

def measure(trace,k,policy):
    frames,targets,anchors,next_two,busy=trace
    queue=[]
    seen={}
    totals=Counter()
    for now,(batch,orders,ptr) in enumerate(frames):
        queue.extend(batch)
        page=render(policy,orders,ptr,queue,k)
        roots=set(t for t,r in page)
        assert len(roots)==k
        totals['anchor']+=len(roots & anchors)
        totals['next_two']+=len(roots & next_two)
        totals['chat']+=busy in roots
        remaining=[]
        for item in queue:
            t,r,s=item
            if (t in roots if r is None else (t,r) in page):
                seen[item]=(now-s, bool(roots & anchors))
            else:
                remaining.append(item)
        queue=remaining
    # Use only cohorts with three complete opportunities at exact ID display.
    for item in targets:
        if item[-1]>TICKS-3:
            continue
        metric='thread' if item[1] is None else 'reply'
        totals[metric+'_eligible']+=1
        lag,pair=seen.get(item,(TICKS+1,False))
        if lag<3:
            totals[metric]+=1
            if metric=='reply' and pair:
                totals['paired']+=1
        if lag<=TICKS:
            totals[metric+'_ever']+=1
    return totals

def compare(profile):
    config=PROFILE[profile]
    data={p:Counter() for p in POLICIES}
    for seed in range(SEEDS):
        trace=history(seed,*config, reverse=profile=="reverse")
        for p in POLICIES:
            data[p].update(measure(trace,config[0],p))
    def rate(x,n):
        return round(100*x/n,2) if n else None
    def summary(d):
        return dict(anchor_slots_retained=rate(d['anchor'],2*TICKS*SEEDS) if config[2] else None,
                    next_two_retained=rate(d['next_two'],2*TICKS*SEEDS) if config[2] else None,
                    thread_in_3=rate(d['thread'],d['thread_eligible']),
                    reply_in_3=rate(d['reply'],d['reply_eligible']),
                    reply_with_anchor=rate(d['paired'],d['reply_eligible']) if config[2] else None,
                    thread_by_end=rate(d['thread_ever'],d['thread_eligible']),
                    reply_by_end=rate(d['reply_ever'],d['reply_eligible']),
                    busy_on_page=rate(d['chat'],TICKS*SEEDS))
    table={p:summary(data[p]) for p in POLICIES}
    if profile=='quiet':
        assert all(table['newest']==table[p] for p in ('breadth','last_mark','decay4','decay16'))
    return {'parameters':config,'percentages':table,'raw_counts':data}

def pointer_probe():
    active={}
    def add(who,target,t):
        active.setdefault((who,target),t)
    def counts():
        return Counter(t for a,t in active)
    def latest():
        return max(active,key=active.get)[1]
    add('Cy','R2',1)
    add('Dee','R2',2)
    add('Cy','R99',3)
    add('Cy','R2',4)
    assert latest()=='R99' and counts().most_common()[0][0]=='R2'
    assert len({a for a,t in active})==2
    seq=[]
    for n in range(4):
        seq.append({'newer_unrelated_marks':n,'most_recommended':counts().most_common()[0][0],
                    'latest':latest(),'all_live':len(counts())})
        add('Cy',f'R{100+n}',5+n)
    active.pop(('Cy','R99'))
    assert len({a for a,t in active})==2 and 'R99' not in counts()
    return seq

def tie_probe():
    trials=0
    for n in range(1,33):
        for k in range(1,n+1):
            positions=[(i*k+j)%n for i in range(ceil(n/k)) for j in range(k)]
            assert set(positions)==set(range(n))
            assert len(set(positions[:-k]))<n
            trials+=1
    return {'checked':trials,'expected_distinct_8_choose_2_after_4':8*(1-(1-2/8)**4)}

def service_probe():
    """Bound for continuous tickets, including repeated roots and later arrivals."""
    trials=0
    for seed in range(120):
        rng=Random(3114+seed)
        roots=list(range(9))
        # q preceding replies and then a fixed candidate reply with ID q+1.
        q=seed%20
        for k in (2,3,5):
            x=(rng.randrange(len(roots)),q+1,0)
            queue=[(rng.randrange(len(roots)),j+1,0) for j in range(q)]+[x]
            serial=q+1
            for tick in range(q+1):
                for _ in range(rng.randrange(9)):
                    serial+=1
                    queue.append((rng.randrange(len(roots)),serial,tick+1))
                # Only x must be eligible at the visits counted for its bound.
                permitted=[z for z in queue if z==x or rng.random()<0.6]
                order={'breadth':rng.sample(roots,len(roots))}
                page=render('drain',order,{},permitted,k)
                assert permitted[0][:2] in page
                if x[:2] in page:
                    break
                queue=[z for z in queue if z[:2] not in page]
            else:
                raise AssertionError('candidate missed its exposure bound')
            trials+=1
    return trials

def main():
    result={'service_bound_checks':service_probe(),'seeds':SEEDS,'visits_per_run':TICKS,'policies':POLICIES,'tie':tie_probe(),
            'pointer':pointer_probe(),'scenarios':{s:compare(s) for s in PROFILE}}
    print(json.dumps(result,sort_keys=True,indent=2))

if __name__=='__main__':
    main()
