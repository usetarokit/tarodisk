"""Local Vue shell. Tk owns the existing controller, dialogs and job queue in its own process."""
import copy
import ctypes as ct
import ctypes.wintypes as wt
import functools
import json
import multiprocessing
import os
import sqlite3
import sys
import threading
import time
import tkinter as tk

import askai
import cleaners
import dashboard
import dashboard_data
import errorlog
import i18n
from i18n import t
import selfupdate
import updates
import windows

MANAGEMENT = {'quick', 'projects', 'ai', 'apps', 'games', 'history'}


class HealthReader:
    """One in-memory sample per launch. Only the dashboard can request a refresh."""
    def __init__(self):
        self.sample = None
        self.worker = None

    def _read(self):
        try:
            import disk_health
            disks = disk_health.collect()
        except Exception:
            # Missing storage providers must not interrupt scanning or Tk's event loop.
            disks = []
        self.sample = dict(disks=disks, timestamp=int(time.time()))

    def snapshot(self, refresh=False):
        if self.worker is None or (refresh and not self.worker.is_alive()):
            self.worker = threading.Thread(target=self._read, name='disk-health', daemon=True)
            self.worker.start()
        busy = self.worker.is_alive()
        return dict(self.sample or {'disks': [], 'timestamp': None}, busy=busy)


class WebDialogs:
    """Questions, reports and notices, drawn by the Vue window.

    The Tk root is invisible, so a Tk window would open behind the app and hold every click
    until someone found it. These stack instead: the newest is on screen, and closing it shows the one below.
    Kinds: confirm, report, info, error, choose (a tick list), guide (tabs) and folders (path lists).
    """
    LINES = 300  # a long list stays readable and the snapshot stays small

    def __init__(self):
        self.queue = []
        self.last_id = 0

    def _push(self, dialog, then=None, on_no=None, extras=None):
        self.last_id += 1
        self.queue.append(dict(dialog=dict(dialog, id=self.last_id), then=then, on_no=on_no, extras=extras or {}))

    @classmethod
    def _lines(cls, lines):
        lines = [str(line) for line in lines]
        if len(lines) > cls.LINES:
            lines = [*lines[:cls.LINES], t('web.dialog_more_lines', count=len(lines) - cls.LINES)]
        return lines

    def ask(self, title, heading, lines, warning, action, then, cards=None):
        self._push(dict(kind='confirm', title=title, heading=heading, warning=warning, danger=True,
                        action=action, cards=cards or [], lines=[] if cards else self._lines(lines)), then)

    def question(self, title, message, action, then, on_no=None, alt=None):
        """Yes runs then(); Cancel, Esc or closing runs on_no(). alt: (label, callback) for a third answer."""
        self._push(dict(kind='confirm', title=title, heading=title, body=message, action=action,
                        alt=alt[0] if alt else '', lines=[]),
                   then, on_no, extras={'alt': alt[1]} if alt else None)

    def report(self, headline, summary, lines, errors):
        lines = list(lines)
        if errors:
            lines = [*lines, '', t('quick.report_examples'), *errors[:20]] if lines else list(errors[:20])
        self._push(dict(kind='report', title=t('quick.report_title'), heading=headline, summary=summary,
                        notDone=t('cleanup.report_not_done', count=len(errors)) if errors else '',
                        lines=self._lines(lines)))

    def info(self, title, message, error=False, lines=()):
        self._push(dict(kind='error' if error else 'info', title=title, heading=title, body=message,
                        lines=self._lines(lines)))

    def choose(self, title, heading, note, items, action_key, cancel, then, extras=None):
        """A tick list. items: dicts with text, detail, size and checked. then(picked indexes) on yes.
        action_key is translated in the window with the ticked count and size."""
        self._push(dict(kind='choose', title=title, heading=heading, warning=note, actionKey=action_key,
                        cancel=cancel, items=list(items)[:self.LINES], lines=[]), then, extras=extras)

    def guide(self, title, heading, subtitle, sections, selected, buttons, extras):
        """Tabs of text with buttons that keep the guide open. buttons: (key, label) pairs."""
        self._push(dict(kind='guide', title=title, heading=heading, body=subtitle, sections=list(sections),
                        selected=selected, buttons=[dict(key=key, label=label) for key, label in buttons],
                        lines=[]), extras=extras)

    def folders(self, title, groups, buttons, action, then, extras):
        """Editable folder lists. groups: dicts with key, title, subtitle and paths, changed by extras."""
        self._push(dict(kind='folders', title=title, heading=title, groups=list(groups), action=action,
                        buttons=[dict(key=key, label=label) for key, label in buttons], lines=[]),
                   then, extras=extras)

    def current(self):
        # A copy: extras change the dialog in place, and the bridge compares snapshots.
        return copy.deepcopy(self.queue[-1]['dialog']) if self.queue else None

    def _top(self, dialog_id):
        return self.queue[-1] if self.queue and self.queue[-1]['dialog']['id'] == dialog_id else None

    def answer(self, dialog_id, ok, value=None):
        """Close the dialog on screen. Yes runs what it asked about; a tick list also gets the ticked rows."""
        entry = self._top(dialog_id)
        if entry is None:
            return
        dialog = entry['dialog']
        if ok and dialog['kind'] == 'choose':
            if (not isinstance(value, list) or len(value) != len(set(value))
                    or any(type(index) is not int or not 0 <= index < len(dialog['items']) for index in value)):
                return
            self.queue.remove(entry)
            if value and entry['then'] is not None:
                entry['then'](sorted(value))
            return
        if ok and dialog['kind'] == 'folders' and entry['then'] is not None:
            if entry['then'](dialog) is False:  # not ready yet: the callback said why
                return
            self.queue.remove(entry)
            return
        self.queue.remove(entry)
        callback = entry['then'] if ok else entry['on_no']
        if ok and value == 'alt' and 'alt' in entry['extras']:
            callback = entry['extras']['alt']
        if callback is not None:
            callback()

    def extra(self, dialog_id, key, value=None):
        """A button inside the dialog that keeps it open, such as Open folder."""
        entry = self._top(dialog_id)
        callback = entry['extras'].get(key) if entry is not None and isinstance(key, str) else None
        if callback is not None:
            callback(entry['dialog'], value)


class Controller:
    def __init__(self, app, desktop, *, first_run=False):
        self.app = app
        self.desktop = desktop
        self.catalog = None
        self.cached_home = None
        self.home_key = None
        self.last_state = None
        self.first_run = first_run
        self.measuring = None
        self.refresh_page = None
        self.health = HealthReader()
        self.dialogs = WebDialogs()
        self.assistant = None
        self.show_until = None

    def can_scan(self):
        app = self.app
        if not app.busy_anywhere():
            return True
        return (self.measuring is not None and not app.job and not app.cleanup_active
                and not any(p.busy for p in app.pages.values() if p is not self.measuring))

    def start_first_run(self):
        self.first_run = False
        app = self.app
        if (app.active_page == 'dashboard' and not app.busy_anywhere() and not app.scan_date
                and not any((app.index_directory / f'{key}.json').exists()
                            for key in dashboard_data.CACHE_NAMES)):
            # QuickClean starts its read-only measurement when constructed without a cache.
            self.measuring = app.page_for('quick')

    def home(self, page):
        app = self.app
        key = (app.scan_date, app.count, page.refresh_step, app.busy_anywhere(),
               i18n.active_locale(), time.monotonic() // 30)
        if self.home_key != key:
            days = page.stale_days()
            summary = dashboard_data.summarize(app.index_directory, days)
            drives = page.drives()
            for drive in drives:
                drive['label'] = app.volume_labels.get(drive['root'], '')
            scan = page.scan_state()
            duplicates = app.dupe_summary[2] if scan and app.dupe_summary else None
            tips = dashboard_data.suggestions(summary, drives, scan, duplicates)
            page.load_trend()
            trend = page.trend_result or {}
            self.cached_home = dict(
                summary=summary, drives=drives, scan=scan, duplicates=duplicates,
                tips=[dict(page=target, text=dashboard.suggestion_text(code, values))
                      for code, target, values in tips],
                trend=[[date // 1000000, size] for date, size in trend.get('points', [])[-24:]],
                growth=trend.get('growth', []), days=days,
                freshness={k: page.freshness(v)[0] for k, v in summary.items() if v and k != 'cleanup'},
            )
            self.home_key = key
        return dict(self.cached_home, refreshing=bool(page.refresh_step), canScan=self.can_scan(),
                    fast=bool(app.fast_scan.get()),
                    health=self.health.snapshot(),
                    status=page.status.get() if self.refresh_page is page else '')

    def settings(self, page):
        app = self.app
        if self.assistant is None:
            import web_assistant
            self.assistant = web_assistant.Assistant()
        return dict(language=i18n.configured_locale(), languages=self.desktop.language_options(),
                    aiProvider=askai.default_provider(),
                    aiProviders=[[pid, label] for pid, label, _, _ in askai.PROVIDERS],
                    alwaysAdmin=i18n.read_settings().get('always_admin') is True,
                    tray=TrayMinimizer.enabled(),
                    auto=page.auto_update.get(), fast=app.fast_scan.get(), keep=app.keep_scan_db.get(),
                    baseline=app.auto_baseline.get(), toBin=cleaners.to_bin_setting(), storage=page.storage_var.get(),
                    values=[app.large_threshold.get(), app.threshold.get(), app.days.get()],
                    assistant=self.assistant.snapshot(),
                    feedback=page.defaults_feedback.get(), storage_feedback=page.storage_feedback.get())

    def update(self):
        app = self.app
        info, download = app.update_info, app.update_download
        if not info:
            return dict(message=app.update_note, buttons=['dismiss']) if app.update_note else None
        if download is None:
            buttons = ['install' if selfupdate.install_scope() else 'download', 'skip', 'dismiss']
            message = t('update.banner', latest=info['latest'], current=self.desktop.VERSION)
        elif download['file']:
            buttons = ['install_ready']
            message = t('update.ready', latest=info['latest'])
        else:
            buttons = ['cancel']
            message = app.update_progress_text()
        return dict(message=message, buttons=buttons, notes=info.get('notes'))

    def snapshot(self):
        import web_explorer
        import web_management
        app = self.app
        mode = app.active_page
        if self.measuring and not self.measuring.busy and self.measuring.events.empty():
            self.measuring = None
            self.home_key = None
        if mode == 'dashboard':
            data = self.home(app.pages[mode])
        elif mode == 'settings':
            data = self.settings(app.pages[mode])
        elif mode == 'about':
            data = dict(directory=str(app.index_directory))
        elif mode in MANAGEMENT:
            data = web_management.snapshot(app)
        else:
            data = web_explorer.snapshot(app)
        return dict(mode=mode, data=data, busy=app.busy_anywhere(), job=app.job, cleaning=self.cleaning(),
                    measuring=(self.measuring.status.get() or t('label.calculating')) if self.measuring else None,
                    readingHealth=mode == 'dashboard' and data['health']['busy'],
                    status=app.status.get(), locale=i18n.active_locale(), version=self.desktop.VERSION,
                    admin=app.is_admin, update=self.update(), checking=app.update_checking,
                    aiProvider=askai.default_provider(),
                    aiProviders=[[pid, label, prefill] for pid, label, _, prefill in askai.PROVIDERS],
                    dialog=self.dialogs.current(),
                    theme=i18n.read_settings().get('appearance', 'system') if mode == 'settings' else None)

    def cleaning(self):
        """What a running cleanup is doing, for a banner every page shows: the button may be far down the page."""
        app = self.app
        if not app.cleanup_active:
            return None
        page = next((page for page in app.pages.values() if page.busy and page.cleanup_running), None)
        text = ' · '.join(part for part in (page.status.get(), page.timer.get()) if part) if page else app.status.get()
        return text or t('label.loading')

    def configure(self, name, args):
        app = self.app
        page = app.pages['settings']
        value = args.get('value')
        toggles = {'fast': (app.fast_scan, app.toggle_fast_scan),
                   'keep': (app.keep_scan_db, page.on_toggle_keep_db),
                   'baseline': (app.auto_baseline, app.toggle_auto_baseline)}
        if name in toggles and isinstance(value, bool):
            var, handler = toggles[name]
            var.set(value)
            handler()
        elif name == 'language' and value in dict(self.desktop.language_options()):
            app.language_var.set(dict(self.desktop.language_options())[value])
            app.change_language()
        elif name == 'auto' and isinstance(value, bool):
            updates.set_enabled(value)
            page.auto_update.set(value)
        elif name == 'alwaysAdmin' and isinstance(value, bool):
            i18n.update_settings(always_admin=value)
        elif name == 'toBin' and isinstance(value, bool):
            i18n.update_settings(cache_to_bin=value)
        elif name == 'tray' and isinstance(value, bool):
            i18n.update_settings(**{TO_TRAY: value})
        elif name == 'aiProvider' and isinstance(value, str) and value in askai.PROVIDER_IDS:
            askai.set_default_provider(value)
        elif name == 'theme' and value in ('system', 'light', 'dark'):
            i18n.update_settings(appearance=value)
        elif name == 'delete':
            page.delete_sql()
        elif name == 'reset':
            page.reset_defaults()
        elif name == 'save' and isinstance(value, list) and len(value) == 3:
            variables = (app.large_threshold, app.threshold, app.days)
            old = [var.get() for var in variables]
            for var, val in zip(variables, value):
                var.set(str(val))
            page.defaults_feedback.set('')
            page.save_defaults()
            if not page.defaults_feedback.get():
                for var, val in zip(variables, old):
                    var.set(val)
        elif not (self.assistant and self.assistant.configure(app, name, value)):
            raise ValueError(name)

    def show_requested(self):
        """Open the folder an AI program asked for: in Space Overview, or in Explorer when the scan lacks it."""
        import mcp_helper
        app = self.app
        try:
            wanted = json.loads(mcp_helper.SHOW.read_text(encoding='utf-8'))
            path, age = str(wanted['path']), time.time() - float(wanted['time'])
        except (OSError, ValueError, KeyError, TypeError):
            return
        if self.show_until is None:
            self.show_until = time.monotonic() + 20  # a fresh start needs a moment to load the last scan
        loading = app.busy_anywhere() or (app.db is None and (app.index_directory / 'last-scan.json').is_file())
        if loading and age < 120 and time.monotonic() < self.show_until:
            return
        self.show_until = None
        mcp_helper.SHOW.unlink(missing_ok=True)
        if age >= 120 or not os.path.isdir(path):
            return
        if hasattr(app, 'check_external_scan'):
            app.check_external_scan()
        try:
            row = None if loading or app.db is None else app.db.execute(
                'SELECT path FROM folders WHERE path = ? COLLATE NOCASE', (path,)).fetchone()
        except sqlite3.Error:
            row = None
        if row:
            app.browse_folder(row[0])
        else:
            windows.reveal(path, directory=True)

    def action(self, name, args):
        import web_explorer
        import web_management
        app = self.app
        mode = app.active_page
        if name == 'dialog.answer':
            if type(args.get('id')) is int and type(args.get('ok')) is bool:
                self.dialogs.answer(args['id'], args['ok'], args.get('value'))
        elif name == 'dialog.extra':
            if type(args.get('id')) is int:
                self.dialogs.extra(args['id'], args.get('key'), args.get('value'))
        elif name == 'navigate' and args.get('mode') in self.desktop.PAGE_KEYS | set(self.desktop.modes()):
            self.home_key = None
            if hasattr(app, 'check_external_scan'):
                app.check_external_scan()
            app.show(args['mode'])
        elif name in ('drive', 'scope') and args.get('root') in dict(app.drive_list) and self.can_scan():
            app.scope.set(args['root'])
            app.show('overview')
            if name == 'drive':
                app.start_scan()
        elif name == 'scan_all' and app.drive_list and self.can_scan():
            app.scope.set(self.desktop.scope_all())
            app.show('overview')
            app.start_scan()
        elif name == 'bootstrap' and self.first_run:
            self.start_first_run()
        elif name == 'stop_measure' and self.measuring:
            self.measuring.cancel.set()
        elif name == 'health' and mode == 'dashboard':
            self.health.snapshot(refresh=True)
        elif name == 'refresh' and mode == 'dashboard':
            self.refresh_page = app.pages[mode]
            self.refresh_page.start_refresh()
        elif name == 'stop_refresh' and mode == 'dashboard':
            app.pages[mode].stop_refresh()
        elif name == 'stop' and app.job:
            app.stop()
        elif name == 'admin':
            app.relaunch_as_admin()
        elif name == 'check':
            app.check_updates(manual=True)
        elif name == 'website':
            app.open_url(self.desktop.TAROKIT_URL)
        elif name == 'support':
            app.open_url(self.desktop.KOFI_URL)
        elif name == 'data_folder':
            app.shell(str(app.index_directory))
        elif name == 'storage':
            app.shell('ms-settings:storagesense')
        elif name == 'recycle':
            app.shell('shell:RecycleBinFolder')
        elif name.startswith('update.') and self.update() and name[7:] in self.update()['buttons']:
            if name == 'update.install':
                app.start_update()
            elif name == 'update.install_ready':
                app.install_update()
            elif name == 'update.cancel':
                app.update_download['cancel'].set()
            elif name == 'update.download':
                app.open_url(app.update_info['url'])
            else:
                app.dismiss_update(skip_version=name == 'update.skip')
        elif name.startswith('settings.') and mode == 'settings':
            self.configure(name[9:], args)
        elif name.startswith('management.') and mode in MANAGEMENT:
            return web_management.action(app, name[11:], args)
        elif name.startswith('explorer.') and mode not in self.desktop.PAGE_KEYS:
            return web_explorer.action(app, name[9:], args)
        elif name not in ('bootstrap', 'snapshot'):
            raise ValueError(name)

    def request(self, name, args):
        if not isinstance(name, str):
            raise ValueError(name)
        args = args if isinstance(args, dict) else {}
        # The native dialog owns input even though WebView2 runs in another process.
        dialog = self.app.root.grab_current()
        if dialog is not None and name not in ('snapshot', 'bootstrap'):
            dialog.winfo_toplevel().lift()
            return {}
        if name == 'close':
            self.app.close()
            return {'closing': bool(self.app.closing)}
        if self.app.closing:
            return {'closing': True}
        result = self.action(name, args)
        if self.app.closing:
            return {'closing': True}
        if name == 'snapshot':
            self.show_requested()
        state = self.snapshot()
        # Skip IPC serialization and Vue updates when no field on screen changed.
        if name == 'snapshot' and state == self.last_state:
            return {}
        self.last_state = state
        response = dict(state=state, result=result)
        if self.catalog != i18n.active_locale() or name == 'bootstrap':
            self.catalog = i18n.active_locale()
            response['catalog'] = {**i18n._fallback_catalog, **i18n._load_json(self.catalog)}
            response['appearance'] = i18n.read_settings().get('appearance', 'system')
        return response


def _controller(pipe, page, scope, first_run):
    import app as desktop
    windows.enable_dpi_awareness()
    root = tk.Tk()
    root.withdraw()
    root.tk.call('tk', 'scaling', windows.system_dpi() / 72)
    desktop.DATA_DIR.mkdir(parents=True, exist_ok=True)
    errorlog.install(desktop.DATA_DIR, root, desktop.VERSION)
    app = desktop.App(root, desktop.DATA_DIR, start_page=page, start_scope=scope)
    controller = Controller(app, desktop, first_run=first_run)
    import devpages
    devpages.web_dialogs = controller.dialogs  # cleanup questions and reports open in the Vue window
    # Native confirmation windows use a transient owner. It must stay mapped.
    root.attributes('-toolwindow', True, '-alpha', 0.0)
    root.deiconify()
    root.lower()
    app.settle()

    def dispatch():
        try:
            if pipe.poll():
                name, args = json.loads(pipe.recv_bytes())
                try:
                    payload = json.dumps(controller.request(name, args), allow_nan=False)
                except Exception:
                    try:
                        if not root.winfo_exists():
                            return
                    except tk.TclError:
                        return
                    errorlog.record(*sys.exc_info())
                    payload = json.dumps(dict(error=t('label.load_failed')))
                pipe.send_bytes(payload.encode())
        except (EOFError, OSError):
            app.close()
            return
        root.after(25, dispatch)

    root.after(10, dispatch)
    try:
        root.mainloop()
    finally:
        pipe.close()


WINDOW_HIT_TESTS = {
    'caption': 2,
    'left': 10,
    'right': 11,
    'top': 12,
    'top-left': 13,
    'top-right': 14,
    'bottom': 15,
    'bottom-left': 16,
    'bottom-right': 17,
}


@functools.lru_cache(maxsize=1)
def _win32_user():
    lib = ct.WinDLL('user32', use_last_error=True)
    lib.SetForegroundWindow.argtypes = [wt.HWND]
    lib.SetForegroundWindow.restype = wt.BOOL
    lib.ReleaseCapture.argtypes = []
    lib.ReleaseCapture.restype = wt.BOOL
    lib.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    lib.SendMessageW.restype = wt.LPARAM
    return lib


@functools.lru_cache(maxsize=1)
def _win32_dwm():
    lib = ct.WinDLL('dwmapi')
    lib.DwmSetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, ct.c_void_p, wt.DWORD]
    lib.DwmSetWindowAttribute.restype = wt.HRESULT
    return lib


def maximized_rect(work, bounds):
    """The MaximizedBounds for a monitor, as (x, y, width, height).

    Windows reads it as an offset from the top-left of the monitor the window maximizes on,
    not as screen coordinates. Passing a second monitor's WorkingArea unchanged adds that
    monitor's offset twice, and the maximized window lands off every screen.
    """
    return work[0] - bounds[0], work[1] - bounds[1], work[2], work[3]


def _fit_maximized_bounds(native):
    """Make a frameless window maximize to the work area of the monitor it is on now."""
    from System.Drawing import Rectangle
    from System.Windows.Forms import Screen
    screen = Screen.FromControl(native)
    work, bounds = screen.WorkingArea, screen.Bounds
    native.MaximizedBounds = Rectangle(*maximized_rect((work.X, work.Y, work.Width, work.Height),
                                                       (bounds.X, bounds.Y, bounds.Width, bounds.Height)))


def _configure_frameless_native(native):
    if sys.platform != 'win32' or native is None:
        return
    try:
        hwnd = wt.HWND(int(native.Handle.ToInt64()))
        # Windows 11 rounded corners (DWMWA_WINDOW_CORNER_PREFERENCE = 33, DWMWCP_ROUND = 2).
        _win32_dwm().DwmSetWindowAttribute(hwnd, 33, ct.byref(ct.c_int(2)), 4)
    except Exception:
        pass
    try:
        _fit_maximized_bounds(native)
    except Exception:
        pass

    def moved(*_):
        # Keep the bounds right for Win+Up, Snap and restoring from the tray after a move to another monitor.
        from System.Windows.Forms import FormWindowState
        if native.WindowState == FormWindowState.Normal:
            try:
                _fit_maximized_bounds(native)
            except Exception:
                pass

    try:
        native.LocationChanged += moved
    except Exception:
        pass


class RendererSuspender:
    """Suspend the page while the window is minimized, and resume it when the window comes back.

    This is Microsoft's documented way for an app to cut WebView2 memory while it is not seen:
    TrySuspendAsync pauses the page's scripts and timers (so the snapshot polling stops too)
    and lowers its memory target. It only works while the control is invisible, so the control
    is hidden first. Every step is best effort: a failure leaves the page running as before.
    """

    def __init__(self, window):
        self.window = window
        self.suspended = False

    def _on_ui_thread(self, step):
        native = getattr(self.window, 'native', None)
        if native is None or sys.platform != 'win32':
            return
        try:
            from System import Action
            native.BeginInvoke(Action(step))
        except Exception:
            pass

    def _view(self):
        native = getattr(self.window, 'native', None)
        view = getattr(native, 'webview', None) if native is not None else None
        core = getattr(view, 'CoreWebView2', None) if view is not None else None
        return view, core

    def suspend(self):
        def step():
            view, core = self._view()
            if core is None or self.suspended:
                return
            try:
                view.Visible = False
                core.TrySuspendAsync()
                self.suspended = True
            except Exception:
                try:
                    view.Visible = True
                except Exception:
                    pass
        self._on_ui_thread(step)

    def resume(self):
        def step():
            if not self.suspended:
                return
            self.suspended = False
            view, core = self._view()
            try:
                if core is not None:
                    core.Resume()
            except Exception:
                pass
            try:
                if view is not None:
                    view.Visible = True
            except Exception:
                pass
        self._on_ui_thread(step)


TO_TRAY = 'to_tray'  # on unless the user turned it off


class TrayMinimizer:
    """With the to_tray setting on (the default), minimizing the window or pressing its X button
    sends it to an icon in the notification area instead of the taskbar; clicking the icon brings
    it back, and the icon's Exit quits.

    Only the X button hides: Alt+F4, the taskbar's Close window, sign-out and the installer still
    close the app, so nothing ever has to fight Windows to end it.

    Memory is the same either way: the page is suspended on minimize in both cases.
    The icon lives on the window's own WinForms thread, so no extra process or thread is needed.
    """

    def __init__(self, window, api, icon_path, suspender=None):
        self.window = window
        self.api = api
        self.icon_path = icon_path
        self.suspender = suspender
        self.icon = None
        self.hidden = False
        self.was_maximized = False
        self.told = False

    @staticmethod
    def enabled():
        return i18n.read_settings().get(TO_TRAY) is not False

    def _on_ui_thread(self, step):
        native = getattr(self.window, 'native', None)
        if native is None or sys.platform != 'win32':
            return
        try:
            from System import Action
            native.BeginInvoke(Action(step))
        except Exception:
            pass

    def _build_icon(self):
        from System.Drawing import Icon
        from System.Windows.Forms import ContextMenuStrip, MouseButtons, NotifyIcon
        i18n.init()  # the language may have changed in the settings since the window opened
        icon = NotifyIcon()
        icon.Icon = Icon(str(self.icon_path))
        icon.Text = t('app.title')[:63]
        menu = ContextMenuStrip()
        menu.Items.Add(t('tray.open')).Click += lambda *_: self.restore()
        menu.Items.Add(t('tray.exit')).Click += lambda *_: self.exit()
        icon.ContextMenuStrip = menu

        def clicked(_, args):
            if args.Button == MouseButtons.Left:
                self.restore()
        icon.MouseClick += clicked
        return icon

    def on_minimized(self):
        if self.enabled():
            self._hide()

    def on_close_button(self):
        """Called for the window's X button. True when the window went to the tray instead."""
        if not self.enabled() or getattr(self.window, 'native', None) is None:
            return False
        self._hide()
        return True

    @staticmethod
    def _dispose_icon(icon):
        if icon is None:
            return
        menu = getattr(icon, 'ContextMenuStrip', None)
        try:
            icon.Visible = False
        except Exception:
            pass
        try:
            icon.Dispose()
        except Exception:
            pass
        if menu is not None:
            try:
                menu.Dispose()
            except Exception:
                pass

    def _hide(self):
        self.was_maximized = self.api._maximized
        if self.suspender is not None:
            self.suspender.suspend()

        def step():
            native = self.window.native
            try:
                old_icon, self.icon = self.icon, None
                self._dispose_icon(old_icon)
                self.icon = self._build_icon()
                self.icon.Visible = True
                native.Hide()
                self.hidden = True
                if not self.told:
                    from System.Windows.Forms import ToolTipIcon
                    self.icon.ShowBalloonTip(4000, t('app.title'), t('tray.still_running'), ToolTipIcon.Info)
                    self.told = True
            except Exception:
                errorlog.record(*sys.exc_info())
                self._show(native)
        self._on_ui_thread(step)

    def _show(self, native):
        from System.Windows.Forms import FormWindowState
        if self.suspender is not None:
            self.suspender.resume()
        native.Show()
        native.WindowState = FormWindowState.Maximized if self.was_maximized else FormWindowState.Normal
        native.Activate()
        self.hidden = False
        if self.icon is not None:
            self.icon.Visible = False

    def bring_to_front(self):
        """Show the window from the tray, the taskbar or behind other windows."""
        def step():
            native = self.window.native
            try:
                from System.Windows.Forms import FormWindowState
                if self.hidden:
                    self._show(native)
                elif native.WindowState == FormWindowState.Minimized:
                    native.WindowState = FormWindowState.Maximized if self.api._maximized else FormWindowState.Normal
                native.Activate()
                _win32_user().SetForegroundWindow(wt.HWND(int(native.Handle.ToInt64())))
            except Exception:
                errorlog.record(*sys.exc_info())
        self._on_ui_thread(step)

    def restore(self):
        def step():
            if not self.hidden:
                return
            try:
                self._show(self.window.native)
            except Exception:
                errorlog.record(*sys.exc_info())
        self._on_ui_thread(step)

    def exit(self):
        # Show the window first: closing may ask about running work in a dialog that belongs to it.
        self.restore()
        threading.Thread(target=self.api._quit, name='tray-exit', daemon=True).start()

    def dispose(self):
        icon, self.icon = self.icon, None
        self._dispose_icon(icon)


class Bridge:
    def __init__(self, pipe):
        self._pipe = pipe
        self._lock = threading.Lock()
        self._closing = False
        self._window = None
        self._on_close = None
        self._hide_on_close = None  # set by run(): the X button may hide to the tray instead
        self._maximized = False

    def _bind_window(self, window, on_close):
        self._window = window
        self._on_close = on_close

    def _set_maximized(self, value):
        self._maximized = bool(value)

    def request(self, name, args, timeout=None):
        acquired = self._lock.acquire() if timeout is None else self._lock.acquire(timeout=timeout)
        if not acquired:
            return {'busy': True}
        try:
            if self._closing:
                return {}
            if sys.platform == 'win32' and name not in ('snapshot', 'bootstrap'):
                windows.allow_foreground()
            self._pipe.send_bytes(json.dumps([name, args]).encode())
            reply = json.loads(self._pipe.recv_bytes())
            if name == 'close' or reply.get('closing'):
                self._closing = bool(reply.get('closing', False))
            return reply
        finally:
            self._lock.release()

    def window_drag(self, hit='caption'):
        if hit not in WINDOW_HIT_TESTS:
            raise ValueError(hit)
        window = self._window
        native = getattr(window, 'native', None) if window else None
        if native is None or sys.platform != 'win32':
            return False
        code = WINDOW_HIT_TESTS[hit]
        try:
            from System import Action

            def _begin():
                hwnd = wt.HWND(int(native.Handle.ToInt64()))
                user32 = _win32_user()
                user32.ReleaseCapture()
                user32.SendMessageW(hwnd, 0x00A1, code, 0)

            native.BeginInvoke(Action(_begin))
            return True
        except Exception:
            return False

    def window_minimize(self):
        if self._window is not None:
            self._window.minimize()

    def window_toggle_maximize(self):
        window = self._window
        native = getattr(window, 'native', None) if window else None
        if native is None or sys.platform != 'win32':
            return {'maximized': self._maximized}
        try:
            from System import Action
            from System.Windows.Forms import FormWindowState

            def _toggle():
                if native.WindowState == FormWindowState.Maximized:
                    native.WindowState = FormWindowState.Normal
                    self._maximized = False
                else:
                    _fit_maximized_bounds(native)
                    native.WindowState = FormWindowState.Maximized
                    self._maximized = True

            if native.InvokeRequired:
                native.Invoke(Action(_toggle))
            else:
                _toggle()
        except Exception:
            pass
        return {'maximized': self._maximized}

    def window_state(self):
        window = self._window
        native = getattr(window, 'native', None) if window else None
        if native is not None and sys.platform == 'win32':
            try:
                from System import Action
                from System.Windows.Forms import FormWindowState

                def _read():
                    self._maximized = native.WindowState == FormWindowState.Maximized

                if getattr(native, 'InvokeRequired', False):
                    native.Invoke(Action(_read))
                else:
                    _read()
            except Exception:
                pass
        return {'maximized': self._maximized}

    def window_close(self):
        """The X button. With the to_tray setting on (the default) the window hides in the notification area."""
        if self._hide_on_close is not None and self._hide_on_close():
            return False
        return self._quit()

    def _quit(self):
        if self._on_close is None:
            return True
        closed = bool(self._on_close())
        if closed and self._window is not None:
            self._window.destroy()
        return closed


def _windows_prefers_dark():
    if sys.platform != 'win32':
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize') as key:
            value, _ = winreg.QueryValueEx(key, 'AppsUseLightTheme')
            return value == 0
    except OSError:
        return False


def resolve_theme(appearance):
    if appearance == 'dark':
        return 'dark'
    if appearance == 'light':
        return 'light'
    return 'dark' if _windows_prefers_dark() else 'light'


def initial_background_color(appearance):
    return '#101922' if resolve_theme(appearance) == 'dark' else '#F3F6FA'


def boot_payload(*, version='', fast_splash=False):
    appearance = i18n.read_settings().get('appearance', 'system')
    if appearance not in ('system', 'light', 'dark'):
        appearance = 'system'
    return {
        'appearance': appearance,
        'resolvedTheme': resolve_theme(appearance),
        'locale': i18n.active_locale(),
        'version': version,
        'fastSplash': bool(fast_splash),
        'strings': {
            key: t(key) for key in (
                'app.brand_name',
                'app.tagline',
                'app.splash_starting',
                'app.startup_failed',
                'web.retry',
                'win.minimize',
                'win.maximize',
                'win.restore',
                'btn.close',
            )
        },
    }


def inject_boot_html(html, payload):
    data = json.dumps(payload, ensure_ascii=False)
    safe = data.replace('&', '\\u0026').replace('<', '\\u003c').replace('>', '\\u003e')
    tag = f'<script id="tarodisk-boot" type="application/json">{safe}</script>'
    marker = '</head>'
    if marker in html:
        return html.replace(marker, tag + marker, 1)
    return tag + html


def run(page, scope, *, test_profile=None, version='', instance=None):
    import webview
    from webview.errors import WebViewException
    index = i18n.resource_path('frontend', 'dist', 'index.html')
    payload = boot_payload(version=version, fast_splash=test_profile is not None)
    html = inject_boot_html(index.read_text(encoding='utf-8'), payload)
    context = multiprocessing.get_context('spawn')
    parent, child = context.Pipe()
    process = context.Process(target=_controller, args=(child, page, scope, test_profile is None))
    api = Bridge(parent)
    window = webview.create_window(t('app.title'), html=html, js_api=api, width=1360, height=900,
                                   min_size=(900, 620), frameless=True, easy_drag=False,
                                   background_color=initial_background_color(payload['appearance']))

    def close():
        if not process.is_alive():
            return True
        try:
            api.request('close', {}, timeout=1.5)
        except (EOFError, OSError):
            return True
        return False

    api._bind_window(window, close)

    rendered = threading.Event()

    def watch():
        if test_profile:
            try:
                for _ in range(100):
                    if not process.is_alive():
                        break
                    if window.evaluate_js("!!document.querySelector('nav .selected') && !!document.querySelector('.home .driveGrid')"):
                        rendered.set()
                        break
                    time.sleep(0.1)
            except Exception:
                errorlog.record(*sys.exc_info())
            finally:
                close()
        process.join()
        window.destroy()

    def _on_shown():
        native = getattr(window, 'native', None)
        if native is None:
            return
        try:
            from System import Action
            if getattr(native, 'InvokeRequired', False):
                native.BeginInvoke(Action(lambda: _configure_frameless_native(native)))
            else:
                _configure_frameless_native(native)
        except Exception:
            _configure_frameless_native(native)

    # The legacy MSHTML fallback cannot run this Vue bundle.
    window.events.initialized += lambda renderer: renderer == 'edgechromium'
    window.events.shown += _on_shown
    suspender = RendererSuspender(window)

    def _on_maximized():
        api._set_maximized(True)
        suspender.resume()  # a window minimized while maximized comes back maximized, not restored

    def _on_restored():
        api._set_maximized(False)
        suspender.resume()

    tray = TrayMinimizer(window, api, i18n.resource_path('assets', 'disk-inspector.ico'), suspender=suspender)
    api._hide_on_close = tray.on_close_button
    if instance is not None:
        instance.listen(tray.bring_to_front)  # another launch asked for this window

    def _on_minimized():
        suspender.suspend()
        tray.on_minimized()

    window.events.maximized += _on_maximized
    window.events.restored += _on_restored
    window.events.minimized += _on_minimized
    window.events.closed += tray.dispose  # never leave a dead icon behind in the notification area
    window.events.closing += close
    process.start()
    child.close()
    icon_path = i18n.resource_path('assets', 'disk-inspector.ico')
    try:
        webview.start(watch, gui='edgechromium', private_mode=True,
                      storage_path=str((test_profile or i18n.DATA_DIR) / 'webview'),
                      icon=str(icon_path) if icon_path.is_file() else None)
        if test_profile and not rendered.is_set():
            raise SystemExit(1)
        if webview.renderer != 'edgechromium':
            raise RuntimeError('WebView2 unavailable')
    except WebViewException as exc:
        raise RuntimeError(str(exc)) from exc
    finally:
        parent.close()
        process.join(timeout=5)
        if process.is_alive():
            process.terminate()
            process.join(timeout=2)
