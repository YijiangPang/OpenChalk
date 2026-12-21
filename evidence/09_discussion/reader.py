"""Replay a blind reader's access to a two-thread first page and two source opens."""
from pathlib import Path
import json,sys
root=Path(__file__).parent
def load():
    initial=json.loads((root/'initial.json').read_text())
    writers=[json.loads((root/f'{n}.json').read_text()) for n in ('Noor','Sam','Jo')]
    entries=initial+[w['entry'] for w in writers]
    source={e[0]:e for e in entries}
    def thread(x):
        while not x.startswith('T'): x=source[x][2]
        return x
    interest=[('Kai','R1'),('Lee','R1')]
    for w in writers:
        interest.extend((w['entry'][1],x) for x in w['recommend'])
    threads=[x for x in source if x.startswith('T')]
    def score(t):
        subs=[(i,u) for i,(u,x) in enumerate(interest) if thread(x)==t]
        return len({u for i,u in subs}), max((i for i,u in subs),default=-1),threads.index(t)
    ranked=sorted(threads,key=score,reverse=True)
    selected=[ranked[0]]
    for r in [w['entry'][0] for w in writers if not w['entry'][0].startswith('S')]:
        if (r.startswith('T') or any(x==r for u,x in interest)) and thread(r) not in selected: selected.append(thread(r))
    selected+= [x for x in ranked if x not in selected]
    pointers={thread(x):x for _,x in interest if x.startswith('R')}
    return source,dict(newest=threads[::-1][:2],titles=selected[:2],linked=selected[:2]),pointers
def screen(mode):
    source,methods,p=load()
    lines=[(root/'task.txt').read_text().strip()]
    for t in methods[mode]:
        lines.append(t+'  '+source[t][2]+('   > '+p[t] if mode=='linked' and t in p else ''))
    return '\n'.join(lines)
def body(x):
    src,_,_=load()
    result=src[x][3]
    for item in src.values():
        if item[0].startswith('S') and item[2]==x:
            result+='\nCollapsed replies. Summary by '+item[1]+': '+item[3]
    return result
if __name__=='__main__':
    i=int(sys.argv[1])
    mode=['titles','linked','newest','newest','titles','linked','linked','titles','newest'][i-1]
    path=root/f'reader{i}.json'
    ids=[line.split()[0] for line in screen(mode).splitlines()[1:]]
    if len(sys.argv)==2:
        print(screen(mode))
    elif len(sys.argv)==4:
        choices=sys.argv[2:4]
        allowed=set(ids)|{line.split('> ')[1] for line in screen(mode).splitlines() if '> ' in line}
        assert len(set(choices))==2 and set(choices)<=allowed
        if path.exists(): assert choices==json.loads(path.read_text())['choices']
        else:
            with path.open('x') as f:json.dump(dict(mode=mode,choices=choices),f)
        for x in choices: print(x,body(x))
    elif len(sys.argv)==3:
        data=json.loads(path.read_text())
        data['answer']=sys.argv[2]
        path.write_text(json.dumps(data,indent=2)+'\n')
        print('Recorded')
