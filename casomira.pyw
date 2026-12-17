"""Casomira: a small personal Time Doctor for Windows. Run with pythonw."""
import ctypes
import json
import os
import subprocess
import sys
import threading
import time
import winsound
from ctypes import wintypes
from datetime import datetime, timedelta

import webview

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from jadro import (Tracker, Usage, add_project, day_start, hm, hms, list_projects, now_ts, open_db,  # noqa: E402
                   period_report, periods, rename_project)

APP = 'Časomíra'
DATA_DIR = os.environ.get('CASOMIRA_DATA') or os.path.join(
    os.environ.get('LOCALAPPDATA', os.path.expanduser('~')), 'Casomira')
DB_PATH = os.path.join(DATA_DIR, 'cas.db')
SETTINGS_PATH = os.path.join(DATA_DIR, 'nastaveni.json')
STARTUP_LNK = os.path.join(os.environ.get('APPDATA', ''),
                           r'Microsoft\Windows\Start Menu\Programs\Startup\Casomira.lnk')
UI = os.path.join(HERE, 'ui')
GREEN = '#0B7A4B'
MONTHS = ['leden', 'únor', 'březen', 'duben', 'květen', 'červen', 'červenec', 'srpen',
          'září', 'říjen', 'listopad', 'prosinec']
WEEKDAYS = ['po', 'út', 'st', 'čt', 'pá', 'so', 'ne']
WEEKDAYS_LONG = ['pondělí', 'úterý', 'středa', 'čtvrtek', 'pátek', 'sobota', 'neděle']
BAR_W, BAR_H = 300, 34
RESUME_WITHIN = 120  # restart within 2 min of a running timer continues it

# --- Win32 ---------------------------------------------------------------
user32 = ctypes.windll.user32
kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [('cbSize', wintypes.UINT), ('dwTime', wintypes.DWORD)]


user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                ctypes.POINTER(wintypes.DWORD)]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.GetTickCount.restype = wintypes.DWORD
kernel32.CreateMutexW.restype = wintypes.HANDLE
_names = {}


def idle_seconds():
    lii = LASTINPUTINFO()
    lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
    user32.GetLastInputInfo(ctypes.byref(lii))
    return ((kernel32.GetTickCount() - lii.dwTime) & 0xFFFFFFFF) / 1000.0


def cursor_pos():
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def foreground():
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return 'plocha', ''
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buf, 512)
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    name = _names.get(pid.value)
    if name is None:
        name = 'neznámá'
        h = kernel32.OpenProcess(0x1000, False, pid.value)
        if h:
            pbuf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(1024)
            if kernel32.QueryFullProcessImageNameW(h, 0, pbuf, ctypes.byref(size)):
                name = os.path.splitext(os.path.basename(pbuf.value))[0]
            kernel32.CloseHandle(h)
        if len(_names) > 500:
            _names.clear()
        _names[pid.value] = name
    return name, buf.value


# --- settings and autostart ----------------------------------------------
def load_settings():
    try:
        with open(SETTINGS_PATH, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_settings(s):
    tmp = SETTINGS_PATH + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(s, f, ensure_ascii=False, indent=1)
    os.replace(tmp, SETTINGS_PATH)


def set_autostart(on):
    if not on:
        if os.path.exists(STARTUP_LNK):
            os.remove(STARTUP_LNK)
        return
    q = lambda x: x.replace("'", "''")  # noqa: E731
    pyw = os.path.join(os.path.dirname(sys.executable), 'pythonw.exe')
    script = os.path.abspath(__file__)
    ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{q(STARTUP_LNK)}');"
          f"$s.TargetPath='{q(pyw)}';$s.Arguments='\"{q(script)}\"';$s.WorkingDirectory='{q(HERE)}';$s.Save()")
    subprocess.run(['powershell', '-NoProfile', '-Command', ps], creationflags=0x08000000, check=False)


def icon_image(size=64):
    """Stopwatch on a rounded green square, drawn large and scaled down for smooth edges."""
    import math
    from PIL import Image, ImageDraw
    S = 1024
    img = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    white = (255, 255, 255, 255)
    d.rounded_rectangle([0, 0, S - 1, S - 1], radius=S * 0.23, fill=GREEN)
    cx, cy, r, t = S / 2, S * 0.56, S * 0.30, S * 0.078
    cw, ch = S * 0.13, S * 0.07
    top = cy - r - t / 2
    d.rounded_rectangle([cx - cw / 2, top - ch - S * 0.035, cx + cw / 2, top - S * 0.035], radius=S * 0.02, fill=white)
    d.rectangle([cx - S * 0.025, top - S * 0.05, cx + S * 0.025, cy - r], fill=white)
    d.ellipse([cx - r - t / 2, cy - r - t / 2, cx + r + t / 2, cy + r + t / 2], outline=white, width=int(t))
    a = math.radians(-60)
    x2, y2 = cx + r * 0.62 * math.cos(a), cy + r * 0.62 * math.sin(a)
    d.line([cx, cy, x2, y2], fill=white, width=int(t * 0.85))
    d.ellipse([x2 - t * 0.42, y2 - t * 0.42, x2 + t * 0.42, y2 + t * 0.42], fill=white)
    d.ellipse([cx - t * 0.75, cy - t * 0.75, cx + t * 0.75, cy + t * 0.75], fill=white)
    return img.resize((size, size), Image.LANCZOS)


def away_text(secs):
    secs = int(secs)
    return f'{secs // 3600} h {secs % 3600 // 60} min' if secs >= 3600 else f'{secs // 60} min'


# --- app -----------------------------------------------------------------
class Api:
    """Methods callable from the web UI. Windows are kept in private attributes."""

    def __init__(self):
        os.makedirs(DATA_DIR, exist_ok=True)
        self._s = load_settings()
        self._db = open_db(DB_PATH)
        self._migrate_settings()
        pid = self._s.get('project')
        self._tr = Tracker(self._db, '', pid)
        self._tr.task = self._task_of(self._tr.project)
        self._usage = Usage(self._db)
        self._lock = threading.RLock()
        self._alive = True
        self._main = self._bar = self._prompt = self._icon = None
        self._last_pos = cursor_pos()
        self._resume()

    def _migrate_settings(self):
        """Before projects, one task and one recent list were kept for everything."""
        if 'project' in self._s:
            return
        first = list_projects(self._db)[0][0]
        self._s['project'] = first
        self._s['recent_p'] = {str(first): [t for t in self._s.pop('recent', []) if t != 'Práce pro Andreje']}
        self._s['tasks'] = {}
        self._s.pop('task', None)
        save_settings(self._s)

    def _task_of(self, pid):
        return self._s.get('tasks', {}).get(str(pid), '')

    def _recent_of(self, pid):
        return self._s.get('recent_p', {}).get(str(pid), [])

    def _project_name(self, pid=None):
        pid = pid or self._tr.project
        return next((n for i, n in list_projects(self._db) if i == pid), '')

    def _resume(self):
        """After a crash or a restart during measuring, continue from where the timer stopped."""
        if not self._s.get('running'):
            return
        last = self._db.execute('SELECT MAX(end) FROM segments').fetchone()[0]
        if last and 0 <= now_ts() - last <= RESUME_WITHIN:
            self._tr.start(last)
        else:
            self._s['running'] = False
            save_settings(self._s)

    def _remember_running(self):
        if self._s.get('running') != self._tr.running:
            self._s['running'] = self._tr.running
            save_settings(self._s)

    # ---- read ----
    def state(self):
        with self._lock:
            now = now_ts()
            d, w, m = periods(now)
            today = self._tr.worked(d, now + 1, now)
            waiting = self._tr.idle_since is not None
            projects = [{'id': pid, 'name': name, 'today_hm': hm(self._tr.worked(d, now + 1, now, pid))}
                        for pid, name in list_projects(self._db)]
            return {
                'running': self._tr.running,
                'waiting': waiting,
                'task': self._tr.task,
                'project': self._tr.project,
                'project_name': next((p['name'] for p in projects if p['id'] == self._tr.project), ''),
                'projects': projects,
                'recent': self._recent_of(self._tr.project),
                'today_hms': hms(today),
                'today_hm': hm(today),
                'week_hm': hm(self._tr.worked(w, now + 1, now)),
                'month_hm': hm(self._tr.worked(m, now + 1, now)),
                'bar': self._s.get('bar', True),
                'autostart': os.path.exists(STARTUP_LNK),
                'idle_from': datetime.fromtimestamp(self._tr.idle_since).strftime('%H:%M') if waiting else '',
                'away': away_text(now - self._tr.idle_since) if waiting else '',
            }

    def report(self, kind, offset):
        """kind: den, tyden, mesic; offset: 0 = current, -1 = previous ..."""
        offset = int(offset or 0)
        now = now_ts()
        today = day_start(now)
        if kind == 'den':
            a = today + timedelta(days=offset)
            b = a + timedelta(days=1)
            label = ('Dnes, ' if offset == 0 else '') + f'{WEEKDAYS_LONG[a.weekday()]} {a.day}. {a.month}.'
        elif kind == 'tyden':
            a = today - timedelta(days=today.weekday()) + timedelta(weeks=offset)
            b = a + timedelta(days=7)
            e = b - timedelta(days=1)
            label = f'{a.day}. {a.month}. až {e.day}. {e.month}.'
        else:
            y, m = today.year, today.month + offset
            while m < 1:
                y, m = y - 1, m + 12
            while m > 12:
                y, m = y + 1, m - 12
            a = datetime(y, m, 1)
            b = datetime(y + (m == 12), m % 12 + 1, 1)
            label = f'{MONTHS[m - 1]} {y}'
        with self._lock:
            self._usage.flush()
            r = period_report(self._tr, a, b, now)

        out = {'kind': kind, 'offset': offset, 'label': label, 'total': hm(r['total']),
               'activity': f"{r['activity']} %" if r['activity'] is not None else 'zatím nic',
               'top': r['apps'][0][0] if r['apps'] else 'zatím nic',
               'future': b.timestamp() > now and offset >= 0}
        if kind == 'den':
            hours = [datetime.fromtimestamp(x).hour for blk in r['blocks'] for x in blk[:2]]
            h0 = min([8] + hours)
            h1 = max([18] + [h + 1 for h in hours])
            h1 = min(24, h1 + (h1 - h0) % 2)
            span = (h1 - h0) * 3600
            merged = []
            for blk in r['blocks']:
                if merged and blk[2] == merged[-1][2] and blk[0] - merged[-1][1] <= 180:
                    merged[-1] = (merged[-1][0], blk[1], blk[2])
                else:
                    merged.append(tuple(blk))
            r['blocks'] = merged
            base = a.timestamp() + h0 * 3600
            out['axis'] = list(range(h0, h1 + 1, 2))
            out['blocks'] = [{
                'l': round(100 * (s - base) / span, 3), 'w': round(100 * (e - s) / span, 3),
                'tip': f"{datetime.fromtimestamp(s):%H:%M} až {datetime.fromtimestamp(e):%H:%M}, {hm(e - s)}",
                'task': t or ''} for s, e, t in r['blocks']]
        else:
            top = max([8 * 3600] + [secs for _, secs in r['days']])
            out['bars'] = [{
                'h': round(100 * secs / top, 2), 'secs': secs, 'hm': hm(secs),
                'short': WEEKDAYS[d.weekday()] if kind == 'tyden' else str(d.day),
                'tip': f'{WEEKDAYS[d.weekday()]} {d.day}. {d.month}.'} for d, secs in r['days']]
            out['days'] = [{'day': f'{WEEKDAYS[d.weekday()]} {d.day}. {d.month}.', 'hm': hm(secs)}
                           for d, secs in r['days'] if secs >= 60]
        all_secs = sum(sec for _, sec in r['apps']) or 1
        out['apps'] = [{'name': n, 'hm': hm(sec), 'pct': round(100 * sec / all_secs)} for n, sec in r['apps'][:10]]
        return out

    # ---- actions ----
    def toggle(self):
        with self._lock:
            now = now_ts()
            if self._tr.idle_since is not None:
                self._resolve('break')
                return
            if self._tr.running:
                self._usage.flush()
                self._tr.pause(now)
            else:
                self._tr.start(now)
            self._remember_running()

    def set_task(self, task):
        task = (task or '').strip()
        if not task:
            return
        with self._lock:
            pid = str(self._tr.project)
            self._tr.set_task(task, now_ts())
            self._s.setdefault('recent_p', {})[pid] = ([task] + [t for t in self._recent_of(pid) if t != task])[:12]
            self._s.setdefault('tasks', {})[pid] = task
            save_settings(self._s)

    def set_project(self, pid):
        pid = int(pid)
        with self._lock:
            if pid not in [i for i, _ in list_projects(self._db)] or pid == self._tr.project:
                return
            self._usage.flush()
            self._tr.set_project(pid, self._task_of(pid), now_ts())
            self._s['project'] = pid
            save_settings(self._s)

    def add_project(self, name):
        """Creates the project (or finds one with the same name) and switches to it."""
        name = (name or '').strip()[:60]
        if not name:
            return False
        with self._lock:
            pid = add_project(self._db, name)
        self.set_project(pid)
        return True

    def rename_project(self, pid, name):
        with self._lock:
            return rename_project(self._db, int(pid), (name or '').strip()[:60])

    def set_bar(self, on):
        self._s['bar'] = bool(on)
        save_settings(self._s)
        if self._bar:
            if on:
                self._bar.show()
            else:
                self._bar.hide()

    def set_autostart(self, on):
        set_autostart(bool(on))

    def answer(self, kind):
        with self._lock:
            self._resolve(kind)

    def _resolve(self, kind):
        self._tr.resolve_idle(kind == 'work', now_ts(), stop=kind == 'stop')
        self._remember_running()
        if self._prompt:
            self._prompt.hide()

    def show_main(self):
        if self._main:
            self._main.show()
            self._main.restore()

    def hide_main(self):
        if self._main:
            self._main.hide()
        if not self._s.get('told_tray') and self._icon:
            self._s['told_tray'] = True
            save_settings(self._s)
            try:
                self._icon.notify('Čas běží dál. Okno otevřeš přes ikonu vedle hodin.', APP)
            except Exception:
                pass

    def quit(self):
        with self._lock:
            self._alive = False
            self._usage.flush()
            self._tr.pause(now_ts())
            self._remember_running()
        if self._icon:
            self._icon.stop()
        for w in list(webview.windows):
            w.destroy()

    # ---- background ----
    def loop(self):
        while self._alive:
            start = time.time()
            try:
                self.tick()
            except Exception:
                pass
            time.sleep(max(0.2, 1 - (time.time() - start)))

    def tick(self):
        with self._lock:
            now = now_ts()
            idle = idle_seconds()
            if self._tr.tick(now, idle) == 'idle':
                self._usage.flush()
                self._remember_running()
                winsound.MessageBeep()
                if self._prompt:
                    self._prompt.show()
                    self._prompt.restore()
            if self._tr.running and self._tr.seg_id is not None:
                app, title = foreground()
                pos = cursor_pos()
                moved = pos != self._last_pos
                self._last_pos = pos
                self._usage.add(now, app, title, moved, idle < 1.5 and not moved, self._tr.project)
            if self._icon and int(now) % 30 == 0:
                d, _, _ = periods(now)
                self._icon.title = f'{APP}, {self._project_name()} {hm(self._tr.worked(d, now + 1, now))}'

    def start_tray(self):
        try:
            import pystray
        except ImportError:
            return
        menu = pystray.Menu(
            pystray.MenuItem('Otevřít', lambda i, it: self.show_main(), default=True),
            pystray.MenuItem(lambda it: 'Pauza' if self._tr.running else 'Start', lambda i, it: self.toggle()),
            pystray.MenuItem('Malá lišta s časem', lambda i, it: self.set_bar(not self._s.get('bar', True)),
                             checked=lambda it: self._s.get('bar', True)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem('Ukončit Časomíru', lambda i, it: self.quit()),
        )
        self._icon = pystray.Icon('casomira', icon_image(64), APP, menu)
        threading.Thread(target=self._icon.run, daemon=True).start()


def create_windows(api):
    sx, sy, sw, sh = 0, 0, 1920, 1080
    try:
        scr = next((x for x in webview.screens if x.x == 0 and x.y == 0), webview.screens[0])
        sx, sy, sw, sh = scr.x, scr.y, scr.width, scr.height
    except Exception:
        pass
    api._s['bar'] = True  # the bar always comes back after a restart
    api._main = webview.create_window(
        APP, os.path.join(UI, 'main.html'), js_api=api, width=460, height=700, min_size=(420, 600),
        background_color='#FFFFFF', text_select=False)
    bx, by = sx + sw - BAR_W - 24, sy + sh - BAR_H - 80
    api._bar = webview.create_window(
        'Časomíra lišta', os.path.join(UI, 'bar.html'), js_api=api, width=BAR_W, height=BAR_H,
        x=bx, y=by, frameless=True, on_top=True, resizable=False, background_color='#161616', min_size=(120, 30),
        focus=False, shadow=True)
    api._prompt = webview.create_window(
        APP, os.path.join(UI, 'prompt.html'), js_api=api, width=580, height=270, resizable=False,
        on_top=True, hidden=True, background_color='#FFFFFF')

    def on_main_closing():
        if api._alive:
            api.hide_main()
            return False

    def on_prompt_closing():
        if api._alive:
            api.answer('break')
            return False

    def on_bar_closing():
        if api._alive:
            api.set_bar(False)
            return False

    def on_bar_moved(x, y):
        try:
            r = wintypes.RECT()
            user32.GetWindowRect(wintypes.HWND(api._bar.native.Handle.ToInt64()), ctypes.byref(r))
            api._s['bar_px'] = [r.left, r.top]
            save_settings(api._s)
        except Exception:
            pass

    api._main.events.closing += on_main_closing
    api._prompt.events.closing += on_prompt_closing
    api._bar.events.closing += on_bar_closing
    api._bar.events.moved += on_bar_moved


def set_window_icons(api):
    """WinForms shows the Python icon; swap in ours via WM_SETICON."""
    path = os.path.join(DATA_DIR, 'ikona.ico')
    try:
        icon_image(256).save(path, sizes=[(16, 16), (32, 32), (48, 48), (256, 256)])
        user32.LoadImageW.restype = wintypes.HANDLE
        user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int,
                                      ctypes.c_int, wintypes.UINT]
        user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        small = user32.LoadImageW(None, path, 1, 16, 16, 0x10)
        big = user32.LoadImageW(None, path, 1, 32, 32, 0x10)
        for w in (api._main, api._bar, api._prompt):
            for _ in range(50):
                if w.native is not None:
                    break
                time.sleep(0.1)
            hwnd = w.native.Handle.ToInt64()
            user32.SendMessageW(hwnd, 0x80, 0, small)
            user32.SendMessageW(hwnd, 0x80, 1, big)
    except Exception:
        pass


def place_bar(api):
    """Put the bar back where it was dragged, in screen pixels, if that spot is on a monitor."""
    pos = api._s.get('bar_px')
    if not pos:
        return
    try:
        user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        user32.MonitorFromPoint.restype = wintypes.HANDLE
        if not user32.MonitorFromPoint(wintypes.POINT(pos[0] + 40, pos[1] + 20), 0):
            return  # monitor gone, keep the default corner
        hwnd = wintypes.HWND(api._bar.native.Handle.ToInt64())
        user32.SetWindowPos(hwnd, wintypes.HWND(-1), pos[0], pos[1], 0, 0, 0x0001 | 0x0010)
    except Exception:
        pass


def clear_page_cache():
    """WebView2 keeps old copies of ui/ files; after an update the window would show the old page."""
    import shutil
    base = os.path.join(DATA_DIR, 'webview', 'EBWebView', 'Default')
    for name in ('Cache', 'Code Cache', 'Service Worker'):
        shutil.rmtree(os.path.join(base, name), ignore_errors=True)


def main():
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('Casomira')
    except Exception:
        pass
    kernel32.CreateMutexW(None, False, 'Local\\Casomira_jedna_instance' + ('_test' if os.environ.get('CASOMIRA_DATA') else ''))
    if ctypes.get_last_error() == 183:  # already running
        return
    api = Api()
    clear_page_cache()
    create_windows(api)

    def started():
        set_window_icons(api)
        place_bar(api)
        api.start_tray()
        threading.Thread(target=api.loop, daemon=True).start()

    webview.start(started, private_mode=False, storage_path=os.path.join(DATA_DIR, 'webview'))
    with api._lock:
        if api._alive:
            api._alive = False
            api._usage.flush()
            api._tr.pause(now_ts())


if __name__ == '__main__':
    main()
