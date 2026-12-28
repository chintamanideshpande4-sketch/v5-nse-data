"""ORBIT: full-day price snapshot at about 3 pm, every market day.

Usage: python orbit_fetch.py            (one snapshot -> live/orbit.json)
       python orbit_fetch.py loop       (waits for 14:50 / 15:00 / 15:08 IST, takes a snapshot each time and pushes it)
live/orbit.json: {fetched_ist, sources, index:{last,open,high,low,prev_close,time}, vix:{last,prev_close,time},
                  stocks:{SYMBOL:{last,open,high,low,volume,prev_close,time}}, n_full}
Version 2 (28-Dec-2026), four sources. The ~650 most-traded stocks are read from BOTH Yahoo and Groww (Groww's open, high, low and volume equal NSE's
official figures). Where the two differ by more than 1 %, Upstox decides; a price nobody confirms is left out. Missing stocks: Upstox, then Moneycontrol.
Nifty 500 and India VIX: Yahoo, Upstox, Moneycontrol. The other liquid stocks: last price only (Yahoo, then Groww, then Moneycontrol).
Standard library only. Uses the helper functions of live_fetch.py. Public prices only, no login, no keys.
"""
import csv, datetime as dt, glob, gzip, json, os, subprocess, sys, threading, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
import live_fetch as LF

HERE = os.path.dirname(os.path.abspath(__file__)); OUT = os.path.join(HERE, 'live', 'orbit.json')
SLOTS = ((14, 50), (15, 0), (15, 8)); LAST_START = (15, 18)
now = lambda: dt.datetime.now(LF.IST)
OFF = set(filter(None, os.environ.get('ORBIT_TEST_OFF', '').split(',')))      # testing only: sources to treat as down
today = lambda: os.environ.get('ORBIT_TEST_DAY') or now().strftime('%Y-%m-%d')
MAXGAP = .01; q_ = lambda s: urllib.parse.quote(s, safe='')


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


def yahoo(sym):
    """open, high, low, last, volume of today's session from Yahoo's 5-minute day chart"""
    if 'yahoo' in OFF: return None
    for k in range(3):
        try:
            _, body = LF.yget('/v8/finance/chart/' + urllib.parse.quote(sym) + '?interval=5m&range=1d'); d = json.loads(body)['chart']['result'][0]; m = d['meta']; q = d['indicators']['quote'][0]; g = lambda k_: [x for x in (q.get(k_) or []) if x is not None]
            o, h, l, v = g('open'), g('high'), g('low'), g('volume'); last = m.get('regularMarketPrice'); t = LF.ist(m.get('regularMarketTime')) or ''
            if not o or not last or t[:10] != today(): return None
            return dict(last=last, open=o[0], high=max(h + [last]), low=min(l + [last]), volume=max(sum(v), m.get('regularMarketVolume') or 0), prev_close=m.get('chartPreviousClose'), time=t)
        except Exception: time.sleep(1.5 * (k + 1))
    return None


def groww(sym):
    if 'groww' in OFF: return None
    for k in range(2):
        try:
            d = json.loads(LF.get('https://groww.in/v1/api/stocks_data/v1/accord_points/exchange/NSE/segment/CASH/latest_prices_ohlc/' + q_(sym), 15)[1]); t = LF.ist(d.get('lastTradeTime')) or ''
            if t[:10] != today() or not all(d.get(z) for z in ('ltp', 'open', 'high', 'low')): return None
            return dict(last=d['ltp'], open=d['open'], high=max(d['high'], d['ltp']), low=min(d['low'], d['ltp']), volume=d.get('volume') or 0, prev_close=d.get('close'), time=t)
        except Exception: time.sleep(1 + k)
    return None


KEYS = {}; LOCK = threading.Lock(); NEXT = [0.]


def upstox(sym, key=None):
    """public intraday candles; at most ~7 requests a second (the limit is 500 a minute)"""
    if 'upstox' in OFF: return None
    try:
        with LOCK:
            if not key and not KEYS:
                with urllib.request.urlopen(urllib.request.Request('https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz', headers={'User-Agent': LF.UA}), timeout=60) as r: KEYS.update({x['trading_symbol']: x['instrument_key'] for x in json.loads(gzip.decompress(r.read())) if x.get('segment') == 'NSE_EQ' and x.get('instrument_type') in ('EQ', 'BE', 'BZ')})
            w = max(NEXT[0], time.time()); NEXT[0] = w + .14
        key = key or KEYS.get(sym)
        if not key: return None
        time.sleep(max(0, w - time.time())); c = json.loads(LF.get('https://api.upstox.com/v3/historical-candle/intraday/' + q_(key) + '/minutes/1', 20)[1])['data']['candles']
        c = [x for x in c if x[0][:10] == today()]
        if not c: return None
        return dict(last=c[0][4], open=c[-1][1], high=max(x[2] for x in c), low=min(x[3] for x in c), volume=sum(x[5] for x in c), prev_close=None, time=c[0][0][:19].replace('T', ' '))
    except Exception: return None


def moneycontrol(sym):
    if 'moneycontrol' in OFF: return None
    try:
        n = int(time.time()); d = json.loads(LF.get(f'https://priceapi.moneycontrol.com/techCharts/indianMarket/stock/history?symbol={q_(sym)}&resolution=5&from={n - 86400}&to={n}&countback=80&currencyCode=INR', 20)[1]); ix = [i for i, t in enumerate(d.get('t') or []) if LF.ist(t)[:10] == today()]
        if not ix: return None
        return dict(last=d['c'][ix[-1]], open=d['o'][ix[0]], high=max(d['h'][i] for i in ix), low=min(d['l'][i] for i in ix), volume=max(0, sum(max(0, d['v'][i] or 0) for i in ix)), prev_close=None, time=LF.ist(d['t'][ix[-1]]))
    except Exception: return None


def mc_index(code, name):
    if 'moneycontrol' in OFF: return None
    try:
        d = json.loads(LF.get('https://priceapi.moneycontrol.com/pricefeed/notapplicable/inidicesindia/' + q_(code))[1])['data']; f = lambda k: float(str(d[k]).replace(',', '')); t = LF.ist(int(d['lastupd_epoch']))
        return dict(last=f('pricecurrent'), prev_close=f('priceprevclose'), time=t) if name in str(d.get('company', '')).upper() and t[:10] == today() else None
    except Exception: return None


sec = lambda t: int(t[11:13]) * 3600 + int(t[14:16]) * 60 + int(t[17:19] or 0)
gap = lambda a, b: abs(a['last'] / b['last'] - 1)


def join(y, g):
    """Yahoo and Groww agree: Groww's official day figures, the newer last price"""
    n = y if sec(y['time']) > sec(g['time']) + 90 else g
    return dict(last=n['last'], open=g['open'], high=max(g['high'], n['last']), low=min(g['low'], n['last']), volume=g['volume'] if n is g else max(g['volume'], y['volume']), prev_close=g['prev_close'] or y['prev_close'], time=n['time'])


def referee(y, g, u):
    """they differ: keep the one that Upstox confirms, else nothing"""
    if not u: return None
    a, x = min(((gap(z, u), z) for z in (g, y)), key=lambda r: r[0]); return x if a <= MAXGAP else None


def index_of(ysym, ukey, mcode, name):
    """first of Yahoo / Upstox / Moneycontrol; if Yahoo is alone against two others that agree, Upstox"""
    y, u, m = yahoo(ysym), upstox(None, ukey), mc_index(mcode, name); lim = .003 if name == 'NIFTY 500' else .03
    if y and u and m and gap(y, u) > lim and gap(y, m) > lim and gap(u, m) <= lim: y = None
    x = y or u or m; return x, dict(yahoo=y and y['last'], upstox=u and u['last'], moneycontrol=m and m['last'], used='yahoo' if y else 'upstox' if u else 'moneycontrol' if m else None)


def snapshot():
    os.makedirs(os.path.dirname(OUT), exist_ok=True); snap = dict(version=2, fetched_ist=now().strftime('%Y-%m-%d %H:%M:%S'), sources={}, stocks={}); S = snap['sources']; st = snap['stocks']
    snap['index'], S['index'] = index_of('^CRSLDX', 'NSE_INDEX|Nifty 500', 'in;ncx', 'NIFTY 500'); snap['vix'], S['vix'] = index_of('^INDIAVIX', 'NSE_INDEX|India VIX', 'in;IDXN', 'INDIA VIX')
    rk = ranked(); top = rk[:650]
    with ThreadPoolExecutor(8) as e1, ThreadPoolExecutor(8) as e2: a = e1.map(lambda s: yahoo(s + '.NS'), top); b = e2.map(groww, top); Y, G = dict(zip(top, a)), dict(zip(top, b))
    ask = []; miss = []
    for s in top:
        y, g = Y[s], G[s]
        if y and g:
            if gap(y, g) <= MAXGAP: st[s] = join(y, g)
            else: ask.append(s)
        elif y or g: st[s] = y or g
        else: miss.append(s)
    S.update(yahoo=sum(1 for x in Y.values() if x), groww=sum(1 for x in G.values() if x), agree=sum(1 for s in top if Y[s] and G[s]) - len(ask), differ=len(ask), left_out=[])
    with ThreadPoolExecutor(8) as ex: U = dict(zip(ask + miss, ex.map(upstox, ask + miss)))
    for s in ask:
        x = referee(Y[s], G[s], U[s])
        if x: st[s] = x
        else: S['left_out'].append(s)
    rem = [s for s in miss if not U[s]]
    with ThreadPoolExecutor(8) as ex: M = dict(zip(rem, ex.map(moneycontrol, rem)))
    for s in miss:
        x = U[s] or M.get(s)
        if x: st[s] = x
    S.update(upstox=sum(1 for x in U.values() if x), moneycontrol=sum(1 for x in M.values() if x)); snap['n_full'] = len(st); rest = [s for s in rk[:1700] if s not in st and s not in S['left_out']]
    for i in range(0, len(rest) if 'yahoo' not in OFF else 0, 20):
        part = rest[i:i + 20]
        try:
            _, body = LF.yget('/v8/finance/spark?interval=5m&range=1d&symbols=' + urllib.parse.quote(','.join(s + '.NS' for s in part))); d = json.loads(body)
            for s in part:
                v = d.get(s + '.NS') or {}; c = [x for x in (v.get('close') or []) if x is not None]; ts = v.get('timestamp') or []
                if c: st[s] = dict(last=c[-1], prev_close=v.get('chartPreviousClose'), time=LF.ist(ts[-1] if ts else None))
        except Exception: S['spark_errors'] = S.get('spark_errors', 0) + 1
        time.sleep(.2)
    rest = [s for s in rest if (st.get(s, {}).get('time') or '')[:10] != today()]
    with ThreadPoolExecutor(8) as ex:
        for s, x in zip(rest, ex.map(lambda s: groww(s) or moneycontrol(s), rest)):
            if x: st[s] = {k: x[k] for k in ('last', 'prev_close', 'time')}; S['rest_backup'] = S.get('rest_backup', 0) + 1
    snap['n_stocks'] = len(st); snap['finished_ist'] = now().strftime('%H:%M:%S'); json.dump(snap, open(OUT, 'w'), separators=(',', ':'))
    print(json.dumps({k: v for k, v in snap.items() if k != 'stocks'}), flush=True); return snap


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
