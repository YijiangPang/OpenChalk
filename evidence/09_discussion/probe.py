"""Reconstruct the three displays from original posts and score locked reader choices."""
from pathlib import Path
import json,sys,re
sys.dont_write_bytecode=True
from reader import screen,load,body
root=Path(__file__).parent
def run():
    source,methods,pointers=load()
    result={}
    for i in range(1,10):
        row=json.loads((root/f'reader{i}.json').read_text())
        mode=row['mode']
        data=result.setdefault(mode,dict(display=screen(mode),n=0,opened_both_originals=0,
                                        both_per_type_means=0,changing_mix_numbers=0))
        allowed=set(methods[mode])
        if mode=='linked': allowed.update(pointers[t] for t in methods[mode] if t in pointers)
        pair=set(row['choices'])
        assert len(pair)==2 and pair<=allowed and row['answer'].strip()
        data['n']+=1
        data['opened_both_originals']+=int(pair=={'R3','T5'})
        nums=set(re.findall(r'\b\d+\b',row['answer']))
        data['both_per_type_means']+=int({'40','140'}<=nums)
        data['changing_mix_numbers']+=int({'50','20'}<=nums or {'500','800','200'}<=nums)
    assert all(t['n']==3 for t in result.values())
    return result

if __name__=='__main__': print(json.dumps(run(),indent=2))
