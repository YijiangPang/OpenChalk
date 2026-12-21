"""Rescore the recorded 42 pairs of fresh-reader trials without model calls."""
import json, sys
from collections import Counter
from pathlib import Path
sys.dont_write_bytecode=True
from trial import assignment
ROOT=Path(__file__).resolve().parent


def run():
    key=json.loads((ROOT/'evaluation_only.json').read_text())
    counts={}
    observed=Counter()
    pairs=assignment()
    for n,pages in enumerate(pairs,1):
        entries=json.loads((ROOT/'records'/f'{n:02d}.json').read_text())
        assert len(entries)==len(pages)==2
        for row,page in zip(entries,pages):
            assert all(row[t]==page[t] for t in ('case','order','count_shift'))
            assert row['answer'].strip() and len(set(row['selected']))==2
            ids=row['selected']
            case=row['case']
            observed[(case,','.join(ids),row['answer'])]+=1
            cue=row['count_shift']
            condition='hidden' if cue is None else 'visible'
            counter=counts.setdefault(case+'_'+condition,Counter())
            counter['n']+=1
            target=set(key[case]['ids'])
            counter['both_designated']+=int(set(ids)==target)
            counter['any_designated']+=int(bool(set(ids)&target))
            counter['first_designated']+=int(ids[0] in target)
            counter['both_ids_in_text']+=int(all(x in row['answer'] for x in ids))
            titles=[x.split('  ')[0] for x in page['screen'].splitlines() if x.startswith('T') and '  ' in x]
            assert len(titles)==6 and set(ids)<=set(titles)
            for x in ids:
                counter['selected_'+x]+=1
                counter['position_'+str(1+titles.index(x))]+=1
                if cue is not None: counter['selected_with_count_'+str((int(x[1:])-1+cue)%6)]+=1
    assert sum(v['n'] for v in counts.values())==84
    masked=Counter(tuple(line.split('\t')[1:]) for line in (ROOT/'masked.tsv').read_text().splitlines())
    assert masked==observed
    summary={k:dict(v) for k,v in sorted(counts.items())}
    for audit in ('audit1','audit2'):
        record=json.loads((ROOT/(audit+'.json')).read_text())
        assert record['reviewed']==84 and len(set(record['failed']))==len(record['failed'])
        assert set(record['failed'])<=set(range(1,85))
        summary[audit]={'reviewed':84,'passed':84-len(record['failed'])}
    return summary


if __name__=='__main__':print(json.dumps(run(),indent=2,sort_keys=True))
