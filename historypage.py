"""Activity log page: every cleanup and uninstall, newest first, with what it freed."""

import tkinter as tk
from tkinter import messagebox, ttk

import cleaners
import devpages
import history
from devpages import BG, INK, MUTED, PANEL, Page, clock, pretty, stamp, ui_font, BODY
from i18n import t


def space_text(space):
    if not space:
        return '—'
    return ' · '.join(f'{root} {"+" if amount >= 0 else "−"}{pretty(abs(amount))}' for root, amount in space.items())


def result_text(entry):
    counts = entry.get('counts') or {}
    done = int(counts.get('completed') or 0)
    total = int(entry.get('total') or 0)
    if entry.get('kind') == 'uninstall':
        return t('history.result_uninstalled')
    if total and done == total:
        return t('history.result_done', done=done, total=total)
    return t('history.result_partial', done=done, total=total)


class ActivityLog(Page):
    def __init__(self, parent, app):
        self.COLUMNS = (
            ('#0', t('history.col_time'), 140, 'w'),
            ('kind', t('history.col_kind'), 190, 'w'),
            ('result', t('history.col_result'), 150, 'w'),
            ('freed', t('history.col_freed'), 110, 'e'),
            ('space', t('history.col_space'), 260, 'w'),
        )
        super().__init__(parent, app, t('history.title'), t('history.subtitle'))
        self.entries = {}
        self.clear_button = ttk.Button(self.actions, text=t('history.btn_clear'), command=self.clear)
        self.clear_button.pack(side='right')

        self.summary = tk.Label(self.frame, bg=BG, fg=INK, font=(ui_font(), 10, 'bold'), anchor='w')
        self.summary.pack(fill='x', pady=(0, 6))

        bottom = ttk.Frame(self.frame)
        bottom.pack(side='bottom', fill='both')
        self.detail = tk.Text(bottom, height=9, wrap='none', font=(ui_font(), BODY), bg=PANEL, fg=INK,
                              padx=8, pady=8, relief='flat', highlightthickness=1, highlightbackground='#ded8e5')
        self.detail.pack(fill='both', expand=True, pady=(8, 0))
        self.detail.configure(state='disabled')

        box = ttk.Frame(self.frame)
        box.pack(fill='both', expand=True)
        self.tree = ttk.Treeview(box, columns=[key for key, *_ in self.COLUMNS[1:]], selectmode='browse')
        bar = ttk.Scrollbar(box, orient='vertical', command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        self.tree.grid(row=0, column=0, sticky='nsew')
        bar.grid(row=0, column=1, sticky='ns')
        box.rowconfigure(0, weight=1)
        box.columnconfigure(0, weight=1)
        for key, label, width, anchor in self.COLUMNS:
            self.tree.heading(key, text=label, anchor=anchor)
            self.tree.column(key, width=self.px(width), anchor=anchor, stretch=key == 'space')
        self.tree.tag_configure('muted', foreground=MUTED)
        self.tree.bind('<<TreeviewSelect>>', lambda _: self.describe())
        self.reload()

    def ensure(self):
        """Reread the log each time the page opens: other pages add to it."""
        self.reload()

    def reload(self):
        selected = self.entries.get(self.tree.focus())
        self.tree.delete(*self.tree.get_children())
        self.entries.clear()
        entries = history.load(devpages.DATA)
        for entry in entries:
            iid = self.tree.insert('', 'end', text=stamp(entry['time']), values=(
                t(f"history.kind.{entry['kind']}"), result_text(entry),
                pretty(entry.get('freed') or 0) if entry['kind'] != 'uninstall' else '—',
                space_text(entry.get('space'))),
                tags=('muted',) if not entry.get('freed') and entry['kind'] != 'uninstall' else ())
            self.entries[iid] = entry
            if selected is not None and entry['time'] == selected['time'] and entry['kind'] == selected['kind']:
                self.tree.selection_set(iid)
                self.tree.focus(iid)
        freed, count = history.totals(entries)
        if count:
            since = min(entry['time'] for entry in entries)
            self.summary.configure(text=t('history.summary', count=count, freed=pretty(freed), since=stamp(since)))
        else:
            self.summary.configure(text=t('history.empty'))
        self.clear_button.state(['!disabled'] if count else ['disabled'])
        self.describe()

    def describe(self):
        entry = self.entries.get(self.tree.focus())
        lines = []
        if entry is not None:
            kind = entry['kind']
            lines.append(f"{stamp(entry['time'])} · {t(f'history.kind.{kind}')} · {result_text(entry)}")
            if kind == 'uninstall':
                name, size, _ = (entry.get('items') or [['', 0, '']])[0]
                lines.append(t('history.uninstall_detail', name=name, size=pretty(size) if size else '—',
                               path=entry.get('path') or '—'))
            else:
                extra = []
                if entry.get('elapsed') is not None:
                    extra.append(t('history.took', elapsed=clock(entry['elapsed'])))
                if entry.get('errors'):
                    extra.append(t('history.not_done', count=entry['errors']))
                lines.append(' · '.join([t('history.freed', size=pretty(entry.get('freed') or 0)),
                                         t('history.space', changes=space_text(entry.get('space'))), *extra]))
                items = entry.get('items') or []
                if items:
                    names = {target.key: target.name for target in cleaners.CATALOG} if kind == 'quick' else {}
                    lines.append('')
                    lines.append(t('history.items_heading', shown=len(items), total=entry.get('total') or len(items)))
                    for target, size, status in items:
                        mark = '' if status == 'completed' else f"  ({t(f'history.status.{status}')})" \
                            if status in history.STATUSES else ''
                        lines.append(f'{pretty(size):>12}   {names.get(target, target)}{mark}')
        self.detail.configure(state='normal')
        self.detail.delete('1.0', 'end')
        self.detail.insert('1.0', '\n'.join(lines) if lines else t('history.pick'))
        self.detail.configure(state='disabled')

    def clear(self):
        if not self.entries:
            return
        devpages.ask_yes(self.root, t('history.clear_title'), t('history.clear_msg', count=len(self.entries)),
                         t('history.btn_clear'), self.clear_now)

    def clear_now(self):
        if not history.clear(devpages.DATA):
            devpages.inform(self.root, t('history.clear_title'), t('history.clear_failed'), error=True)
        self.reload()
