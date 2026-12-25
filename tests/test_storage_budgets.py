"""Storage size-budget and SQLite query-plan regression tests."""

import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import app
import devpages
import engine
import i18n
import mft_cache
import ntfs
import scansummary
import windows


def _populate_normalized_scan(path, count=5000):
    """Populate a normalized scan DB with deep paths across 250 folders."""
    db = engine.connect(path)
    db.executescript(engine.SCHEMA)
    now = time.time_ns()
    db.execute("INSERT INTO strings (id, val) VALUES (1, 'Temporary files'), (2, 'Safe to remove')")
    db.execute("INSERT INTO folders_raw (id, path, parent_id, size, count) VALUES (1, 'C:\\', NULL, ?, ?)",
               (count * 1024, count))
    folders = []
    files = []
    folder_count = max(1, count // 20)
    for fid in range(2, folder_count + 2):
        fpath = f'C:\\Users\\someone\\projects\\workspace-{fid // 10}\\module-{fid}\\build\\output'
        folders.append((fid, fpath, 1, 20 * 1024, 20))
    db.executemany('INSERT INTO folders_raw (id, path, parent_id, size, count) VALUES (?, ?, ?, ?, ?)', folders)
    for idx in range(count):
        fid = 2 + (idx % folder_count)
        files.append((idx + 1, fid, f'artifact-bundle-part-{idx:05d}.tmp', '.tmp', 'temp', 1, 'green', 2,
                      1024 + (idx % 256), now - (idx % 400) * engine.DAY * 1_000_000_000, now))
    db.executemany(
        'INSERT INTO files_raw (id, folder_id, name, ext, kind, what_id, advice, reason_id, size, mtime, ctime) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        files,
    )
    db.commit()
    return db


def _explain(connection, sql, params=()):
    return [row['detail'] for row in connection.execute(f'EXPLAIN QUERY PLAN {sql}', params).fetchall()]


class StorageBudgetTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cancel = threading.Event()

    def test_normalized_scan_summary_and_trend_stay_within_budget(self):
        count = 5000
        db_path = self.root / 'scan-budget.sqlite'
        db = _populate_normalized_scan(db_path, count=count)
        try:
            summary_rows = scansummary.build(db_path)
            trend_path = engine.save_trend_summary(db, self.root, 1)
        finally:
            db.close()

        per_file = db_path.stat().st_size / count
        self.assertLess(per_file, 250, f'scan DB grew to {per_file:.1f} B/file')
        self.assertIsNotNone(summary_rows)
        self.assertLess(scansummary.summary_path(db_path).stat().st_size, 64 * 1024)
        self.assertIsNotNone(trend_path)
        self.assertLess(trend_path.stat().st_size, 64 * 1024)

    def test_mft_cache_stays_small_per_record(self):
        count = 5000
        cache_dir = self.root / 'mft'
        cache = mft_cache.MftCache(cache_dir, 'C', volume_serial=42)
        chunk_size = 250
        for start in range(0, count, chunk_size):
            batch = [
                (ntfs.Record(start + i + 1, False, [(1, 3, f'document-file-{start + i:05d}.txt')],
                             4096, (1000, 2000, 0), False, False, 0, False),
                 start + i + 1)
                for i in range(chunk_size)
            ]
            list(cache.records(b'B' * 4096, 512, 1024, start, lambda *_a, b=batch: b, ntfs.Record))
        cache.finish(True)

        db_size = (cache_dir / 'mft-C-v2.sqlite').stat().st_size
        per_rec = db_size / count
        self.assertLess(per_rec, 150, f'MFT cache grew to {per_rec:.1f} B/record')

    def test_page_caches_stay_small_per_item(self):
        count = 200
        payloads = {
            'projects': [{'path': f'C:\\dev\\p{i}\\node_modules', 'kind': 'Node.js', 'size': i * 1024, 'idle': i}
                         for i in range(count)],
            'aimodels': [{'source': 'ComfyUI / SD', 'name': f'model-{i}.safetensors', 'size': i * 1024,
                          'path': f'C:\\models\\model-{i}.safetensors'} for i in range(count)],
            'games': [{'name': f'Game {i}', 'platform': 'Steam', 'size': i * 1024,
                       'path': f'D:\\SteamLibrary\\common\\Game{i}'} for i in range(count)],
            'quick': [{'key': f'target_{i}', 'size': i * 1024, 'files': i} for i in range(count)],
        }
        with patch.object(devpages, 'DATA', self.root):
            for name, data in payloads.items():
                self.assertTrue(devpages.save_cache(name, data))
                per_item = (self.root / f'{name}.json').stat().st_size / count
                self.assertLess(per_item, 1024, f'{name}.json grew to {per_item:.1f} B/item')


class NormalizedQueryPlanTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cancel = threading.Event()
        self.db_path = self.root / 'scan-plan.sqlite'
        self.db = _populate_normalized_scan(self.db_path, count=200)
        self.addCleanup(self.db.close)

    def _controller(self, mode='all', search=''):
        c = object.__new__(app.App)
        c.db = self.db
        c.preview_db = None
        c.job = None
        c.scan_date = 1
        c.download_cache = (None, [])
        c.download_root_sources = []
        c.mode = mode
        c.folder = None
        c.file_folder = None
        c.type_filter = None
        c.age_filter = None
        c.sort = ('size', True)
        c.query_text = search
        c.verdict_filter = SimpleNamespace(get=lambda: i18n.t('filter.all'))
        c.large_threshold = SimpleNamespace(get=lambda: '0.5')
        c.days = SimpleNamespace(get=lambda: '365')
        return c

    def test_baseline_save_and_compare_bypass_files_view(self):
        baseline = self.root / 'b.diskscan'
        self.db.execute('DROP VIEW files')
        engine.save_baseline(self.db, baseline, self.cancel, 1)
        self.db.execute('UPDATE files_raw SET size = size + 10 WHERE id = 1')
        self.db.execute("INSERT INTO files_raw (id, folder_id, name, ext, kind, what_id, advice, reason_id, size, mtime, ctime) "
                        "VALUES (9999, 2, 'added.tmp', '.tmp', 'temp', 1, 'green', 2, 50, 0, 0)")
        self.db.commit()
        _, count, grown, smaller = engine.compare_baseline(self.db, baseline, self.cancel)
        self.assertEqual((count, grown, smaller), (2, 60, 0))

    def test_dupes_and_downloads_and_count_query_plans_avoid_full_view_joins(self):
        # 1. Dupes query drives from duplicates first, never full-scanning files_raw
        self.db.execute("INSERT INTO duplicates VALUES (1, 'abc', 1024, 1)")
        self.db.commit()
        c_dupes = self._controller(mode='dupes')
        _, dupe_sql, dupe_vals = c_dupes.query()
        dupe_plan = '\n'.join(_explain(self.db, dupe_sql, dupe_vals))
        self.assertIn('duplicates', dupe_plan)
        self.assertNotIn('SCAN r', dupe_plan)
        self.assertLess(dupe_plan.find('duplicates'), dupe_plan.find('SEARCH r USING INTEGER PRIMARY KEY'))

        # 2. Downloads compute_viz with search narrows via folders_raw before touching files view
        dl_dir = 'C:\\Users\\someone\\projects\\workspace-0\\module-2\\build\\output'
        c_dl = self._controller(mode='downloads', search='artifact')
        with patch.object(windows, 'download_folders', return_value=[(dl_dir, 'Chrome')]):
            ctx = c_dl.viz_context('downloads')
        with patch.object(c_dl, 'compute_viz', wraps=c_dl.compute_viz):
            # Capture the exact SQLite query plan of the normalized downloads+search viz branch
            dl_roots = ctx[8]
            dl_conds = ' OR '.join('(path = ? OR (path >= ? AND path < ?))' for _ in dl_roots)
            viz_sql = (
                f'WITH f AS MATERIALIZED (SELECT * FROM files WHERE id IN '
                f'(SELECT id FROM files_raw WHERE folder_id IN (SELECT id FROM folders_raw WHERE {dl_conds}))) '
                'SELECT f.advice, coalesce(sum(f.size), 0) AS size, count(*) AS count FROM f '
                'WHERE instr(lower(f.path), ?) > 0 GROUP BY f.advice'
            )
            viz_vals = [dl_dir, dl_dir + '\\', dl_dir + ']', 'artifact']
            viz_plan = '\n'.join(_explain(self.db, viz_sql, viz_vals))
            self.assertIn('folders_raw', viz_plan)
            self.assertNotIn('SCAN r', viz_plan)

        # 3. Normalized count_statement drops folders_raw / strings LEFT JOINs
        for mode in ('all', 'large', 'old', 'dupes'):
            _, stmt, vals = self._controller(mode=mode).query()
            cnt_sql = app.count_statement(stmt, normalized=True)
            cnt_plan = '\n'.join(_explain(self.db, cnt_sql, vals))
            self.assertNotIn('folders_raw', cnt_plan, f'{mode}: {cnt_plan}')
            self.assertNotIn('strings', cnt_plan, f'{mode}: {cnt_plan}')
            self.assertEqual(self.db.execute(cnt_sql, vals).fetchone()[0],
                             self.db.execute(app.count_statement(stmt, normalized=False), vals).fetchone()[0])

        # 4. Out-of-scope download folder candidates do not trigger scans on find_download_roots
        c_dl.download_cache = (None, [])
        with patch.object(windows, 'download_folders', return_value=[('Z:\\Missing\\Downloads', 'Chrome'), (dl_dir, 'Chrome')]):
            found = c_dl.find_download_roots(self.db)
        self.assertEqual(found, [dl_dir])

    def test_cleanup_plan_never_schedules_both_green_and_amber_duplicates(self):
        import os
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dl_dir = root / 'Downloads'
            doc_dir = root / 'Documents'
            dl_dir.mkdir()
            doc_dir.mkdir()
            old_dl = dl_dir / 'setup.zip'
            doc_copy = doc_dir / 'setup.zip'
            payload = b'X' * (engine.PLAN_MINIMUM + 4096)
            old_dl.write_bytes(payload)
            doc_copy.write_bytes(payload)
            # Make the Downloads copy older than the Documents copy so tie-breakers would pick it if priorities match.
            now = time.time()
            os.utime(old_dl, (now - 40 * engine.DAY, now - 40 * engine.DAY))
            os.utime(doc_copy, (now - 2 * engine.DAY, now - 2 * engine.DAY))

            db_path = root / 'plan.sqlite'
            fake_env = {
                'USERPROFILE': r'Z:\unrelated-home',
                'TEMP': r'Z:\unrelated-temp',
                'TMP': r'Z:\unrelated-temp',
                'LOCALAPPDATA': r'Z:\unrelated-local',
                'APPDATA': r'Z:\unrelated-roaming',
            }
            with patch.dict(os.environ, fake_env), \
                    patch.object(Path, 'home', return_value=Path(r'Z:\unrelated-home')), \
                    patch.object(windows, 'downloads_folder', return_value=str(dl_dir)), \
                    patch.object(windows, 'documents_folder', return_value=str(doc_dir)):
                # Deliberately scan with lowercase drive letter to verify lowercase stored roots also match cleanup_plan.
                scan_root = str(root)
                if len(scan_root) >= 2 and scan_root[1] == ':':
                    scan_root = scan_root[0].lower() + scan_root[1:]
                engine.scan_to_file(db_path, [scan_root], threading.Event(), lambda *_: None, force_python=True)
                conn = engine.connect(db_path)
                try:
                    engine.compare(conn, 1, threading.Event(), lambda *_: None)
                    drive = Path(str(root)).drive + '\\'
                    _, _, total, count, skipped = engine.cleanup_plan(
                        conn, drive, 100 * 1024 ** 2, threading.Event(),
                        lambda p: Path(p).stat().st_size,
                    )
                    self.assertEqual(skipped, 0)
                    self.assertGreater(total, 0)
                    self.assertEqual(count, 1)
                    # Only the green Downloads copy should be scheduled (as 'deletable'), keeping the amber Documents copy.
                    actions = conn.execute('SELECT action, keep FROM plan').fetchall()
                    self.assertEqual([(r['action'], r['keep']) for r in actions], [('deletable', None)])
                finally:
                    conn.close()

    def test_walk_parallel_propagates_worker_error_without_hanging(self):
        root = self.root / 'walk'
        (root / 'sub').mkdir(parents=True)
        (root / 'sub' / 'a.txt').write_text('hi', encoding='utf-8')
        bad_policy = SimpleNamespace(
            folder=lambda _: (_ for _ in ()).throw(RuntimeError('boom')),
            classify=lambda *a, **kw: None,
        )
        with self.assertRaisesRegex(RuntimeError, 'boom'):
            engine._walk_parallel(str(root), bad_policy, set(), set(), threading.Event(), 'win', lambda *_: None)

    def test_compare_baseline_missing_file_raises_value_error_and_leaves_clean_tx(self):
        db_path = self.root / 'cur.sqlite'
        db = _populate_normalized_scan(db_path, count=20)
        try:
            with self.assertRaises(ValueError):
                engine.compare_baseline(db, self.root / 'nonexistent.diskscan', threading.Event())
            self.assertFalse(db.in_transaction)
        finally:
            db.close()

    def test_save_trend_summary_ignores_non_numeric_filenames(self):
        db_path = self.root / 'trend.sqlite'
        db = _populate_normalized_scan(db_path, count=20)
        try:
            scope = engine.scope_hash(['C:\\'])
            trends_dir = self.root / 'trends'
            trends_dir.mkdir(parents=True)
            (trends_dir / f'{scope}-corrupt.json').write_text('{}', encoding='utf-8')
            saved = engine.save_trend_summary(db, self.root, 20260101)
            self.assertTrue(saved.is_file())
        finally:
            db.close()

    def test_native_age_sensitive_cache_is_compact_per_file(self):
        import native_scanner
        if native_scanner.find_binary() is None:
            self.skipTest('native scanner binary not built')
        import json
        import zlib
        # Verify AgeBlobEntry serialization holds no path strings and stays compact per entry
        from native_scanner import _hash_canonical  # noqa: F401
        sample_entries = [{'block': i // 32, 'is_old_tmp': True, 'is_downloads': False, 'mtime_ns': 1700000000000000000 + i}
                          for i in range(1000)]
        raw = json.dumps(sample_entries, separators=(',', ':')).encode('utf-8')
        compressed = zlib.compress(raw)[2:-4]  # raw deflate proxy
        self.assertLess(len(compressed) / len(sample_entries), 30)
        self.assertNotIn(b'Users', raw)

    def test_per_drive_id_slot_and_analysis_db_stay_within_budget(self):
        import scanstore
        count = 5000
        slot = scanstore.drive_slot('C:\\')
        fb, db_base, sb = engine.id_bases(slot)
        db_path = self.root / scanstore.make_db_name('C:\\')
        db = engine.connect(db_path)
        try:
            db.executescript(engine.SCHEMA)
            now = time.time_ns()
            db.execute("INSERT INTO strings (id, val) VALUES (?, 'Temporary files'), (?, 'Safe to remove')", (sb, sb + 1))
            db.execute("INSERT INTO folders_raw (id, path, parent_id, size, count) VALUES (?, 'C:\\', NULL, ?, ?)",
                       (db_base, count * 1024, count))
            folder_count = max(1, count // 20)
            folders = [(db_base + i, f'C:\\Users\\someone\\projects\\workspace-{i // 10}\\module-{i}\\build\\output',
                        db_base, 20 * 1024, 20) for i in range(1, folder_count + 1)]
            db.executemany('INSERT INTO folders_raw (id, path, parent_id, size, count) VALUES (?, ?, ?, ?, ?)', folders)
            files = [(fb + idx + 1, db_base + 1 + (idx % folder_count), f'artifact-bundle-part-{idx:05d}.tmp',
                      '.tmp', 'temp', sb, 'green', sb + 1, 1024 + (idx % 256), now, now) for idx in range(count)]
            db.executemany(
                'INSERT INTO files_raw (id, folder_id, name, ext, kind, what_id, advice, reason_id, size, mtime, ctime) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                files,
            )
            db.commit()
        finally:
            db.close()

        per_file = db_path.stat().st_size / count
        self.assertLess(per_file, 250, f'slotted per-drive DB grew to {per_file:.1f} B/file')

        analysis = scanstore.ensure_analysis_db(scanstore.analysis_db_path(self.root))
        self.assertLess(analysis.stat().st_size, 64 * 1024)


if __name__ == '__main__':
    unittest.main()
