"""ORBIT: full-day price snapshot at about 3 pm, every market day.

Usage: python orbit_fetch.py            (one snapshot -> live/orbit.json)
       python orbit_fetch.py loop       (waits for 14:50 / 15:00 / 15:08 IST, takes a snapshot each time and pushes it)
live/orbit.json: {fetched_ist, sources, index:{last,open,high,low,prev_close,time}, vix:{last,prev_close,time},
                  stocks:{SYMBOL:{last,open,high,low,volume,prev_close,time}}, n_full}
Open/high/low/volume: Yahoo Finance day chart for the ~650 most-traded stocks; the other liquid stocks: last price only.
Standard library only. Uses the helper functions of live_fetch.py. Public prices only, no login, no keys.
"""
import csv, datetime as dt, glob, json, os, subprocess, sys, time, urllib.parse
from concurrent.futures import ThreadPoolExecutor
import live_fetch as LF

HERE = os.path.dirname(os.path.abspath(__file__)); OUT = os.path.join(HERE, 'live', 'orbit.json')
SLOTS = ((14, 50), (15, 0), (15, 8)); LAST_START = (15, 18)
now = lambda: dt.datetime.now(LF.IST)


def ranked():
    """symbols by median traded value over the last 20 official daily files (most traded first)"""
    fs = sorted(glob.glob(os.path.join(HERE, 'nse', 'sec_bhavdata_full_*.csv')), key=lambda p: os.path.basename(p)[-8:-4] + os.path.basename(p)[-10:-8] + os.path.basename(p)[-12:-10])[-20:]; v = {}
    for p in fs:
        with open(p, newline='') as fh:
            rd = csv.reader(fh); hdr = [h.strip() for h in next(rd)]; ix = {h: i for i, h in enumerate(hdr)}
            for r in rd:
                r = [c.strip() for c in r]
                if len(r) < len(hdr) - 1 or r[ix['SERIES']] not in ('EQ', 'BE', 'BZ'): continue
                try: v.setdefault(r[ix['SYMBOL']], []).append(float(r[ix['TURNOVER_LACS']]))
                except ValueError: pass
    med = {s: sorted(a)[len(a) // 2] for s, a in v.items() if len(a) >= min(5, len(fs))}
    return sorted(med, key=lambda s: -med[s])


def day(sym):
    """open, high, low, last, volume of today's session from the 5-minute day chart"""
    for k in range(3):
        try:
            _, body = LF.yget('/v8/finance/chart/' + urllib.parse.quote(sym) + '?interval=5m&range=1d'); d = json.loads(body)['chart']['result'][0]; m = d['meta']; q = d['indicators']['quote'][0]; g = lambda k_: [x for x in (q.get(k_) or []) if x is not None]
            o, h, l, v = g('open'), g('high'), g('low'), g('volume'); last = m.get('regularMarketPrice')
            if not o or not last: return None
            return dict(last=last, open=o[0], high=max(h + [last]), low=min(l + [last]), volume=max(sum(v), m.get('regularMarketVolume') or 0), prev_close=m.get('chartPreviousClose'), time=LF.ist(m.get('regularMarketTime')))
        except Exception: time.sleep(1.5 * (k + 1))
    return None


def snapshot():
    os.makedirs(os.path.dirname(OUT), exist_ok=True); snap = dict(fetched_ist=now().strftime('%Y-%m-%d %H:%M:%S'), sources={}, index=day('^CRSLDX'), vix=day('^INDIAVIX'), stocks={})
    if not snap['index']:
        try: last, prev, t = LF.moneycontrol_index(); snap['index'] = dict(last=last, prev_close=prev, time=t)
        except Exception as e: snap['sources']['index'] = f'ERR {str(e)[:100]}'
    rk = ranked(); top = rk[:650]
    with ThreadPoolExecutor(8) as ex:
        for s, x in zip(top, ex.map(lambda s: day(s + '.NS'), top)):
            if x: snap['stocks'][s] = x
    snap['n_full'] = len(snap['stocks']); rest = [s for s in rk[:1700] if s not in snap['stocks']]
    for i in range(0, len(rest), 20):
        part = rest[i:i + 20]
        try:
            _, body = LF.yget('/v8/finance/spark?interval=5m&range=1d&symbols=' + urllib.parse.quote(','.join(s + '.NS' for s in part))); d = json.loads(body)
            for s in part:
                v = d.get(s + '.NS') or {}; c = [x for x in (v.get('close') or []) if x is not None]; ts = v.get('timestamp') or []
                if c: snap['stocks'][s] = dict(last=c[-1], prev_close=v.get('chartPreviousClose'), time=LF.ist(ts[-1] if ts else None))
        except Exception: snap['sources']['spark_errors'] = snap['sources'].get('spark_errors', 0) + 1
        time.sleep(.2)
    snap['n_stocks'] = len(snap['stocks']); snap['finished_ist'] = now().strftime('%H:%M:%S'); json.dump(snap, open(OUT, 'w'), separators=(',', ':'))
    print({k: v for k, v in snap.items() if k != 'stocks'}, flush=True); return snap


def push():
    run = lambda *a: subprocess.run(a, cwd=HERE, capture_output=True, text=True)
    run('git', 'add', 'live/orbit.json')
    if run('git', 'diff', '--staged', '--quiet').returncode == 0: return print('nothing new')
    run('git', 'commit', '-m', 'ORBIT snapshot ' + now().strftime('%F %H:%M'))
    for _ in range(4):
        run('git', 'pull', '--rebase', '-q')
        if run('git', 'push').returncode == 0: return print('pushed', now().strftime('%H:%M:%S'), flush=True)
        time.sleep(4)
    print('PUSH FAILED', flush=True); sys.exit(1)


def loop():
    if now().weekday() > 4: return print('weekend')
    for n, (h, m) in enumerate(SLOTS):
        t = now().replace(hour=h, minute=m, second=0, microsecond=0); nx = now().replace(hour=SLOTS[n + 1][0], minute=SLOTS[n + 1][1], second=0) if n + 1 < len(SLOTS) else now().replace(hour=LAST_START[0], minute=LAST_START[1], second=0)
        if now() >= nx: continue                                      # started late: go straight to the current slot
        while now() < t: time.sleep(min(20, max(1, (t - now()).total_seconds())))
        s = snapshot(); ix = (s.get('index') or {}).get('time') or ''
        if ix[:10] != now().strftime('%Y-%m-%d') and n == 0: return print('no session today (holiday)')
        push()


if __name__ == '__main__': loop() if sys.argv[1:] == ['loop'] else snapshot()
