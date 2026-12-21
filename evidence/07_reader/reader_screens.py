"""Generate balanced reader trials. No network, model, external package or credentials."""
import argparse
import json
from pathlib import Path
from collections import Counter
from itertools import product

DEBUG = dict(
    task="A benchmark took 18% longer after an update. Investigate the reported slowdown.",
    titles=["Storage stall observed during the slow run",
            "Regression isolated to version 2.4 in repeat runs",
            "Old and new per-step timing traces",
            "GPU utilization dipped on the updated build",
            "Start and stop events in both timer scripts",
            "Warm cache results from a different machine"],
    sources=["An unrelated process stalled the disk for 0.1 seconds during setup, before either timer began.",
             "Three repeats with the original harness reported totals of 100 seconds on 2.3 and 118 on 2.4.",
             "The same 1000 measured steps took 100 seconds on each build. A separate compilation trace records 18 seconds on 2.4.",
             "GPU utilization fell briefly during setup and returned to baseline before the measured steps.",
             "Version 2.3 starts its timer after compilation. Version 2.4 starts before compilation. Both stop after the last step.",
             "On a different host I measured 91 seconds with a warm cache. I did not record the version."],
    key=["T3","T5"],
    rationale="The timer boundaries differ. Compilation accounts for the 18-second gap while the measured steps are unchanged.")
PROOF = dict(
    task="A proof claims the minimum is attained. Check whether the supplied assumptions justify that step.",
    titles=["Assumptions in the statement under review",
            "Comparison with the differentiable case",
            "A proposed proof using a minimizing sequence",
            "A related result about closed intervals",
            "Notes on the lower bound in the argument",
            "A one-dimensional example from the appendix"],
    sources=["The domain is (0,1). The function is continuous and bounded below. No endpoint value is assumed.",
             "If an interior differentiable minimum exists, its derivative is zero.",
             "The author takes a sequence approaching the infimum and asserts its limiting point belongs to the domain.",
             "Continuity on a closed bounded interval guarantees attainment. This argument uses compactness.",
             "A finite lower bound ensures the infimum is finite for a nonempty, real-valued domain.",
             "On (0,1) consider f(x)=x. Its infimum is 0 and every permitted point has positive value."],
    key=["T1","T6"],
    rationale="The domain excludes its endpoints. The example meets the stated conditions yet never attains zero.")

def make():
    rows=[]
    sources={}
    keys={}
    for name, case in [('debug',DEBUG), ('proof',PROOF)]:
        sources[name]={f'T{i+1}':t for i,t in enumerate(case['sources'])}
        keys[name]=dict(ids=case['key'], rationale=case['rationale'])
        pairs=Counter()
        crosses=Counter()
        for order in range(6):
            # Six Williams sequences balance position and each ordered adjacent pair.
            ids=[(i+order)%6 for i in (0,1,5,2,4,3)]
            pairs.update(zip(ids,ids[1:]))
            for shift in [None,*range(6)]:
                counts=None if shift is None else [(i+shift)%6 for i in range(6)]
                lines=[]
                for position,i in enumerate(ids):
                    suffix='' if counts is None else f'  [peer recommendations {counts[i]}]'
                    if counts is not None:
                        crosses[(i,position,counts[i])]+=1
                    lines.append(f"T{i+1}  {case['titles'][i]}{suffix}")
                screen=case['task']+'\nChoose exactly two IDs to open first. Return only the IDs in order.\n\n'+'\n'.join(lines)
                rows.append(dict(case=name, order=order, count_shift=shift, screen=screen))
        if len(pairs)!=30 or set(pairs.values())!={1}:
            raise ValueError('unbalanced title neighbors')
        if len(crosses)!=216 or set(crosses.values())!={1}:
            raise ValueError('unbalanced position and count')
    if len(rows)!=84 or len({r['screen'] for r in rows})!=84:
        raise ValueError('unexpected number of screens')
    return {'screens.jsonl': ''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in rows),
            'sources.json':json.dumps(sources,indent=2)+'\n',
            'evaluation_only.json':json.dumps(keys,indent=2)+'\n'}

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args=parser.parse_args()
    for name,content in make().items():
        dest=Path(__file__).resolve().parent/name
        if args.check:
            if dest.read_text(encoding='utf8')!=content:
                raise ValueError(f'changed fixture: {name}')
        else:
            dest.write_text(content,encoding='utf8')
    print('Verified 84 distinct first screens, six positions, all ordered neighbors and balanced count assignments.')
