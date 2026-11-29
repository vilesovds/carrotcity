import re, subprocess, time
def sh(*a):
    return subprocess.run(['adb',*a],capture_output=True).stdout.decode('utf-8','replace')
def dump():
    sh('shell','uiautomator','dump','/sdcard/ui.xml'); return sh('shell','cat','/sdcard/ui.xml')
def nodes(xml):
    out=[]
    for m in re.finditer(r'<node[^>]*>', xml):
        n=m.group(0); g=lambda k:(re.search(k+r'="([^"]*)"',n) or [None,''])[1]
        b=re.findall(r'-?\d+',g('bounds'))
        if len(b)==4: out.append(dict(t=g('text'),cl=g('clickable'),x1=int(b[0]),y1=int(b[1]),x2=int(b[2]),y2=int(b[3])))
    return out
def tapnode(n):
    sh('shell','input','tap',str((n['x1']+n['x2'])//2),str((n['y1']+n['y2'])//2))
def find(ns, *keys):
    for n in ns:
        low=n['t'].lower()
        if n['y2']-n['y1']>10 and all(k.lower() in low for k in keys): return n
    return None
for step in range(8):
    xml=dump(); ns=nodes(xml)
    if 'ЛУКОШКО С ПРИЗАМИ' in xml:
        print('МЫ В ЛУКОШКЕ'); break
    j=find(ns,'джекпот')
    if j: print('тап по карточке Джекпот'); tapnode(j); time.sleep(4); continue
    l=find(ns,'лукошко')
    if l and 'Морковск' in xml: print('тап по Лукошко'); tapnode(l); time.sleep(5); continue
    if 'Профиль' in xml or 'Профиль' in xml:
        print('на профиле — скроллю вверх к джекпоту')
        sh('shell','input','swipe','540','700','540','1900','300'); time.sleep(2); continue
    print('не нашёл нужное, открываю профиль'); sh('shell','input','tap','979','2201'); time.sleep(4)
xml=dump()
for n in nodes(xml):
    if n['y2']-n['y1']>10 and n['t'].strip():
        print(f"  {n['t'][:40]!r} [{n['x1']},{n['y1']}][{n['x2']},{n['y2']}]")
