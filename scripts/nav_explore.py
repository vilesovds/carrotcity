import re, subprocess, time, sys
def sh(*a): return subprocess.run(['adb',*a],capture_output=True).stdout.decode('utf-8','replace')
def dump():
    sh('shell','uiautomator','dump','/sdcard/ui.xml'); return sh('shell','cat','/sdcard/ui.xml')
def nodes(xml):
    out=[]
    for m in re.finditer(r'<node[^>]*>', xml):
        n=m.group(0); g=lambda k:(re.search(k+r'="([^"]*)"',n) or [None,''])[1]
        b=re.findall(r'-?\d+',g('bounds'))
        if len(b)==4: out.append(dict(t=g('text'),x1=int(b[0]),y1=int(b[1]),x2=int(b[2]),y2=int(b[3])))
    return out
def tap(x,y): sh('shell','input','tap',str(x),str(y))
def find(ns,key,want_click=False):
    key=key.lower()
    for n in ns:
        if n['y2']-n['y1']>12 and key in n['t'].lower():
            return n
    return None
def focus(): 
    o=sh('shell','dumpsys','window'); 
    m=re.search(r'mCurrentFocus=Window\{[^}]*\}',o); return m.group(0) if m else ''
for step in range(10):
    f=focus()
    if 'NotificationShade' in f:
        print('шторка — закрываю'); sh('shell','input','keyevent','KEYCODE_BACK'); time.sleep(2); continue
    xml=dump(); ns=nodes(xml)
    if 'ЛУКОШКО С ПРИЗАМИ' in xml: print('В ЛУКОШКЕ ✓'); sys.exit(0)
    if 'Морковск' in xml:
        l=find(ns,'лукошко')
        if l: print('→ раздел Лукошко'); 
        if l: tap((l['x1']+l['x2'])//2,(l['y1']+l['y2'])//2); time.sleep(5); continue
        print('на экране Морковск, но Лукошко не видно'); break
    j=find(ns,'джекпот')
    if j:
        print('→ карточка Джекпот'); tap((j['x1']+j['x2'])//2,(j['y1']+j['y2'])//2); time.sleep(5); continue
    if find(ns,'Искать на Ozon') or find(ns,'Каталог'):
        print('→ профиль'); tap(979,2201); time.sleep(4); continue
    print('непонятный экран:', [n['t'][:20] for n in ns if n['t'].strip()][:5]); break
print('НЕ ДОШЁЛ')
