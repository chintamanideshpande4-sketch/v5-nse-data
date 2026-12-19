"""Build the nightly data backup used by the SWITCH agent when the eod2_data repo is unavailable.

Run by .github/workflows/backup.yml. Steps: clone eod2_data, add NSE's official daily files from nse/
with v5_augment.py, check the result, then write out/eod2_backup.tar.xz (top folder: eod2_data/) and
out/eod2_backup.json {sha256, built_utc, data_last_date, files}. If any check fails it exits 1 and
publishes nothing, so the last good backup stays in place.
"""
import datetime as dt, hashlib, json, os, shutil, subprocess, sys, tarfile

EOD2 = 'https://github.com/BennyThadikaran/eod2_data'
AUG_SHA = 'c92debd9f852c1a41da7579c2d26f1ac3c7a36014233afe4f033f76c4a59f9ed'
WORK, OUT = 'work', 'out'


def fail(msg):
    print('BACKUP NOT BUILT:', msg); sys.exit(1)


def main():
    if hashlib.sha256(open('v5_augment.py', 'rb').read()).hexdigest() != AUG_SHA:
        fail('v5_augment.py hash mismatch')
    shutil.rmtree(WORK, ignore_errors=True); shutil.rmtree(OUT, ignore_errors=True)
    os.makedirs(WORK); os.makedirs(OUT)
    data = os.path.join(WORK, 'eod2_data')
    for k in range(3):
        if subprocess.run(['git', 'clone', '-q', '--depth', '1', EOD2, data]).returncode == 0: break
        shutil.rmtree(data, ignore_errors=True)
    else:
        fail('eod2_data could not be cloned')
    shutil.rmtree(os.path.join(data, '.git'), ignore_errors=True)
    r = subprocess.run([sys.executable, '-I', 'v5_augment.py', data, 'nse'], capture_output=True, text=True)
    if r.returncode != 0: fail(f'v5_augment exit {r.returncode}: {r.stderr[-300:]}')
    daily = os.path.join(data, 'daily')
    files = len([f for f in os.listdir(daily) if f.endswith('.csv')])
    rows = [l.split(',')[0] for l in open(os.path.join(daily, 'nifty 500.csv')).read().splitlines()[1:] if l[:2] == '20']
    last = rows[-1]
    d = [dt.date.fromisoformat(x) for x in rows[-60:]]
    gap = max((b - a).days for a, b in zip(d, d[1:]))
    age = (dt.date.today() - dt.date.fromisoformat(last)).days
    if files < 2000: fail(f'only {files} files')
    if gap > 5: fail(f'gap of {gap} days in the last 60 index rows')
    if age > 10: fail(f'data ends {last}, {age} days ago')
    tp = os.path.join(OUT, 'eod2_backup.tar.xz')
    with tarfile.open(tp, 'w:xz') as t: t.add(data, arcname='eod2_data')
    sha = hashlib.sha256(open(tp, 'rb').read()).hexdigest()
    man = dict(sha256=sha, built_utc=dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%d %H:%M'), data_last_date=last, files=files)
    json.dump(man, open(os.path.join(OUT, 'eod2_backup.json'), 'w'))
    print('BACKUP BUILT', json.dumps(man), f'{os.path.getsize(tp) / 1e6:.1f} MB')


if __name__ == '__main__':
    main()
