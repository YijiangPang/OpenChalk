"""A tiny local lab to record three agent contributions, independent marks and summary."""
from pathlib import Path
import json,sys
d=Path(__file__).parent
initial=json.loads((d/'initial.json').read_text())
board=list(initial)
roles=['Noor','Sam','Jo']
for r in roles:
    if (d/(r+'.json')).exists():
        board.append(json.loads((d/(r+'.json')).read_text())['entry'])
if len(sys.argv)==1:
    print((d/'task.txt').read_text())
    for row in board:print(' | '.join(row))
    print('Current interest in T1 includes recommendations of R1 by Kai and Lee.')
else:
    role,target,body,*marks=sys.argv[1:]
    assert role==roles[len(board)-len(initial)]
    assert target in {x[0] for x in board} or target.startswith('title=')
    assert all(x in {y[0] for y in board if y[1]!=role} for x in marks)
    if target.startswith('title='):
        label='T'+str(1+sum(z[0][0]=='T' for z in board))
        target=target[6:]
    else:label=('S1' if role=='Jo' else 'R'+str(1+sum(z[0][0]=='R' for z in board)))
    payload=dict(entry=[label,role,target,body],recommend=list(dict.fromkeys(marks)))
    with (d/(role+'.json')).open('x') as f:json.dump(payload,f,indent=2)
    print(payload)
