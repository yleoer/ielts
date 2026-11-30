"""Smoke flows for the Android app on an emulator (Linux with KVM).

    python3 desktop/e2e/android.py [--no-build] [--attach]

Builds a debug x86_64 APK, boots the emulator headless from a wiped disk, installs the APK and
drives the real WebView over CDP (scripts/cdp.mjs, through `adb forward`). The mock sync server
from run.py listens on the host and is reached from the emulator at 10.0.2.2. Needs the Android
SDK (adb, emulator) with the AVD named by CIJIAN_AVD (default `cijian-test`), JAVA_HOME, NDK_HOME
and the rustup Android targets; see docs/desktop/ANDROID.md. Screenshots go to desktop/target/e2e-android/.

Checks what only the device shows: /api over IPC (request bodies), the spelling keyboard with real
touches, the back gesture, answers uploaded from the phone, the owner's FSRS parameters adopted on
sync, statistics, and the reminder scheduled when the app goes to the background.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
import urllib.request
from pathlib import Path

DESKTOP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import run  # noqa: E402

PACKAGE = 'com.yleoer.cijian'
APK = DESKTOP / 'app/gen/android/app/build/outputs/apk/universal/debug/app-universal-debug.apk'
VUE = "document.querySelector('#app')._vnode.component.proxy"
PRACTICE = f"""(() => {{ const a = {VUE};
  return {{ platform: document.documentElement.dataset.platform, page: location.pathname, word: a.currentWord && a.currentWord.word,
    input: a.userInput, showAnswer: a.showAnswer, finished: a.isFinished, idle: a.isIdle, keyboard: !!document.querySelector('.soft-keyboard'),
    sync: a.syncModal.visible, required: a.serverSettings.required, sidebar: !!document.querySelector('.sidebar'),
    heading: document.querySelector('main h2')?.textContent.trim() }}; }})()"""


def adb(*args, check=True, capture=True) -> str:
    result = subprocess.run(['adb', *args], check=check, capture_output=capture, text=True)
    return result.stdout if capture else ''


def key(name: str) -> None:
    """A system key (BACK, HOME). Key events go to the focused window, and the software-rendered
    emulator sometimes shows a "System UI isn't responding" dialog that would take them: wait it out."""
    for _ in range(3):
        if 'Not Responding' not in adb('shell', 'dumpsys', 'window', 'windows', check=False).split('mCurrentFocus', 1)[-1][:200]:
            break
        adb('shell', 'uiautomator', 'dump', '/sdcard/ui.xml', check=False)
        bounds = re.search(r'resource-id="android:id/aerr_wait"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"',
                           adb('shell', 'cat', '/sdcard/ui.xml', check=False))
        if bounds:
            x1, y1, x2, y2 = map(int, bounds.groups())
            adb('shell', 'input', 'tap', str((x1 + x2) // 2), str((y1 + y2) // 2))
        time.sleep(1)
    adb('shell', 'input', 'keyevent', f'KEYCODE_{name}')


class Device:
    def __init__(self, port: int, shots: Path):
        self.port = port
        self.shots = shots
        self.failures: list[str] = []

    def eval(self, expression: str):
        result = subprocess.run(['node', str(DESKTOP / 'scripts/cdp.mjs'), 'eval', expression], capture_output=True, text=True,
                                env={**os.environ, 'CDP_PORT': str(self.port)}, timeout=60)
        if result.returncode:
            raise RuntimeError(result.stderr.strip())
        return json.loads(result.stdout)

    def touch(self, selector: str) -> None:
        box = self.eval(f"(() => {{ const r = document.querySelector({json.dumps(selector)}).getBoundingClientRect();"
                        " return [r.left + r.width / 2, r.top + r.height / 2]; })()")
        subprocess.run(['node', str(DESKTOP / 'scripts/cdp.mjs'), 'touch', f'{box[0]},{box[1]}'], check=True, capture_output=True,
                       env={**os.environ, 'CDP_PORT': str(self.port)}, timeout=60)

    def type(self, text: str) -> None:
        for ch in text:
            self.touch(f'.soft-keyboard [data-key="{ch}"]')

    def wait(self, expression: str, predicate, seconds: float, what: str):
        deadline = time.monotonic() + seconds
        value = None
        while time.monotonic() < deadline:
            # The page may still be loading: script errors come back as exception details.
            with contextlib.suppress(RuntimeError, json.JSONDecodeError, subprocess.TimeoutExpired, KeyError, TypeError):
                value = self.eval(expression)
                if predicate(value):
                    return value
            time.sleep(0.5)
        raise AssertionError(f'timed out waiting for {what}: {value}')

    def check(self, name: str, ok: bool, detail=None) -> None:
        print(('ok   ' if ok else 'FAIL ') + name + ('' if ok else f'  {detail}'))
        if not ok:
            self.failures.append(name)

    def shot(self, name: str) -> None:
        with open(self.shots / f'{name}.png', 'wb') as out:
            subprocess.run(['adb', 'exec-out', 'screencap', '-p'], stdout=out, check=True)


def build() -> None:
    subprocess.run(['npx', 'tauri', 'android', 'build', '--debug', '--target', 'x86_64', '--apk'], cwd=DESKTOP, check=True)


@contextlib.contextmanager
def emulator():
    """Boots the AVD headless from a wiped disk; shuts it down afterwards."""
    avd = os.environ.get('CIJIAN_AVD', 'cijian-test')
    process = subprocess.Popen(['emulator', '-avd', avd, '-no-window', '-no-audio', '-no-boot-anim', '-no-snapshot', '-wipe-data',
                                '-gpu', 'swiftshader_indirect'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        # No `adb wait-for-device`: it never returns when the emulator fails to start (e.g. no KVM access).
        deadline = time.monotonic() + 300
        while adb('shell', 'getprop', 'sys.boot_completed', check=False).strip() != '1':
            if process.poll() is not None:
                raise RuntimeError(f'the emulator exited ({process.returncode}); run `emulator -avd {avd} -no-window` to see why')
            if time.monotonic() > deadline:
                raise RuntimeError('the emulator did not boot within 5 minutes')
            time.sleep(2)
        adb('shell', 'settings', 'put', 'global', 'hide_error_dialogs', '1')
        yield
    finally:
        adb('emu', 'kill', check=False)
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=30)
        if process.poll() is None:
            process.kill()


def devtools_port() -> int:
    """Forwards the app's WebView DevTools socket (debug builds enable WebView debugging).
    The socket is `webview_devtools_remote_<pid>`; Android hides other apps' sockets from
    `/proc/net/unix`, so the name comes from the process id."""
    port = run.free_port()
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        pid = adb('shell', 'pidof', PACKAGE, check=False).strip()
        if pid:
            adb('forward', f'tcp:{port}', f'localabstract:webview_devtools_remote_{pid}')
            with contextlib.suppress(OSError):
                with urllib.request.urlopen(f'http://127.0.0.1:{port}/json/list', timeout=2) as response:
                    if any(target['type'] == 'page' for target in json.load(response)):
                        return port
        time.sleep(1)
    raise RuntimeError('the app\'s WebView DevTools socket did not appear')


def flows(d: Device, mock: run.MockServer) -> None:
    s = d.wait(PRACTICE, lambda s: s['sync'], 60, 'the first-run sync panel')
    d.check('Android pages: top bar instead of the sidebar', s['platform'] == 'android' and not s['sidebar'], s)
    d.check('first run asks for the server', s['required'], s)
    d.shot('01-first-run')

    # Saving the server is a POST with a body: it only works over the `api` command.
    url = f'http://10.0.2.2:{mock.server.server_port}'
    d.eval(f"(async () => {{ const a = {VUE}; a.serverSettings.url = {json.dumps(url)}; a.serverSettings.token = 'e2e';"
           " await a.saveServerSettings(); return a.serverSettings.error; })()")
    s = d.wait(PRACTICE, lambda s: s['word'], 60, 'the first word after connecting')
    d.check('connecting syncs and loads practice', not s['required'] and s['word'] == run.SMOKE_WORDS[0]['word'], s)
    key('BACK')
    s = d.wait(PRACTICE, lambda s: not s['sync'], 10, 'the sync panel to close')
    d.check('back closes the sync panel and keeps the word', s['word'] == 'apple' and s['keyboard'], s)

    # Typing with touches on the spelling keyboard; the system keyboard never opens.
    d.type('aple')
    s = d.eval(PRACTICE)
    d.check('touches type on the spelling keyboard', s['input'] == 'aple', s)
    ime = adb('shell', 'dumpsys', 'input_method')
    d.check('the system keyboard stays closed', 'mInputShown=true' not in ime, [line for line in ime.splitlines() if 'mInputShown' in line])
    d.touch('.soft-keyboard [data-key="enter"]')
    s = d.wait(PRACTICE, lambda s: s['showAnswer'], 10, 'the correction')
    d.check('a wrong answer shows the correction', s['showAnswer'] and s['input'] == '', s)
    d.shot('02-correction')
    d.type('apple')
    d.touch('.soft-keyboard [data-key="enter"]')
    s = d.wait(PRACTICE, lambda s: s['word'] == 'bridge', 10, 'the next word')
    d.check('the correction continues to the next word', s['word'] == 'bridge', s)
    # A right answer schedules the word at least ten minutes ahead (the reminder below needs a future due time).
    d.type('bridge')
    d.touch('.soft-keyboard [data-key="enter"]')
    s = d.wait(PRACTICE, lambda s: s['word'] == 'garden', 10, 'the third word')
    d.check('a right answer moves on', s['word'] == 'garden', s)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and not any(row['word'] == 'apple' for row in mock.log):
        time.sleep(0.5)
    d.check('the answer is uploaded from the phone right away', any(row['word'] == 'apple' and row['user_input'] == 'aple' for row in mock.log),
            mock.log)
    d.touch('.soft-keyboard [data-key="skip"]')
    s = d.wait(PRACTICE, lambda s: s['showAnswer'], 10, 'the answer after 看答案')
    d.check('看答案 saves the word as forgotten and shows it', s['word'] == 'garden', s)

    # Back leaves the round (results), then the results (waiting page), then the app goes to the background.
    d.type('garden')
    d.touch('.soft-keyboard [data-key="enter"]')
    d.wait(PRACTICE, lambda s: s['word'] == 'river', 10, 'the fourth word')
    key('BACK')
    s = d.wait(PRACTICE, lambda s: s['finished'], 10, 'the results')
    d.check('back leaves the round for its results', s['finished'] and not s['keyboard'], s)
    d.shot('03-results')
    key('BACK')
    s = d.wait(PRACTICE, lambda s: not s['finished'], 10, 'the waiting page')
    d.check('back from the results opens the waiting page', not s['finished'] and not s['word'], s)

    # The owner desktop's parameters are adopted on the next full sync.
    mock.parameters = {'device_id': 'office', 'adopted_at': '2026-11-01T00:00:00.000000Z',
                       # core/src/fsrs.rs DEFAULT_PARAMETERS with another first weight.
                       'parameters': [0.3, 1.2931, 2.3065, 8.2956, 6.4133, 0.8334, 3.0194, 0.001, 1.8722, 0.1666, 0.796,
                                      1.4835, 0.0614, 0.2629, 1.6483, 0.6014, 1.8729, 0.5425, 0.0912, 0.0658, 0.1542]}
    d.touch('.mobile-tab[href="/stats.html"]')
    d.wait("location.pathname", lambda p: p == '/stats.html', 15, 'the statistics page')
    stats = f"""(() => {{ const a = {VUE}; return {{ loading: a.loading, error: a.loadError,
        cards: [...document.querySelectorAll('.metrics-strip dd')].map(d => d.textContent.trim()),
        optimization: document.querySelector('.optimization-content')?.textContent.replace(/\\s+/g, ' ').trim() }}; }})()"""
    s = d.wait(stats, lambda s: not s['loading'], 20, 'statistics')
    d.check('statistics load over IPC', not s['error'] and len(s['cards']) == 4, s)
    synced = d.eval(f"(async () => {{ const a = {VUE}; await a.syncNow(); await a.loadOptimization();"
                    " document.querySelector('.optimization-history').open = true; return [a.syncModal.error, a.syncModal.status?.message]; })()")
    s = d.wait(stats, lambda s: '参数由主设备优化' in (s['optimization'] or ''), 20, f'the shared parameters (sync: {synced})')
    d.check('the owner desktop’s parameters are adopted', '参数由主设备优化' in s['optimization'], [s, synced])
    d.shot('04-stats')
    key('BACK')
    d.wait("location.pathname", lambda p: p in ('/', '/index.html'), 15, 'practice after back')
    d.check('back from statistics returns to practice', True)

    # Leaving the app schedules the reminder at the next due time; coming back cancels it.
    # dumpsys also lists past alarms by tag, so only pending entries (`Alarm{... package}`) count.
    pending = lambda: re.search(r'Alarm\{[^}]*' + re.escape(PACKAGE) + r'\}', adb('shell', 'dumpsys', 'alarm')) is not None
    key('HOME')
    time.sleep(3)
    d.check('going to the background schedules the reminder', pending())
    adb('shell', 'monkey', '-p', PACKAGE, '1')
    time.sleep(4)
    d.check('coming back cancels it', not pending())
    ime = adb('shell', 'dumpsys', 'input_method')
    d.check('coming back does not open the system keyboard', 'mInputShown=true' not in ime,
            [line.strip() for line in ime.splitlines() if 'mInputShown' in line])
    d.shot('05-resumed')

def main() -> int:
    parser = argparse.ArgumentParser(description='Android smoke flows on an emulator')
    parser.add_argument('--no-build', action='store_true', help='reuse the last debug APK')
    parser.add_argument('--attach', action='store_true', help='use the running emulator instead of booting a wiped one')
    args = parser.parse_args()
    missing = [tool for tool in ('adb', 'emulator', 'node', 'npx') if not shutil.which(tool)]
    if missing:
        print('missing: ' + ', '.join(missing) + ' (see docs/desktop/ANDROID.md)')
        return 2
    if not args.no_build:
        build()
    shots = DESKTOP / 'target/e2e-android'
    shots.mkdir(parents=True, exist_ok=True)
    for old in shots.glob('*.png'):
        old.unlink()
    mock = run.MockServer(run.SMOKE_WORDS)
    device = None
    try:
        with (contextlib.nullcontext() if args.attach else emulator()):
            adb('install', '-r', str(APK))
            adb('shell', 'pm', 'clear', PACKAGE)
            adb('shell', 'pm', 'grant', PACKAGE, 'android.permission.POST_NOTIFICATIONS', check=False)
            adb('shell', 'monkey', '-p', PACKAGE, '1')
            device = Device(devtools_port(), shots)
            try:
                flows(device, mock)
            except Exception:
                traceback.print_exc()
                device.failures.append('flow aborted')
                with contextlib.suppress(Exception):
                    device.shot('failure')
    finally:
        mock.server.shutdown()
    if device is None:
        return 1
    print(f'{len(device.failures)} failed' if device.failures else 'all checks passed')
    return 1 if device.failures else 0


if __name__ == '__main__':
    sys.exit(main())
