import re, subprocess, time, sys

def sh(*a):
    return subprocess.run(['adb', *a], capture_output=True, text=True).stdout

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
                            clickable=g('clickable'), x1=int(b[0]), y1=int(b[1]),
                            x2=int(b[2]), y2=int(b[3])))
    return out

def wake_if_locked():
    acted = []
    w = sh('shell', 'dumpsys', 'window')
    if 'mDreamingLockscreen=true' in w or 'isKeyguardShowing=true' in w:
        sh('shell', 'input', 'keyevent', 'KEYCODE_WAKEUP'); time.sleep(1)
        sh('shell', 'input', 'swipe', '540', '2100', '540', '400', '300'); time.sleep(2)
        acted.append('wake+unlock')
    if 'NotificationShade' in w:
        sh('shell', 'input', 'keyevent', 'KEYCODE_BACK'); time.sleep(1)
        acted.append('close-shade')
    if acted:
        return ' + '.join(acted)
    return False

MAX = int(sys.argv[1]) if len(sys.argv) > 1 else 8
for i in range(1, MAX + 1):
    w = wake_if_locked()
    if w:
        print(f'[{i}] ' + w)
    xml = dump()
    for _ in range(12):
        if 'left-hand' not in xml:
            break
        time.sleep(3); xml = dump()

    ns = nodes(xml)
    bal = [n for n in ns if n['text'].isdigit() and n['y2'] - n['y1'] > 10]
    bal = bal[0]['text'] if bal else '?'

    btns = [n for n in ns if n['text'].startswith('ПОЙМАТЬ') and n['y2'] - n['y1'] > 60]
    if not btns:
        print(f'[{i}] кнопки ПОЙМАТЬ нет — стоп (баланс {bal})')
        break
    b = max(btns, key=lambda n: n['y2'] - n['y1'])
    cx, cy = (b['x1'] + b['x2']) // 2, (b['y1'] + b['y2']) // 2
    cost = re.findall(r'\d+', b['text'])
    cost = int(cost[-1]) if cost else 0
    print(f"[{i}] «{b['text']}» cost={cost} баланс={bal} тап=({cx},{cy})")
    if bal.isdigit() and cost > int(bal):
        print('    не хватает морковок — стоп'); break

    sh('shell', 'input', 'tap', str(cx), str(cy))
    time.sleep(6)
    for _ in range(12):
        xml = dump()
        if 'left-hand' not in xml:
            break
        time.sleep(3)
    time.sleep(2)
    png = subprocess.run(['adb', 'exec-out', 'screencap', '-p'], capture_output=True).stdout
    open(f'/tmp/sp{i}.png', 'wb').write(png)
    titles = [n['text'] for n in nodes(xml)
              if len(n['text']) > 5 and n['y2'] - n['y1'] > 10
              and n['text'] not in ('Морковск', 'ЛУКОШКО С ПРИЗАМИ', 'ПОДРОБНЕЕ О ПРИЗЕ')]
    print('    -> ' + ' | '.join(titles[:3]))
print('готово')
