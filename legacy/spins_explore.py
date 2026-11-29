import re, subprocess, time, sys

def sh(*a, binary=False):
    r = subprocess.run(['adb', *a], capture_output=True)
    return r.stdout if binary else r.stdout.decode('utf-8', 'replace')

def dump():
    sh('shell', 'uiautomator', 'dump', '/sdcard/ui.xml')
    return sh('shell', 'cat', '/sdcard/ui.xml')

def nodes(xml):
    out = []
    for m in re.finditer(r'<node[^>]*>', xml):
        n = m.group(0)
        g = lambda k: (re.search(k + r'="([^"]*)"', n) or [None, ''])[1]
        b = re.findall(r'-?\d+', g('bounds'))
        if len(b) == 4:
            out.append(dict(text=g('text'), cls=g('class').split('.')[-1],
                            x1=int(b[0]), y1=int(b[1]), x2=int(b[2]), y2=int(b[3])))
    return out

def ensure_awake():
    acted = []
    w = sh('shell', 'dumpsys', 'window')
    p = sh('shell', 'dumpsys', 'power')
    asleep = 'mWakefulness=Asleep' in p or 'mWakefulness=Dozing' in p
    locked = 'isKeyguardShowing=true' in w or 'mDreamingLockscreen=true' in w
    if asleep:
        sh('shell', 'input', 'keyevent', 'KEYCODE_WAKEUP'); time.sleep(2); acted.append('wake')
    if locked:
        sh('shell', 'input', 'swipe', '540', '2100', '540', '400', '300'); time.sleep(2); acted.append('unlock')
    if 'NotificationShade' in w:
        sh('shell', 'input', 'keyevent', 'KEYCODE_BACK'); time.sleep(1); acted.append('shade')
    return ', '.join(acted)

MAX = int(sys.argv[1]) if len(sys.argv) > 1 else 6
summary = []
for i in range(1, MAX + 1):
    a = ensure_awake()
    xml = dump()
    # ждём остановки колеса и наличия экрана Лукошка
    for _ in range(14):
        if 'left-hand' not in xml and 'ЛУКОШКО' in xml.upper():
            break
        time.sleep(3); xml = dump()
    ns = nodes(xml)

    bal = [n for n in ns if n['text'].isdigit() and n['y2'] - n['y1'] > 10 and n['y1'] < 400]
    bal = bal[0]['text'] if bal else '?'

    btns = [n for n in ns if n['text'].startswith('ПОЙМАТЬ') and n['y2'] - n['y1'] > 60]
    if not btns:
        print(f'[{i}] нет кнопки ПОЙМАТЬ (баланс={bal}) {("<" + a + ">") if a else ""} — стоп')
        break
    b = max(btns, key=lambda n: n['y2'] - n['y1'])
    cx, cy = (b['x1'] + b['x2']) // 2, (b['y1'] + b['y2']) // 2
    digit = re.findall(r'\d+', b['text'])
    cost = int(digit[-1]) if digit else 0
    print(f"[{i}] «{b['text']}» cost={cost} баланс={bal} тап=({cx},{cy}) {a}")
    if bal.isdigit() and cost > int(bal):
        print('    морковок не хватает — стоп'); break

    sh('shell', 'input', 'tap', str(cx), str(cy))
    time.sleep(5)
    for _ in range(14):
        xml = dump()
        if 'left-hand' not in xml:
            break
        time.sleep(3)
    time.sleep(2)
    open(f'/tmp/sp{i}.png', 'wb').write(sh('exec-out', 'screencap', '-p', binary=True))

    ns = nodes(xml)
    title = [n['text'] for n in ns if len(n['text']) > 6 and n['y2'] - n['y1'] > 10
             and n['text'] not in ('Морковск', 'ЛУКОШКО С ПРИЗАМИ', 'ПОДРОБНЕЕ О ПРИЗЕ',
                                   'Бесплатный приз можно поймать через')]
    t = ' | '.join(title[:3])
    summary.append(f'{i}: {t}')
    print('    -> ' + t)
print('=== ИТОГ ===')
for s in summary: print(' ', s)
