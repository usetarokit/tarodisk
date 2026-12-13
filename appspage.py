"""Installed programs page: sizes, install dates and last use, with each program's own uninstaller."""

import os
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

import apps
import cleaners
import charts
import devpages
import games
import gametitles
import history
import windows
from devpages import (BG, INK, MUTED, OFF, ON, CleanupReport, Page, load_cache, pretty, save_cache,
                      show_cleanup_report, stamp, ui_font)
from i18n import t

WATCH_EVERY_MS = 3000  # how often a started uninstaller's registry entry is checked
WATCH_FOR_S = 15 * 60  # stop checking after this long; Refresh still finds the result


def day(value):
    return time.strftime('%Y-%m-%d', time.localtime(value)) if value else '—'


def size_text(app):
    if app.size_source == 'shared':
        return t('apps.size_shared')
    if not app.size:
        return '—'
    return f'≈ {pretty(app.size)}' if app.size_source == 'estimated' else pretty(app.size)


class InstalledApps(Page):
    def __init__(self, parent, app):
        self.COLUMNS = (
            ('#0', t('apps.col_name'), 300, 'w'),
            ('publisher', t('apps.col_publisher'), 170, 'w'),
            ('size', t('apps.col_size'), 100, 'e'),
            ('installed', t('apps.col_installed'), 100, 'e'),
            ('used', t('apps.col_used'), 100, 'e'),
            ('path', t('apps.col_path'), 360, 'w'),
        )
        super().__init__(parent, app, t('apps.title'), t('apps.subtitle'))
        self.found = {}
        self.sort = ('size', True)
        self.loaded = False
        self.admin = cleaners.is_admin()
        self.watching = {}  # registry key -> (program, deadline)

        self.find_button = ttk.Button(self.actions, text=t('apps.btn_rescan'), style='Primary.TButton', command=self.start)
        self.find_button.pack(side='right')
        if not self.admin:
            ttk.Button(self.actions, text=t('apps.btn_admin'), command=self.app.relaunch_as_admin).pack(
                side='right', padx=(0, 6))

        controls = tk.Frame(self.frame, bg=BG)
        controls.pack(fill='x', pady=(0, 4))
        self._filters = [(code, t(f'apps.filter.{code}')) for code in apps.FILTERS]
        self._label_to_filter = {label: code for code, label in self._filters}
        ttk.Label(controls, text=t('apps.label_show')).pack(side='left', padx=(0, 4))
        self.filter = tk.StringVar(value=self._filters[0][1])
        combo = ttk.Combobox(controls, textvariable=self.filter, state='readonly', width=22,
                             values=[label for _, label in self._filters])
        combo.pack(side='left')
        combo.bind('<<ComboboxSelected>>', lambda _: self.resort())
        self.query = tk.StringVar()
        search = ttk.Entry(controls, textvariable=self.query, width=28)
        search.pack(side='right')
        self.query.trace_add('write', lambda *_: self.resort())
        ttk.Label(controls, text=t('apps.label_search')).pack(side='right', padx=(10, 4))

        self.usage_note = ttk.Label(self.frame, foreground=MUTED, wraplength=self.px(860), justify='left',
                                    text=t('apps.usage_note_admin' if self.admin else 'apps.usage_note'))
        self.usage_note.pack(fill='x', pady=(0, 6))
        self.frame.bind('<Configure>', lambda event: (
            self.subtitle.configure(wraplength=max(200, event.width - 8)),
            self.usage_note.configure(wraplength=max(200, event.width - 8))), add='+')

        self.chart = charts.ChartCanvas(self.frame, height=120)
        self.chart.pack(fill='x', pady=(0, 6))

        bottom = self.footer()
        row = ttk.Frame(bottom)
        row.pack(fill='x', before=self.progress, pady=(6, 0))
        self.summary = tk.Label(row, bg=BG, fg=INK, font=(ui_font(), 10, 'bold'), anchor='w')
        self.summary.pack(side='left')
        self.uninstall_button = ttk.Button(row, text=t('apps.btn_uninstall'), command=self.uninstall)
        self.uninstall_button.pack(side='right')
        self.settings_button = ttk.Button(row, text=t('apps.btn_settings'), command=self.open_settings)
        self.settings_button.pack(side='right', padx=(0, 6))
        self.reveal_button = ttk.Button(row, text=t('btn.open_explorer'), command=self.reveal)
        self.reveal_button.pack(side='right', padx=(0, 6))
        self.detail = ttk.Label(bottom, foreground=INK, wraplength=self.px(900), justify='left')
        self.detail.pack(fill='x', before=row, pady=(6, 0))
        bottom.bind('<Configure>', lambda event: self.detail.configure(wraplength=max(200, event.width - 8)))

        box = ttk.Frame(self.frame)
        box.pack(fill='both', expand=True)
        self.tree = ttk.Treeview(box, columns=[key for key, *_ in self.COLUMNS[1:]], selectmode='browse')
        bar = ttk.Scrollbar(box, orient='vertical', command=self.tree.yview)
        xbar = ttk.Scrollbar(box, orient='horizontal', command=self.tree.xview)
        self.tree.configure(yscrollcommand=bar.set, xscrollcommand=xbar.set)
        self.tree.grid(row=0, column=0, sticky='nsew')
        bar.grid(row=0, column=1, sticky='ns')
        xbar.grid(row=1, column=0, sticky='ew')
        box.rowconfigure(0, weight=1)
        box.columnconfigure(0, weight=1)
        for key, label, width, anchor in self.COLUMNS:
            self.tree.heading(key, text=label, anchor=anchor, command=lambda field=key: self.sort_by(field))
            self.tree.column(key, width=self.px(width), anchor=anchor, stretch=key == 'path')
        self.tree.tag_configure('muted', foreground=MUTED)
        self.tree.bind('<<TreeviewSelect>>', lambda _: self.describe())
        self.tree.bind('<Double-1>', lambda _: self.reveal())

        when, data = load_cache('apps')
        if data:
            self.loaded = True
            for values in data:
                try:
                    self.add(apps.App(**values))
                except TypeError:
                    continue
            self.resort()
            self.status.set(t('apps.cached_status', when=stamp(when)))
        self.update_summary()
        self.describe()

    # ---- searching ----

    def ensure(self):
        if not self.loaded and not self.busy:
            self.loaded = True
            self.start()

    def start(self):
        drives = [path for path, fixed in self.app.drive_list if fixed]
        self.found.clear()
        self.tree.delete(*self.tree.get_children())
        self.update_summary()
        self.describe()
        _, cached_games = load_cache('games')
        game_list = []
        for values in cached_games or []:
            try:
                game_list.append(games.Game(**values))
            except TypeError:
                continue
        collected = []

        def emit(item):
            collected.append(item)
            self.events.put(('found', item))

        def progress(step):
            stage, done, total = step
            if stage == 'measuring':
                self.events.put(('status', t('apps.measuring', current=done, total=total)))
            else:
                self.events.put(('status', t(f'apps.{stage}')))

        def task():
            apps.find(drives, self.cancel, emit, progress, games_found=game_list,
                      game_names=gametitles.all_names, admin=self.admin)
            save_cache('apps', [item.to_json() for item in collected], partial=self.cancel.is_set())
            total = sum(item.size for item in collected)
            self.events.put(('status', t('apps.found_status', count=len(collected), size=pretty(total),
                                         when=stamp(time.time()))))

        if self.run(task):
            self.find_button.state(['disabled'])
            self.describe()

    def finished(self):
        super().finished()
        self.find_button.state(['!disabled'])
        self.resort()
        self.describe()

    def handle(self, event, value):
        if event == 'leftovers':
            self.offer_leftovers(*value)
        elif event == 'leftovers_done':
            self.leftovers_done(*value)
        elif event == 'status':
            self.status.set(value)
        elif event == 'found':
            self.add(value)
            if len(self.found) % 20 == 0:
                self.update_summary()

    # ---- list ----

    def add(self, item):
        iid = self.tree.insert('', 'end', text='')
        self.found[iid] = item
        self.render(iid)

    def render(self, iid):
        item = self.found[iid]
        if item.game:
            name = t('apps.name_game', name=item.name)
        else:
            name = item.name
        self.tree.item(iid, text=name, values=(item.publisher, size_text(item), day(item.installed),
                                               day(item.last_used), item.path or '—'),
                       tags=('muted',) if item.size_source == 'shared' else ())

    def visible(self, item):
        code = self._label_to_filter.get(self.filter.get(), 'all')
        if not apps.matches(item, code):
            return False
        words = self.query.get().strip().casefold()
        return not words or words in item.name.casefold() or words in item.publisher.casefold()

    def filtered_items(self):
        return [(iid, item) for iid, item in self.found.items() if self.visible(item)]

    def resort(self):
        key, descending = self.sort
        fields = {
            '#0': lambda a: a.name.casefold(),
            'publisher': lambda a: a.publisher.casefold(),
            'size': lambda a: a.size,
            'installed': lambda a: a.installed,
            'used': lambda a: a.last_used,
            'path': lambda a: a.path.casefold(),
        }
        shown = []
        for iid, item in self.found.items():
            if self.visible(item):
                shown.append(iid)
            else:
                self.tree.detach(iid)
        for index, iid in enumerate(sorted(shown, key=lambda i: fields[key](self.found[i]), reverse=descending)):
            self.tree.move(iid, '', index)
        self.update_summary()
        self.describe()

    def sort_by(self, key):
        self.sort = (key, not self.sort[1] if self.sort[0] == key else key in ('size', 'installed', 'used'))
        self.resort()

    def update_summary(self):
        items = self.filtered_items()
        total = sum(item.size for _, item in items)
        if not self.found:
            text = '' if self.busy or not self.loaded else t('apps.summary_none')
        else:
            text = t('apps.summary', count=len(items), total=pretty(total))
        self.summary.configure(text=text)
        self.update_chart(items, total)

    def update_chart(self, items, total):
        ranked = sorted(items, key=lambda pair: pair[1].size, reverse=True)[:8]
        bars = []
        for index, (iid, item) in enumerate(ranked):
            if not item.size:
                continue
            pct = item.size / total * 100.0 if total else 0.0
            bars.append({
                'key': iid,
                'label': item.name,
                'value': item.size,
                'value_text': f'{size_text(item)} ({pct:.1f}%)',
                'color': charts.PALETTE[index % len(charts.PALETTE)],
                'tooltip': t('apps.chart_tip', name=item.name, size=size_text(item), pct=pct),
            })
        self.chart.set_bars(
            t('apps.chart_title'), bars,
            right_text=t('chart.total_tag', total=pretty(total)) if total else '',
            max_items=8, on_click=self.focus, empty_text=t('apps.chart_empty'), compact=True,
        )

    def focus(self, iid):
        if iid in self.found and self.tree.exists(iid):
            self.tree.selection_set(iid)
            self.tree.focus(iid)
            self.tree.see(iid)
            self.describe()

    def selected(self):
        return self.found.get(self.tree.focus())

    def describe(self):
        item = self.selected()
        for widget in (self.uninstall_button, self.settings_button):
            widget.state(['!disabled'] if item else ['disabled'])
        self.reveal_button.state(['!disabled'] if item and item.path else ['disabled'])
        if not item:
            self.detail.configure(text='')
            return
        size_note = {
            'measured': t('apps.size_measured'),
            'estimated': t('apps.size_estimated'),
            'game': t('apps.size_game'),
            'shared': t('apps.size_shared_note', name=item.shared_with),
        }.get(item.size_source, t('apps.size_unknown'))
        installed_note = {
            'date': t('apps.installed_date', date=day(item.installed)),
            'key': t('apps.installed_key', date=day(item.installed)),
        }.get(item.installed_source, t('apps.installed_unknown'))
        used_note = {
            'prefetch': t('apps.used_prefetch', date=day(item.last_used)),
            'jumplist': t('apps.used_jumplist', date=day(item.last_used)),
        }.get(item.used_source, t('apps.used_unknown'))
        self.detail.configure(text=t(
            'apps.detail', name=' '.join(part for part in (item.name, item.version) if part),
            publisher=item.publisher or '—',
            size=size_text(item), size_note=size_note, installed=installed_note, used=used_note,
            path=item.path or t('apps.path_unknown'),
        ))

    # ---- actions ----

    def reveal(self):
        item = self.selected()
        if not item or not item.path:
            return
        try:
            if not os.path.isdir(item.path):
                raise NotADirectoryError(item.path)
            os.startfile(item.path, 'explore')
        except OSError as error:
            devpages.inform(self.root, t('dialog.cannot_open'), str(error), error=True)

    def open_settings(self):
        item = self.selected()
        try:
            os.startfile('ms-settings:appsfeatures')
            self.status.set(t('apps.settings_status', name=item.name if item else ''))
        except OSError as error:
            devpages.inform(self.root, t('dialog.cannot_open'), str(error), error=True)

    def uninstall(self):
        item = self.selected()
        if not item:
            return
        command = apps.uninstall_command(item.key)
        if not command:
            devpages.inform(self.root, t('apps.gone_title'), t('apps.gone_msg', name=item.name))
            self.forget(item.key)
            return
        devpages.ask_yes(self.root, t('apps.uninstall_title'),
                         t('apps.uninstall_msg', name=item.name, size=size_text(item), command=command),
                         t('apps.uninstall_title'), lambda: self.run_uninstaller(item, command))

    def run_uninstaller(self, item, command):
        if not self.frame.winfo_exists() or item.key in self.watching:
            return
        outcome = apps.launch(command, self.root.winfo_id())
        if outcome == 'cancelled':
            self.status.set(t('apps.uninstall_cancelled', name=item.name))
            return
        if outcome is not None:
            devpages.ask_yes(self.root, t('apps.uninstall_failed_title'),
                             t('apps.uninstall_failed_msg', name=item.name), t('apps.btn_settings'), self.open_settings)
            return
        self.status.set(t('apps.uninstall_started', name=item.name))
        self.watching[item.key] = (item, time.monotonic() + WATCH_FOR_S)
        if len(self.watching) == 1:
            self.root.after(WATCH_EVERY_MS, self.watch)

    def watch(self):
        """Notice when a started uninstaller has removed its program, without blocking the page."""
        if not self.frame.winfo_exists():
            return
        now = time.monotonic()
        for key, (item, deadline) in list(self.watching.items()):
            if not apps.still_installed(key):
                del self.watching[key]
                self.forget(key)
                self.status.set(t('apps.uninstall_done', name=item.name))
                history.record(history.uninstall_entry(item.name, item.version, item.size, item.path), devpages.DATA)
                self.root.after(apps.LEFTOVER_WAIT_MS, lambda item=item: self.look_for_leftovers(item))
            elif now > deadline:
                del self.watching[key]
        if self.watching:
            self.root.after(WATCH_EVERY_MS, self.watch)

    def forget(self, key):
        """Drop a program that is no longer installed, here and in the saved results."""
        for iid, item in list(self.found.items()):
            if item.key == key:
                del self.found[iid]
                if self.tree.exists(iid):
                    self.tree.delete(iid)
        if not self.busy:
            when, _ = load_cache('apps')
            save_cache('apps', [item.to_json() for item in self.found.values()], when=when)
        self.update_summary()
        self.describe()

    # ---- leftovers ----

    def look_for_leftovers(self, item):
        """Search, off the UI thread, for folders the finished uninstaller left behind."""
        if not self.frame.winfo_exists() or self.app.closing:
            return
        if self.busy:  # a refresh is refilling the list: wait for the whole list
            self.root.after(500, lambda: self.look_for_leftovers(item))
            return
        remaining = list(self.found.values())
        own = [str(devpages.DATA)]
        if getattr(sys, 'frozen', False):
            own.append(os.path.dirname(sys.executable))
        self.status.set(t('apps.leftovers_looking', name=item.name))

        def search():
            try:
                if apps.still_installed(item.key):  # reinstalled meanwhile
                    found = []
                else:
                    found = apps.find_leftovers(item, remaining + apps.installed_now(item.key), threading.Event(),
                                                own=own)
            except OSError:
                found = []
            self.events.put(('leftovers', (item, found)))

        threading.Thread(target=search, daemon=True).start()

    def offer_leftovers(self, item, found):
        if not found:
            self.status.set(t('apps.leftovers_none', name=item.name))
            return
        self.status.set(t('apps.leftovers_found', name=item.name, count=len(found),
                          size=pretty(sum(entry.size for entry in found))))
        if devpages.web_dialogs is not None:
            def open_folder(_dialog, index):
                if type(index) is int and 0 <= index < len(found):
                    self.open_leftover(found[index].path)

            devpages.web_dialogs.choose(
                t('apps.leftovers_title'), t('apps.leftovers_heading', name=item.name), t('apps.leftovers_note'),
                [dict(text=entry.path, detail=t(f'apps.leftovers_kind_{entry.kind}'), size=entry.size,
                      checked=entry.kind == 'program') for entry in found],
                'apps.leftovers_recycle', t('apps.leftovers_keep'),
                lambda picked: self.recycle_leftovers(item, [found[index] for index in picked]),
                extras={'open': open_folder})
            return
        chosen = self.choose_leftovers(item, found)
        if chosen:
            self.recycle_leftovers(item, chosen)

    def open_leftover(self, path):
        try:
            if not os.path.isdir(path):
                raise NotADirectoryError(path)
            os.startfile(path, 'explore')
        except OSError as error:
            devpages.inform(self.root, t('dialog.cannot_open'), str(error), error=True)

    def choose_leftovers(self, item, found):
        """A list of folders with ticks: the program folder ticked, data folders not. Returns the ticked ones."""
        px = self.px
        dialog = tk.Toplevel(self.root)
        dialog.title(t('apps.leftovers_title'))
        dialog.transient(self.root)
        dialog.geometry(f'{px(820)}x{px(460)}')
        dialog.minsize(px(560), px(320))
        panel = ttk.Frame(dialog, padding=px(16))
        panel.pack(fill='both', expand=True)
        ttk.Label(panel, text=t('apps.leftovers_heading', name=item.name), font=(ui_font(), 12, 'bold'),
                  wraplength=px(780)).pack(anchor='w')
        note = ttk.Label(panel, text=t('apps.leftovers_note'), foreground='#8a2b0c', wraplength=px(780),
                         justify='left')
        note.pack(anchor='w', pady=(4, 8))
        footer = ttk.Frame(panel)
        footer.pack(side='bottom', fill='x', pady=(10, 0))
        box = ttk.Frame(panel)
        box.pack(fill='both', expand=True)
        tree = ttk.Treeview(box, columns=('kind', 'size'), selectmode='browse', height=8)
        bar = ttk.Scrollbar(box, orient='vertical', command=tree.yview)
        tree.configure(yscrollcommand=bar.set)
        tree.grid(row=0, column=0, sticky='nsew')
        bar.grid(row=0, column=1, sticky='ns')
        box.rowconfigure(0, weight=1)
        box.columnconfigure(0, weight=1)
        tree.heading('#0', text=t('apps.leftovers_col_path'), anchor='w')
        tree.heading('kind', text=t('apps.leftovers_col_kind'), anchor='w')
        tree.heading('size', text=t('apps.col_size'), anchor='e')
        tree.column('#0', width=px(500), stretch=True)
        tree.column('kind', width=px(170), anchor='w', stretch=False)
        tree.column('size', width=px(100), anchor='e', stretch=False)
        rows = {}
        ticked = set()
        for entry in found:
            iid = tree.insert('', 'end')
            rows[iid] = entry
            if entry.kind == 'program':
                ticked.add(iid)
        answer = {'ok': False}
        action = ttk.Button(footer, style='Primary.TButton')
        keep = ttk.Button(footer, text=t('apps.leftovers_keep'), command=dialog.destroy)

        def render():
            for iid, entry in rows.items():
                tree.item(iid, text=f"{ON if iid in ticked else OFF}  {entry.path}",
                          values=(t(f'apps.leftovers_kind_{entry.kind}'), pretty(entry.size)))
            size = sum(rows[iid].size for iid in ticked)
            action.configure(text=t('apps.leftovers_recycle', count=len(ticked), size=pretty(size)))
            action.state(['!disabled'] if ticked else ['disabled'])

        def toggle(iid):
            if iid in rows:
                ticked.symmetric_difference_update({iid})
                render()

        def accept():
            answer['ok'] = True
            dialog.destroy()

        def open_folder(_event=None):
            entry = rows.get(tree.focus())
            if entry:
                try:
                    if not os.path.isdir(entry.path):
                        raise NotADirectoryError(entry.path)
                    os.startfile(entry.path, 'explore')
                except OSError as error:
                    devpages.inform(dialog, t('dialog.cannot_open'), str(error), error=True)

        tree.bind('<Button-1>', lambda event: toggle(tree.identify_row(event.y))
                  if tree.identify_region(event.x, event.y) in ('tree', 'cell') else None)
        tree.bind('<space>', lambda _: toggle(tree.focus()))
        tree.bind('<Double-1>', open_folder)
        action.configure(command=accept)
        action.pack(side='right')
        keep.pack(side='right', padx=8)
        ttk.Button(footer, text=t('btn.open_explorer'), command=open_folder).pack(side='left')
        keep.focus_set()
        render()
        dialog.bind('<Escape>', lambda _: dialog.destroy())
        dialog.grab_set()
        self.root.wait_window(dialog)
        return [rows[iid] for iid in rows if iid in ticked] if answer['ok'] else []

    def recycle_leftovers(self, item, chosen):
        if self.cleanup_blocked():
            return
        hwnd = int(self.root.wm_frame(), 0)
        report = CleanupReport('leftovers', [entry.path for entry in chosen])

        def task():
            removed, errors = [], []
            report.begin_space(entry.path for entry in chosen)
            for index, entry in enumerate(chosen):
                if self.cancel.is_set():
                    break
                report.start(index)
                self.events.put(('status', t('apps.leftovers_recycling', current=index + 1, total=len(chosen),
                                             path=entry.path)))
                try:
                    if not apps.still_leftover(entry, item.key):
                        raise OSError(t('apps.leftovers_changed'))
                    windows.recycle(entry.path, hwnd)
                    removed.append(entry)
                    report.finish(index, entry.size, ())
                except OSError as error:
                    detail = f'{entry.path}\n{error}'
                    errors.append(detail)
                    report.finish(index, 0, (detail,))
            report.finish_space()
            self.events.put(('leftovers_done', (report, removed, errors)))

        self.run(task, cleanup=report)

    def leftovers_done(self, report, removed, errors):
        headline = t('apps.leftovers_done', count=len(removed), size=pretty(sum(entry.size for entry in removed)),
                     errors=len(errors))
        self.status.set(headline + '\n' + report.space_summary())
        show_cleanup_report(self.root, self.px, headline, report,
                            [f'{pretty(entry.size):>12}   {entry.path}' for entry in removed], errors)
