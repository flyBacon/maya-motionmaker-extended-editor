"""Run each Maya regression in an isolated mayapy process; logs stay local."""
import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import shutil
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mayapy', default=os.environ.get('MAYAPY') or shutil.which('mayapy'))
    parser.add_argument('--jobs', type=int, default=2)
    parser.add_argument('--match', default='*test.py')
    parser.add_argument('--timeout', type=int, default=400)
    args = parser.parse_args()
    if not args.mayapy:
        parser.error('Set MAYAPY or supply --mayapy pointing to the installed Maya Python executable.')
    out = ROOT / 'artifacts' / 'verification'
    out.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, QT_QPA_PLATFORM='offscreen', PYTHONDONTWRITEBYTECODE='1')
    env['MAYA_MODULE_PATH'] = str(ROOT) + os.pathsep + env.get('MAYA_MODULE_PATH', '')
    def run(path):
        start = time.monotonic()
        try:
            result = subprocess.run([args.mayapy, str(path)], cwd=out, env=env,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=args.timeout)
            log = result.stdout.decode(errors='replace'); code = result.returncode
        except subprocess.TimeoutExpired as exc:
            log = (exc.stdout or b'').decode(errors='replace'); code = -1
        passed = code == 0 and not any(x in log for x in ('Traceback (most recent call last)', 'AssertionError', 'FAILED ('))
        executable = Path(shutil.which(args.mayapy) or args.mayapy).resolve()
        log = log.replace(str(ROOT), '<CHECKOUT>').replace(str(Path.home()), '<USER_HOME>')
        log = log.replace(str(executable.parent.parent), '<MAYA_LOCATION>')
        (out / (path.stem + '.log')).write_text(log)
        row = dict(test=path.name, passed=passed, exit_code=code, seconds=round(time.monotonic()-start, 1))
        print(json.dumps(row), flush=True)
        return row
    tests = sorted((ROOT / 'motionmaker_extended' / 'tests').glob(args.match))
    if not tests: parser.error('No matching tests')
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        rows = list(pool.map(run, tests))
    (out/'results.json').write_text(json.dumps(rows, indent=2)+'\n')
    print(f"TOTAL {len(rows)} PASS {sum(r['passed'] for r in rows)}", flush=True)
    return 0 if all(r['passed'] for r in rows) else 1


if __name__ == '__main__':
    raise SystemExit(main())
