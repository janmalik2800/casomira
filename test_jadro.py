import unittest
from datetime import datetime

from datetime import timedelta

import os
import sqlite3
import tempfile

from jadro import (DEFAULT_PROJECT, IDLE_LIMIT, Tracker, Usage, add_project, clean_title, list_projects,
                   month_report, open_db, period_report, rename_project)

T0 = datetime(2026, 12, 8, 9, 0).timestamp()


def run(tr, start, end, idle_at=None):
    """Tick every second from start to end; system idle grows from idle_at."""
    t = start
    ev = None
    while t <= end:
        idle = 0 if idle_at is None or t < idle_at else t - idle_at
        e = tr.tick(t, idle)
        ev = ev or e
        t += 1
    return ev


class TrackerTest(unittest.TestCase):
    def setUp(self):
        self.tr = Tracker(open_db(':memory:'), 'Práce')

    def test_counts_running_time(self):
        self.tr.start(T0)
        run(self.tr, T0, T0 + 3600)
        self.assertAlmostEqual(self.tr.worked(T0 - 10, T0 + 99999, T0 + 3600), 3600)

    def test_pause_stops_counting(self):
        self.tr.start(T0)
        self.tr.pause(T0 + 600)
        self.assertAlmostEqual(self.tr.worked(T0, T0 + 99999, T0 + 5000), 600)

    def test_idle_asks_and_break_is_not_counted(self):
        self.tr.start(T0)
        ev = run(self.tr, T0, T0 + 600 + IDLE_LIMIT, idle_at=T0 + 600)
        self.assertEqual(ev, 'idle')
        self.assertFalse(self.tr.running)  # stopped 15 min after the last movement
        # the 15 idle minutes count, then frozen while the question waits
        self.assertAlmostEqual(self.tr.worked(T0, T0 + 99999, T0 + 5000), 600 + IDLE_LIMIT)
        self.tr.resolve_idle(False, T0 + 3000)
        self.assertTrue(self.tr.running)
        self.assertAlmostEqual(self.tr.worked(T0, T0 + 99999, T0 + 3600), 600 + IDLE_LIMIT + 600)

    def test_idle_worked_counts_time_away(self):
        self.tr.start(T0)
        run(self.tr, T0, T0 + 600 + IDLE_LIMIT, idle_at=T0 + 600)
        self.tr.resolve_idle(True, T0 + 3000)
        self.assertAlmostEqual(self.tr.worked(T0, T0 + 99999, T0 + 3600), 3600)

    def test_idle_stop(self):
        self.tr.start(T0)
        run(self.tr, T0, T0 + 600 + IDLE_LIMIT, idle_at=T0 + 600)
        self.tr.resolve_idle(False, T0 + 3000, stop=True)
        self.assertFalse(self.tr.running)
        self.assertAlmostEqual(self.tr.worked(T0, T0 + 99999, T0 + 9000), 600 + IDLE_LIMIT)

    def test_short_idle_is_counted(self):
        self.tr.start(T0)
        ev = run(self.tr, T0, T0 + 600 + IDLE_LIMIT - 1, idle_at=T0 + 600)  # 1 s short of the limit
        self.assertIsNone(ev)

    def test_sleep_gap_asks(self):
        self.tr.start(T0)
        run(self.tr, T0, T0 + 600)
        ev = self.tr.tick(T0 + 600 + 3 * 3600, 0)
        self.assertEqual(ev, 'idle')
        self.assertAlmostEqual(self.tr.worked(T0, T0 + 99999, T0 + 99999), 600)

    def test_task_change_splits_segment(self):
        self.tr.start(T0)
        self.tr.set_task('Střih', T0 + 100)
        self.tr.pause(T0 + 300)
        rows = self.tr.db.execute("SELECT task, end - start FROM segments ORDER BY id").fetchall()
        self.assertEqual(rows, [('Práce', 100.0), ('Střih', 200.0)])

    def test_crosses_midnight(self):
        late = datetime(2026, 12, 8, 23, 30).timestamp()
        self.tr.start(late)
        self.tr.pause(late + 3600)
        d8 = datetime(2026, 12, 8).timestamp()
        d9 = datetime(2026, 12, 9).timestamp()
        self.assertAlmostEqual(self.tr.worked(d8, d9, late + 9999), 1800)

    def test_month_report(self):
        u = Usage(self.tr.db)
        self.tr.start(T0)
        for i in range(120):
            u.add(T0 + i, 'chrome', 'YouTube', i % 2 == 0, False, self.tr.project)
        u.flush()
        self.tr.pause(T0 + 120)
        days, apps, total = month_report(self.tr, 2026, 12, T0 + 200)
        self.assertEqual(len(days), 1)
        self.assertEqual(days[0][2], 50)
        self.assertEqual(apps, [('chrome', 120)])
        self.assertAlmostEqual(total, 120)

    def test_clean_title(self):
        self.assertEqual(clean_title('Antigravity IDE', 'Real Dashboard - Antigravity IDE - Solidtime a Time Doctor'),
                         'Real Dashboard · Solidtime a Time Doctor')
        self.assertEqual(clean_title('chrome', 'YouTube - Google Chrome'), 'YouTube')
        self.assertEqual(clean_title('explorer', ''), '')

    def test_period_report_day(self):
        u = Usage(self.tr.db)
        self.tr.start(T0)
        for i in range(180):
            u.add(T0 + i, 'chrome', 'Stripe - Google Chrome', True, False, self.tr.project)
        u.flush()
        self.tr.pause(T0 + 180)
        self.tr.start(T0 + 600)
        day = datetime(2026, 12, 8)
        r = period_report(self.tr, day, day + timedelta(days=1), T0 + 660)
        self.assertEqual(len(r['blocks']), 2)          # finished + live segment
        self.assertAlmostEqual(r['total'], 240)
        self.assertEqual(r['apps'], [('Google Chrome', 180)])
        self.assertEqual(r['titles'], [('Stripe', 'Google Chrome', 180)])
        self.assertEqual(r['activity'], 100)



class ProjectTest(unittest.TestCase):
    def setUp(self):
        self.db = open_db(':memory:')
        self.tr = Tracker(self.db, '')

    def test_first_project_exists(self):
        self.assertEqual([n for _, n in list_projects(self.db)], [DEFAULT_PROJECT])
        self.assertEqual(self.tr.project, list_projects(self.db)[0][0])

    def test_old_data_moves_to_first_project(self):
        path = os.path.join(tempfile.mkdtemp(), 'stara.db')
        old = sqlite3.connect(path)
        old.executescript("""CREATE TABLE segments(id INTEGER PRIMARY KEY, start REAL NOT NULL, end REAL NOT NULL, task TEXT);
            CREATE TABLE usage(minute INTEGER NOT NULL, app TEXT NOT NULL, title TEXT, secs INTEGER NOT NULL,
            active INTEGER NOT NULL, mouse INTEGER NOT NULL, keys INTEGER NOT NULL);
            INSERT INTO segments(start, end, task) VALUES (1000, 4600, 'Práce pro Andreje');
            INSERT INTO usage VALUES (960, 'chrome', 'x', 60, 60, 60, 0);""")
        old.commit()
        old.close()
        db = open_db(path)
        tr = Tracker(db, '')
        self.assertAlmostEqual(tr.worked(0, 9999, 9999), 3600)
        self.assertEqual(db.execute('SELECT COUNT(*) FROM usage WHERE project=?', (tr.project,)).fetchone()[0], 1)
        db.close()
        db = open_db(path)   # second start changes nothing
        self.assertEqual(len(list_projects(db)), 1)
        db.close()

    def test_switch_while_running_splits_between_projects(self):
        andrej = self.tr.project
        kluci = add_project(self.db, 'Kluci')
        self.tr.start(T0)
        self.tr.set_project(kluci, 'Web', T0 + 600)
        self.tr.pause(T0 + 1000)
        self.assertAlmostEqual(self.tr.worked(T0, T0 + 9999, T0 + 2000, andrej), 600)
        self.assertAlmostEqual(self.tr.worked(T0, T0 + 9999, T0 + 2000, kluci), 400)
        self.assertAlmostEqual(self.tr.worked(T0, T0 + 9999, T0 + 2000), 400)   # current = Kluci

    def test_live_segment_counts_only_for_its_project(self):
        andrej = self.tr.project
        kluci = add_project(self.db, 'Kluci')
        self.tr.set_project(kluci, '', T0)
        self.tr.start(T0)
        self.assertAlmostEqual(self.tr.worked(T0, T0 + 9999, T0 + 300, andrej), 0)
        self.assertAlmostEqual(self.tr.worked(T0, T0 + 9999, T0 + 300, kluci), 300)

    def test_report_shows_only_current_project(self):
        u = Usage(self.db)
        self.tr.start(T0)
        for i in range(120):
            u.add(T0 + i, 'chrome', 'Stripe - Google Chrome', True, False, self.tr.project)
        u.flush()
        self.tr.pause(T0 + 120)
        kluci = add_project(self.db, 'Kluci')
        self.tr.set_project(kluci, 'Logo', T0 + 200)
        self.tr.start(T0 + 200)
        for i in range(200, 500):
            u.add(T0 + i, 'Photoshop', 'logo.psd', True, False, self.tr.project)
        u.flush()
        self.tr.pause(T0 + 500)
        day = datetime(2026, 12, 8)
        r = period_report(self.tr, day, day + timedelta(days=1), T0 + 600)
        self.assertAlmostEqual(r['total'], 300)
        self.assertEqual(r['apps'], [('Photoshop', 300)])
        self.assertEqual([b[2] for b in r['blocks']], ['Logo'])

    def test_idle_answer_counts_for_project_that_was_running(self):
        andrej = self.tr.project
        kluci = add_project(self.db, 'Kluci')
        self.tr.start(T0)
        t = T0
        while self.tr.tick(t, 0 if t < T0 + 600 else t - T0 - 600) != 'idle':
            t += 1
        self.tr.set_project(kluci, '', t + 10)
        self.tr.resolve_idle(True, t + 100, stop=True)
        self.assertAlmostEqual(self.tr.worked(T0, T0 + 99999, t + 200, andrej), t + 100 - T0)
        self.assertAlmostEqual(self.tr.worked(T0, T0 + 99999, t + 200, kluci), 0)

    def test_add_and_rename(self):
        a = add_project(self.db, 'Kluci')
        self.assertEqual(add_project(self.db, ' kluci '), a)          # same name, no duplicate
        self.assertFalse(rename_project(self.db, a, DEFAULT_PROJECT))  # name taken
        self.assertFalse(rename_project(self.db, a, '  '))
        self.assertTrue(rename_project(self.db, a, 'Kluci web'))
        self.assertIn((a, 'Kluci web'), list_projects(self.db))


if __name__ == '__main__':
    unittest.main()
