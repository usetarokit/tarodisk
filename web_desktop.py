"""Local Vue shell. Tk owns the existing controller, dialogs and job queue in its own process."""
import json
import multiprocessing
import sys
import threading
import time
import tkinter as tk

import askai
import dashboard
import askai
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
                    health=self.health.snapshot(),
                    status=page.status.get() if self.refresh_page is page else '')

    def settings(self, page):
        app = self.app
        return dict(language=i18n.configured_locale(), languages=self.desktop.language_options(),
                    aiProvider=askai.default_provider(),
                    aiProviders=[[pid, label] for pid, label, _, _ in askai.PROVIDERS],
                    alwaysAdmin=i18n.read_settings().get('always_admin') is True,
                    minimizeToTray=i18n.read_settings().get(MINIMIZE_TO_TRAY) is True,
                    auto=page.auto_update.get(), fast=app.fast_scan.get(), keep=app.keep_scan_db.get(),
                    baseline=app.auto_baseline.get(), storage=page.storage_var.get(),
                    values=[app.large_threshold.get(), app.threshold.get(), app.days.get()],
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
        return dict(mode=mode, data=data, busy=app.busy_anywhere(), job=app.job,
                    measuring=(self.measuring.status.get() or t('label.calculating')) if self.measuring else None,
                    readingHealth=mode == 'dashboard' and data['health']['busy'],
                    status=app.status.get(), locale=i18n.active_locale(), version=self.desktop.VERSION,
                    admin=app.is_admin, update=self.update(), checking=app.update_checking,
                    aiProvider=askai.default_provider(),
                    theme=i18n.read_settings().get('appearance', 'system') if mode == 'settings' else None)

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
        elif name == 'minimizeToTray' and isinstance(value, bool):
            i18n.update_settings(**{MINIMIZE_TO_TRAY: value})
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
        else:
            raise ValueError(name)

    def action(self, name, args):
        import web_explorer
        import web_management
        app = self.app
        mode = app.active_page
        if name == 'navigate' and args.get('mode') in self.desktop.PAGE_KEYS | set(self.desktop.modes()):
            self.home_key = None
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
        # The native dialog owns input even though WebView2 runs in another process.
        dialog = self.app.root.grab_current()
        if dialog is not None and name not in ('snapshot', 'bootstrap'):
            dialog.winfo_toplevel().lift()
            return {}
        if name == 'close':
            self.app.close()
            return {'closing': bool(self.app.closing)}
        if self.app.closing:
            return {}
        result = self.action(name, args)
        state = self.snapshot()
        # Skip IPC serialization and Vue updates when no field on screen changed.
        if name == 'snapshot' and state == self.last_state:
            return {}
        self.last_state = state
        response = dict(state=state, result=result)
        if self.catalog != i18n.active_locale() or name == 'bootstrap':
            self.catalog = i18n.active_locale()
            response['catalog'] = i18n._load_json(self.catalog)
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


def _configure_frameless_native(native):
    if sys.platform != 'win32' or native is None:
        return
    try:
        import ctypes
        hwnd = int(native.Handle.ToInt64())
        # Windows 11 rounded corners (DWMWA_WINDOW_CORNER_PREFERENCE = 33, DWMWCP_ROUND = 2).
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(ctypes.c_int(2)), 4)
    except Exception:
        pass
    try:
        from System.Windows.Forms import Screen
        native.MaximizedBounds = Screen.FromControl(native).WorkingArea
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


MINIMIZE_TO_TRAY = 'minimize_to_tray'


class TrayMinimizer:
    """With the minimize_to_tray setting on, a minimized window leaves the taskbar and waits as
    an icon in the notification area; clicking the icon brings it back. Closing still quits.

    Memory is the same either way: the page is suspended on minimize in both cases.
    The icon lives on the window's own WinForms thread, so no extra process or thread is needed.
    """

    def __init__(self, window, api, icon_path):
        self.window = window
        self.api = api
        self.icon_path = icon_path
        self.icon = None
        self.hidden = False
        self.was_maximized = False
        self.told = False

    @staticmethod
    def enabled():
        return i18n.read_settings().get(MINIMIZE_TO_TRAY) is True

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
        if not self.enabled():
            return
        self.was_maximized = self.api._maximized

        def step():
            native = self.window.native
            try:
                if self.icon is not None:
                    self.icon.Dispose()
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
        native.Show()
        native.WindowState = FormWindowState.Maximized if self.was_maximized else FormWindowState.Normal
        native.Activate()
        self.hidden = False
        if self.icon is not None:
            self.icon.Visible = False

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
        threading.Thread(target=self.api.window_close, name='tray-exit', daemon=True).start()

    def dispose(self):
        icon, self.icon = self.icon, None
        if icon is None:
            return
        try:
            icon.Visible = False
            icon.Dispose()
        except Exception:
            pass


class Bridge:
    def __init__(self, pipe):
        self._pipe = pipe
        self._lock = threading.Lock()
        self._closing = False
        self._window = None
        self._on_close = None
        self._maximized = False

    def _bind_window(self, window, on_close):
        self._window = window
        self._on_close = on_close

    def _set_maximized(self, value):
        self._maximized = bool(value)

    def request(self, name, args):
        with self._lock:
            if self._closing:
                return {}
            if sys.platform == 'win32' and name not in ('snapshot', 'bootstrap'):
                windows.allow_foreground()
            self._pipe.send_bytes(json.dumps([name, args]).encode())
            reply = json.loads(self._pipe.recv_bytes())
            if name == 'close':
                self._closing = reply.get('closing', False)
            return reply

    def window_drag(self, hit='caption'):
        if hit not in WINDOW_HIT_TESTS:
            raise ValueError(hit)
        window = self._window
        native = getattr(window, 'native', None) if window else None
        if native is None or sys.platform != 'win32':
            return False
        code = WINDOW_HIT_TESTS[hit]
        try:
            import ctypes
            from System import Action

            def _begin():
                hwnd = int(native.Handle.ToInt64())
                ctypes.windll.user32.ReleaseCapture()
                ctypes.windll.user32.SendMessageW(hwnd, 0x00A1, code, 0)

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
            from System.Windows.Forms import FormWindowState, Screen

            def _toggle():
                if native.WindowState == FormWindowState.Maximized:
                    native.WindowState = FormWindowState.Normal
                    self._maximized = False
                else:
                    native.MaximizedBounds = Screen.FromControl(native).WorkingArea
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
                from System.Windows.Forms import FormWindowState
                self._maximized = native.WindowState == FormWindowState.Maximized
            except Exception:
                pass
        return {'maximized': self._maximized}

    def window_close(self):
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


def run(page, scope, *, test_profile=None, version=''):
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
            api.request('close', {})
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

    tray = TrayMinimizer(window, api, i18n.resource_path('assets', 'disk-inspector.ico'))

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
