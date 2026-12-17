"""Core of Casomira: time segments, idle handling and reports. No UI here, so it can be tested."""
import sqlite3
import time
from datetime import datetime, timedelta

IDLE_LIMIT = 15 * 60      # first 15 min without mouse or keyboard still count, then the timer stops
SLEEP_GAP = 90            # tick gap that means the PC was asleep
SAVE_EVERY = 30           # how often the open segment end is written to disk
DEFAULT_PROJECT = 'Práce u Andreje'   # first project; older data without a project lands here

SCHEMA = """
CREATE TABLE IF NOT EXISTS segments(
    id INTEGER PRIMARY KEY, start REAL NOT NULL, end REAL NOT NULL, task TEXT);
CREATE INDEX IF NOT EXISTS segments_start ON segments(start);
CREATE TABLE IF NOT EXISTS usage(
    minute INTEGER NOT NULL, app TEXT NOT NULL, title TEXT,
    secs INTEGER NOT NULL, active INTEGER NOT NULL, mouse INTEGER NOT NULL, keys INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS usage_minute ON usage(minute);
CREATE TABLE IF NOT EXISTS projects(
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, created REAL);
"""


def open_db(path):
    db = sqlite3.connect(path, check_same_thread=False)
    db.executescript(SCHEMA)
    for table in ('segments', 'usage'):
        if 'project' not in [r[1] for r in db.execute(f'PRAGMA table_info({table})')]:
            db.execute(f'ALTER TABLE {table} ADD COLUMN project INTEGER')
    if not db.execute('SELECT 1 FROM projects').fetchone():
        db.execute('INSERT INTO projects(name, created) VALUES(?,?)', (DEFAULT_PROJECT, time.time()))
    first = db.execute('SELECT MIN(id) FROM projects').fetchone()[0]
    db.execute('UPDATE segments SET project=? WHERE project IS NULL', (first,))
    db.execute('UPDATE usage SET project=? WHERE project IS NULL', (first,))
    db.commit()
    return db


# --- projects ---------------------------------------------------------------
def list_projects(db):
    return db.execute('SELECT id, name FROM projects ORDER BY id').fetchall()


def project_exists(db, pid):
    return db.execute('SELECT 1 FROM projects WHERE id=?', (pid,)).fetchone() is not None


def find_project(db, name):
    for pid, n in list_projects(db):
        if n.casefold() == name.casefold():
            return pid
    return None


def add_project(db, name):
    """Creates a project, or returns the one that already has this name."""
    name = name.strip()
    pid = find_project(db, name)
    if pid is None:
        pid = db.execute('INSERT INTO projects(name, created) VALUES(?,?)', (name, time.time())).lastrowid
        db.commit()
    return pid


def rename_project(db, pid, name):
    """False when another project already has the name."""
    name = name.strip()
    other = find_project(db, name)
    if not name or (other is not None and other != pid):
        return False
    db.execute('UPDATE projects SET name=? WHERE id=?', (name, pid))
    db.commit()
    return True


class Tracker:
    """Running timer. Time is stored as segments (start, end, task, project).
    Totals and reports are always for one project, by default the current one."""

    def __init__(self, db, task, project=None):
        self.db = db
        self.task = task
        self.project = project if project and project_exists(db, project) else list_projects(db)[0][0]
        self.running = False
        self.seg_id = None
        self.seg_start = None
        self.idle_since = None     # set while the "were you working?" question waits
        self.idle_project = None   # project that was running when the timer stopped
        self.last_tick = None
        self._saved = 0.0

    # --- segments -------------------------------------------------------
    def _open(self, now):
        cur = self.db.execute("INSERT INTO segments(start, end, task, project) VALUES(?,?,?,?)",
                              (now, now, self.task, self.project))
        self.db.commit()
        self.seg_id, self.seg_start, self._saved = cur.lastrowid, now, now

    def _close(self, end):
        end = max(end, self.seg_start)
        self.db.execute("UPDATE segments SET end=? WHERE id=?", (end, self.seg_id))
        self.db.commit()
        self.seg_id = self.seg_start = None

    # --- actions --------------------------------------------------------
    def start(self, now):
        if self.running:
            return
        if self.idle_since is not None:
            self.resolve_idle(False, now)
            return
        self.running = True
        self.idle_since = None
        self._open(now)

    def pause(self, now):
        if not self.running:
            return
        if self.seg_id is not None:
            self._close(now)
        self.running = False
        self.idle_since = None

    def set_task(self, task, now):
        if task == self.task:
            return
        if self.running and self.seg_id is not None:
            self._close(now)
            self.task = task
            self._open(now)
        else:
            self.task = task

    def set_project(self, project, task, now):
        """Switch project (and its last task); a running timer goes on in the new project."""
        if project == self.project and task == self.task:
            return
        if self.running and self.seg_id is not None:
            self._close(now)
            self.project, self.task = project, task
            self._open(now)
        else:
            self.project, self.task = project, task

    def tick(self, now, idle_s):
        """Called every second. Returns 'idle' when the question should pop up."""
        event = None
        if self.running and self.seg_id is not None:
            gap = now - self.last_tick if self.last_tick else 0
            if gap > SLEEP_GAP and gap >= IDLE_LIMIT:
                # PC slept: stop counting where the last tick was
                self.idle_since = max(self.last_tick, self.seg_start)
                self.idle_project = self.project
                self._close(self.idle_since)
                self.running = False
                event = 'idle'
            elif idle_s >= IDLE_LIMIT:
                self.idle_since = max(now - idle_s + IDLE_LIMIT, self.seg_start)
                self.idle_project = self.project
                self._close(self.idle_since)
                self.running = False
                event = 'idle'
            elif now - self._saved >= SAVE_EVERY:
                self.db.execute("UPDATE segments SET end=? WHERE id=?", (now, self.seg_id))
                self.db.commit()
                self._saved = now
        self.last_tick = now
        return event

    def resolve_idle(self, worked, now, stop=False):
        """Answer after an idle stop. The timer stopped 15 min after the last movement.
        worked=True counts the time away and continues, otherwise the time away is dropped;
        stop=True leaves the timer stopped."""
        if self.idle_since is None:
            return
        since, self.idle_since = self.idle_since, None
        project = self.idle_project or self.project
        if worked:
            self.db.execute("INSERT INTO segments(start, end, task, project) VALUES(?,?,?,?)",
                            (since, now, self.task, project))
        else:
            self.db.execute("DELETE FROM usage WHERE minute >= ? AND project=?", (int(since // 60) * 60, project))
        self.db.commit()
        if not stop:
            self.running = True
            self._open(now)

    # --- totals ---------------------------------------------------------
    def worked(self, a, b, now, project=None):
        """Seconds worked on a project between timestamps a and b (open segment counted live)."""
        project = project or self.project
        rows = self.db.execute(
            "SELECT id, start, end FROM segments WHERE end > ? AND start < ? AND project=?", (a, b, project)).fetchall()
        total = 0.0
        for sid, s, e in rows:
            if sid == self.seg_id:
                continue
            total += max(0.0, min(e, b) - max(s, a))
        if self.seg_id is not None and project == self.project:
            total += max(0.0, min(now, b) - max(self.seg_start, a))
        return total


class Usage:
    """Per-minute app activity, flushed to the usage table."""

    def __init__(self, db):
        self.db = db
        self.minute = None
        self.rows = {}

    def add(self, now, app, title, moved, typed, project=None):
        minute = int(now // 60) * 60
        if minute != self.minute:
            self.flush()
            self.minute = minute
        r = self.rows.setdefault((project, app), [0, 0, 0, 0, title])
        r[0] += 1
        r[1] += 1 if (moved or typed) else 0
        r[2] += 1 if moved else 0
        r[3] += 1 if typed else 0
        r[4] = title

    def flush(self):
        if self.minute is None or not self.rows:
            self.rows = {}
            return
        self.db.executemany(
            "INSERT INTO usage(minute, app, title, secs, active, mouse, keys, project) VALUES(?,?,?,?,?,?,?,?)",
            [(self.minute, app, r[4], r[0], r[1], r[2], r[3], p) for (p, app), r in self.rows.items()])
        self.db.commit()
        self.rows = {}


# --- periods and formatting ---------------------------------------------
def day_start(ts):
    d = datetime.fromtimestamp(ts)
    return datetime(d.year, d.month, d.day)


def periods(now):
    """Start timestamps of today, this week (Monday) and this month."""
    d = day_start(now)
    week = d - timedelta(days=d.weekday())
    month = d.replace(day=1)
    return d.timestamp(), week.timestamp(), month.timestamp()


def month_bounds(year, month):
    a = datetime(year, month, 1)
    b = datetime(year + (month == 12), month % 12 + 1, 1)
    return a, b


def month_report(tracker, year, month, now):
    """Days of the month with worked seconds and activity %, plus top apps (current project)."""
    a, b = month_bounds(year, month)
    p = tracker.project
    days = []
    d = a
    while d < b:
        e = d + timedelta(days=1)
        secs = tracker.worked(d.timestamp(), e.timestamp(), now)
        act = tracker.db.execute(
            "SELECT SUM(secs), SUM(active) FROM usage WHERE minute >= ? AND minute < ? AND project=?",
            (d.timestamp(), e.timestamp(), p)).fetchone()
        pct = round(100 * act[1] / act[0]) if act and act[0] else None
        if secs >= 60:
            days.append((d, secs, pct))
        d = e
    apps = tracker.db.execute(
        "SELECT app, SUM(secs) FROM usage WHERE minute >= ? AND minute < ? AND project=? "
        "GROUP BY app ORDER BY 2 DESC LIMIT 15", (a.timestamp(), b.timestamp(), p)).fetchall()
    total = tracker.worked(a.timestamp(), b.timestamp(), now)
    return days, apps, total


def hms(secs):
    secs = int(secs)
    return f"{secs // 3600:02d}:{secs % 3600 // 60:02d}:{secs % 60:02d}"


def hm(secs):
    secs = int(secs)
    return f"{secs // 3600} h {secs % 3600 // 60:02d} min"


def now_ts():
    return time.time()


# --- reports for a period -------------------------------------------------
APP_NAMES = {
    'chrome': 'Google Chrome', 'msedge': 'Microsoft Edge', 'firefox': 'Firefox', 'Code': 'VS Code',
    'Antigravity IDE': 'Antigravity', 'Antigravity': 'Antigravity', 'explorer': 'Průzkumník',
    'WhatsApp.Root': 'WhatsApp', 'WhatsApp': 'WhatsApp', 'Photos': 'Fotky', 'timedoctor2': 'Time Doctor',
    'pythonw': 'Časomíra', 'SearchHost': 'Hledání Windows', 'Adobe Premiere Pro': 'Premiere Pro',
    'AfterFX': 'After Effects', 'Photoshop': 'Photoshop', 'Claude': 'Claude', 'Telegram': 'Telegram',
    'ms-teams': 'Teams', 'Teams': 'Teams', 'olk': 'Outlook', 'OUTLOOK': 'Outlook', 'WINWORD': 'Word',
    'EXCEL': 'Excel', 'POWERPNT': 'PowerPoint', 'Figma': 'Figma', 'Notion': 'Notion', 'CapCut': 'CapCut',
    'Resolve': 'DaVinci Resolve', 'obs64': 'OBS', 'vlc': 'VLC', 'Discord': 'Discord', 'slack': 'Slack',
    'Zoom': 'Zoom', 'ApplicationFrameHost': 'Aplikace Windows', 'WindowsTerminal': 'Terminál',
    'Spotify': 'Spotify', 'plocha': 'Plocha',
}
TITLE_NOISE = {'Google Chrome', 'Microsoft Edge', 'Microsoft\u200b Edge', 'Antigravity IDE', 'Visual Studio Code',
               'Mozilla Firefox', 'Time Doctor 2', 'Adobe Premiere Pro', 'Claude', 'WhatsApp', 'Spotify Premium'}


def app_label(exe):
    return APP_NAMES.get(exe, exe)


def clean_title(app, title):
    parts = [p.strip() for p in (title or '').split(' - ') if p.strip()]
    keep = [p for p in parts if p not in TITLE_NOISE and p != app and p != app_label(app)]
    return ' · '.join(keep)


def period_report(tracker, a, b, now):
    """Everything the report needs for [a, b) given as datetimes, for the current project only."""
    A, B, P = a.timestamp(), b.timestamp(), tracker.project
    db = tracker.db
    blocks = []
    for sid, s, e, task in db.execute(
            "SELECT id, start, end, task FROM segments WHERE end > ? AND start < ? AND project=? ORDER BY start",
            (A, B, P)):
        if sid == tracker.seg_id:
            continue
        if e > s:
            blocks.append((max(s, A), min(e, B), task))
    if tracker.seg_id is not None and tracker.seg_start < B and now > A:
        blocks.append((max(tracker.seg_start, A), min(now, B), tracker.task))
    blocks.sort()

    days = []
    d = a
    while d < b:
        e = d + timedelta(days=1)
        days.append((d, tracker.worked(d.timestamp(), e.timestamp(), now)))
        d = e

    act = db.execute("SELECT SUM(secs), SUM(active) FROM usage WHERE minute >= ? AND minute < ? AND project=?",
                     (A, B, P)).fetchone()
    activity = round(100 * act[1] / act[0]) if act and act[0] else None

    apps = {}
    for app, secs in db.execute(
            "SELECT app, SUM(secs) FROM usage WHERE minute >= ? AND minute < ? AND project=? GROUP BY app", (A, B, P)):
        label = app_label(app)
        apps[label] = apps.get(label, 0) + secs
    apps = sorted(((n, s) for n, s in apps.items() if s >= 60), key=lambda x: -x[1])

    titles = {}
    for app, title, secs in db.execute(
            "SELECT app, title, SUM(secs) FROM usage WHERE minute >= ? AND minute < ? AND project=? GROUP BY app, title",
            (A, B, P)):
        t = clean_title(app, title)
        if not t:
            continue
        key = (app_label(app), t)
        titles[key] = titles.get(key, 0) + secs
    titles = sorted(((k[1], k[0], s) for k, s in titles.items() if s >= 60), key=lambda x: -x[2])[:12]

    return {'blocks': blocks, 'days': days, 'apps': apps, 'titles': titles,
            'total': tracker.worked(A, B, now), 'activity': activity}
