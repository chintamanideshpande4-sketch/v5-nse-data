"""V5 data top-up: append NSE official daily files (newer than the eod2_data clone) to the clone.

Usage: python3 -I v5_augment.py <eod2_data dir> <dir with sec_bhavdata_full_DDMMYYYY.csv / ind_close_all_DDMMYYYY.csv>
Only dates AFTER each file's last date are appended, so it is safe to run on a fresh clone every time.
Prints a JSON summary. Never deletes or edits existing rows.
"""
import sys, os, glob, csv, json, datetime as dt

EQ_SERIES = {'EQ', 'BE', 'BZ'}
SME_SERIES = {'SM', 'ST'}


def last_date(path):
    with open(path, 'rb') as f:
        f.seek(0, 2); n = f.tell(); f.seek(max(0, n - 400))
        tail = f.read().decode('utf-8', 'ignore').strip().splitlines()
    return tail[-1].split(',')[0] if tail else ''


def num(x):
    x = (x or '').strip()
    return '' if x in ('', '-') else x


def fdate(name):
    d = name.rsplit('_', 1)[1][:8]
    return dt.date(int(d[4:]), int(d[2:4]), int(d[:2]))


def main(data, src):
    daily = os.path.join(data, 'daily')
    files = {f[:-4]: os.path.join(daily, f) for f in os.listdir(daily) if f.endswith('.csv')}
    last = {}
    def ld(k):
        if k not in last: last[k] = last_date(files[k])
        return last[k]
    out = {'stock_days': {}, 'index_days': {}, 'rows_added': 0, 'skipped_new_symbols': 0}
    for p in sorted(glob.glob(os.path.join(src, 'sec_bhavdata_full_*.csv')), key=lambda p: fdate(os.path.basename(p))):
        d = fdate(os.path.basename(p)).isoformat(); n = 0
        with open(p, newline='') as fh:
            rd = csv.reader(fh); hdr = [h.strip() for h in next(rd)]; ix = {h: i for i, h in enumerate(hdr)}
            for r in rd:
                if len(r) < len(hdr) - 1: continue
                r = [c.strip() for c in r]; ser = r[ix['SERIES']]; sym = r[ix['SYMBOL']].lower()
                key = sym if ser in EQ_SERIES else (sym + '_sme' if ser in SME_SERIES else None)
                if key is None: continue
                if key not in files: out['skipped_new_symbols'] += 1; continue
                if ld(key) >= d: continue
                trades = num(r[ix['NO_OF_TRADES']]); vol = num(r[ix['TTL_TRD_QNTY']])
                qpt = f"{float(vol) / float(trades):.2f}" if trades and vol and float(trades) > 0 else ''
                row = [d, num(r[ix['OPEN_PRICE']]), num(r[ix['HIGH_PRICE']]), num(r[ix['LOW_PRICE']]), num(r[ix['CLOSE_PRICE']]),
                       vol, ser, trades, qpt, num(r[ix['DELIV_QTY']]) or (vol if ser in ('BE', 'BZ') else '')]   # trade-for-trade: all delivery (as eod2)
                with open(files[key], 'a') as w: w.write(','.join(row) + '\n')
                last[key] = d; n += 1
        out['stock_days'][d] = n; out['rows_added'] += n
    for p in sorted(glob.glob(os.path.join(src, 'ind_close_all_*.csv')), key=lambda p: fdate(os.path.basename(p))):
        d = fdate(os.path.basename(p)).isoformat(); n = 0
        with open(p, newline='') as fh:
            rd = csv.reader(fh); hdr = [h.strip() for h in next(rd)]; ix = {h: i for i, h in enumerate(hdr)}
            for r in rd:
                if len(r) < 6: continue
                key = r[ix['Index Name']].strip().lower()
                if key not in files or ld(key) >= d: continue
                row = [d, num(r[ix['Open Index Value']]), num(r[ix['High Index Value']]), num(r[ix['Low Index Value']]),
                       num(r[ix['Closing Index Value']]), num(r[ix['Volume']]), num(r[ix['P/E']]), '', '', '', '']
                with open(files[key], 'a') as w: w.write(','.join(row) + '\n')
                last[key] = d; n += 1
        out['index_days'][d] = n
    print(json.dumps(out))
    if out['rows_added'] and not any(v for v in out['index_days'].values()):
        sys.exit(3)   # stock rows added but no index rows: inconsistent top-up


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])
