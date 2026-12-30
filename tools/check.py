"""Run every test, a few at a time, and print one line for each. Details of failures: only the last lines.

python3 tools/check.py          all tests
python3 tools/check.py quick    without the tests that render video"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os, re, shutil, subprocess, sys, time

HOME = Path(__file__).resolve().parent.parent
QUICK = ['test_pipeline', 'test_highlights', 'test_recovery', 'test_youtube', 'test_trends', 'test_writer', 'test_mind', 'test_poster', 'test_orders', 'test_render', 'test_journal', 'test_growth', 'test_asr', 'test_desktop',
         'test_desk.DeskTests', 'test_style.Captions', 'test_style.Texts', 'test_style.Timing']


def run(job):
    name, command, folder = job
    began = time.time()
    done = subprocess.run(command, cwd=folder, capture_output=True, text=True, env={**os.environ, 'ZYABICK_TEST_FIXTURE': str(HOME / 'demo')})
    text = '' if done.returncode == 0 else '\n' + '\n'.join((done.stdout + done.stderr).strip().splitlines()[-15:])
    print(f"{'ok  ' if done.returncode == 0 else 'FAIL'} {name} {time.time() - began:.0f} s{text}", flush=True)
    return done.returncode == 0


def main():
    test = lambda name, folder=HOME: (name, [sys.executable, '-m', 'unittest', name], folder)
    jobs = [test(x) for x in QUICK] + [test('test_android_host', HOME / 'android')]
    if sys.argv[1:] != ['quick']:
        body = (HOME / 'test_desk.py').read_text(encoding='utf-8').split('class MediaEndToEnd')[1]
        # The long ones first, so that nothing long is left for the end.
        jobs = [test('test_desk.MediaEndToEnd.' + x) for x in re.findall(r'def (test_\w+)', body)] + [test('test_style.Export')] + jobs
        chrome = os.environ.get('CHROMIUM') or next((x for x in ('/opt/pw-browsers/chromium', '/usr/bin/chromium') if Path(x).exists()), '')
        if chrome and shutil.which('node'):
            jobs.append(('test_browser.cjs', ['env', 'CHROMIUM=' + chrome, 'node', 'test_browser.cjs'], HOME))
    with ThreadPoolExecutor(3) as pool:
        good = list(pool.map(run, jobs))
    print(f'{sum(good)} of {len(good)} passed')
    return not all(good)


if __name__ == '__main__':
    sys.exit(main())
