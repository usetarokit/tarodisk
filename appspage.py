"""Installed programs page: sizes, install dates and last use, with each program's own uninstaller."""

import os
import time
import tkinter as tk
from tkinter import messagebox, ttk

import apps
import cleaners
import charts
import games
import gametitles
from devpages import BG, INK, MUTED, Page, load_cache, pretty, save_cache, stamp, ui_font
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
        self.watching = {}  # registry key -> (name, deadline)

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
        if event == 'status':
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
            os.startfile(item.path)
        except OSError as error:
            messagebox.showerror(t('dialog.cannot_open'), str(error), parent=self.root)

    def open_settings(self):
        item = self.selected()
        try:
            os.startfile('ms-settings:appsfeatures')
            self.status.set(t('apps.settings_status', name=item.name if item else ''))
        except OSError as error:
            messagebox.showerror(t('dialog.cannot_open'), str(error), parent=self.root)

    def uninstall(self):
        item = self.selected()
        if not item:
            return
        command = apps.uninstall_command(item.key)
        if not command:
            messagebox.showinfo(t('apps.gone_title'), t('apps.gone_msg', name=item.name), parent=self.root)
            self.forget(item.key)
            return
        if not messagebox.askyesno(
                t('apps.uninstall_title'),
                t('apps.uninstall_msg', name=item.name, size=size_text(item), command=command),
                parent=self.root):
            return
        outcome = apps.launch(command, self.root.winfo_id())
        if outcome == 'cancelled':
            self.status.set(t('apps.uninstall_cancelled', name=item.name))
            return
        if outcome is not None:
            if messagebox.askyesno(t('apps.uninstall_failed_title'),
                                   t('apps.uninstall_failed_msg', name=item.name), parent=self.root):
                self.open_settings()
            return
        self.status.set(t('apps.uninstall_started', name=item.name))
        self.watching[item.key] = (item.name, time.monotonic() + WATCH_FOR_S)
        if len(self.watching) == 1:
            self.root.after(WATCH_EVERY_MS, self.watch)

    def watch(self):
        """Notice when a started uninstaller has removed its program, without blocking the page."""
        if not self.frame.winfo_exists():
            return
        now = time.monotonic()
        for key, (name, deadline) in list(self.watching.items()):
            if not apps.still_installed(key):
                del self.watching[key]
                self.forget(key)
                self.status.set(t('apps.uninstall_done', name=name))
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
