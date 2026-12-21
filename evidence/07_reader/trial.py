"""First two IDs selected per case by a paired, blind reader.
    python trial.py 1                       # display the two tasks
    python trial.py 1 T1 T2 T3 T4           # open the chosen sources and log
    python trial.py 1 'short explanation' 'short explanation' finish
"""
from pathlib import Path
import json, sys, random
ROOT=Path(__file__).resolve().parent
def assignment():
    rows=[json.loads(l) for l in (ROOT/'screens.jsonl').read_text().splitlines()]
    # Pair each reader with one question of each type. Hidden vs visible blocks
    # matched to avoid exposure to displayed totals in the hidden condition.
    rng=random.Random(28174)
    blocks=[]
    for hidden in [True,False]:
        groups=[[i for i,r in enumerate(rows) if r['case']==case and
                 (r['count_shift'] is None)==hidden] for case in ['debug','proof']]
        for g in groups: rng.shuffle(g)
        group=[list(pair) if j%2==0 else list(pair[::-1]) for j,pair in enumerate(zip(*groups))]
        blocks+=group
    rng.shuffle(blocks)
    assert sorted(x for v in blocks for x in v)==list(range(84))
    return [[rows[i] for i in pair] for pair in blocks]

def main():
    i=int(sys.argv[1])
    if not 1<=i<=42: raise ValueError(i)
    path=ROOT/'records'/f'{i:02d}.json'
    rows=assignment()[i-1]
    if len(sys.argv)==2:
        for j,r in enumerate(rows): print(f"Question {j+1}\n"+r['screen']+'\n')
    elif len(sys.argv)==6:
        result=[]
        sources=json.loads((ROOT/'sources.json').read_text())
        for j,r in enumerate(rows):
            answer=sys.argv[2+2*j:4+2*j]
            if len(set(answer))!=2 or not all(x in sources[r['case']] for x in answer):
                raise ValueError('Choose two distinct displayed IDs per question.')
            result.append(dict(case=r['case'],order=r['order'],count_shift=r['count_shift'],selected=answer))
        if path.exists():
            previous=json.loads(path.read_text())
            if any(prev['selected']!=new['selected'] for prev,new in zip(previous,result)):
                raise ValueError('Choices already locked.')
        else:
            with open(path,'x') as out: json.dump(result,out,indent=2)
        for j,r in enumerate(result):
            print('Question',j+1)
            for x in r['selected']:print(x,sources[r['case']][x])
    elif len(sys.argv)==5 and sys.argv[-1]=='finish':
        record=json.loads(path.read_text())
        for r,t in zip(record,sys.argv[2:4]):
            assert t.strip()
            r['answer']=t.strip()
        path.write_text(json.dumps(record,indent=2)+'\n')
        print('Recorded.')
    else:raise ValueError('Unexpected arguments.')
if __name__=='__main__': main()
