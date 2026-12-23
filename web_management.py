"""Tk-thread adapter for the Vue storage management pages."""

import json
import os
import stat
import time
from datetime import datetime
from pathlib import Path

import askai
import charts
import cleaners
import devpages
import windows
from i18n import t


MODES = frozenset({'quick', 'projects', 'ai', 'games', 'apps', 'history'})
PAGE_SIZE = 40
PRIMARY = {
    'quick': ('quick.btn_recalc', 'measure'),
    'projects': ('projects.btn_start', 'start'),
    'ai': ('ai.btn_rescan', 'start'),
    'games': ('games.btn_rescan', 'start'),
    'apps': ('apps.btn_rescan', 'start'),
    'history': ('history.btn_clear', 'clear'),
}
EMPTY = {
    'projects': 'chart.projects_empty', 'ai': 'chart.ai_empty',
    'games': 'games.chart_empty', 'apps': 'apps.summary_none', 'history': 'history.empty',
}
SORTABLE = frozenset({'projects', 'ai', 'games', 'apps'})
CHECKABLE = frozenset({'quick', 'projects', 'ai'})
CHART_COLORS = (
    '#3b82f6', '#10b981', '#f59e0b', '#8b5cf6', '#06b6d4',
    '#f43f5e', '#6366f1', '#ec4899', '#14b8a6', '#64748b',
)
QUICK_COLORS = {
    '#2d8a56': '#10b981',
    '#d0821b': '#f59e0b',
    '#c83737': '#f43f5e',
    '#9aa3b2': '#94a3b8',
}


def _busy(page):
    return page.busy or not page.events.empty()


def _enabled(widget):
    return not widget.instate(['disabled'])


def _columns(page, mode):
    if mode == 'quick':
        return [(key, t(label)) for key, label in (
            ('#0', 'quick.col_item'), ('size', 'quick.col_reclaim'),
            ('level', 'quick.col_safety'), ('where', 'quick.col_where'),
        )]
    return [(key, label) for key, label, *_ in page.COLUMNS]


def _quick_size(page, iid):
    target = page.items[iid]
    measured = page.measures.get(target.key)
    if measured is None:
        return -1
    return measured.size if target.safety == cleaners.INFO else measured.eligible


def _quick_children(page, group):
    """A group's rows, largest first. Rows with nothing to clean stay hidden unless asked for."""
    children = list(page.tree.get_children(group))
    if not getattr(page, '_web_show_empty', False):
        children = [iid for iid in children if not page.has_nothing(page.items[iid])]
    return sorted(children, key=lambda iid: _quick_size(page, iid), reverse=True)


def _quick_hidden(page):
    return sum(page.has_nothing(target) for target in page.items.values())


def _ids(page, mode):
    if mode == 'quick':
        collapsed = getattr(page, '_web_collapsed', set())
        groups = []
        for group in page.groups.values():
            children = _quick_children(page, group)
            if children:
                total = sum(max(0, _quick_size(page, iid)) for iid in children
                            if page.items[iid].safety != cleaners.INFO)
                groups.append((total, group, children))
        groups.sort(key=lambda entry: entry[0], reverse=True)
        return [iid for _, group, children in groups
                for iid in (group, *(() if group in collapsed else children))]
    return list(page.tree.get_children())


def _quick_presets(page):
    presets = []
    for preset in devpages.QUICK_PRESETS:
        keys = page.preset_keys(preset)
        size = sum(page.measures[key].eligible for key in keys)
        presets.append({'id': preset, 'label': t(f'quick.preset_{preset}'),
                        'detail': t('quick.preset_count', count=len(keys), size=devpages.pretty(size))
                        if preset != 'none' else '',
                        'active': preset != 'none' and bool(keys) and keys == page.checked})
    return presets


def _row_size(page, mode, iid):
    if mode in ('projects', 'ai', 'games', 'apps'):
        item = page.found.get(iid)
        value = getattr(item, 'size', None) if item is not None else None
        return int(value) if isinstance(value, (int, float)) and value > 0 else 0
    if mode == 'quick':
        target = page.items.get(iid)
        if target is None:
            return 0
        measured = page.measures.get(target.key)
        value = getattr(measured, 'size', None) if measured is not None else None
        return int(value) if isinstance(value, (int, float)) and value > 0 else 0
    return 0


def _quick_where(measured):
    """The folders or files an item covers. The list shows two; the detail panel and the preview show the rest."""
    roots = measured.roots if measured else []
    lines = [devpages.location_text(path) for path in roots[:2]]
    if len(roots) > 2:
        lines.append(t('quick.more_places', count=len(roots) - 2))
    return '\n'.join(lines)


def _row(page, mode, iid, max_size=0):
    record = page.tree.item(iid)
    values = list(record['values'])
    title = record['text']
    tag = next(iter(record['tags']), '')
    row = {'id': iid, 'tag': tag, 'group': tag == 'group'}
    if mode == 'quick':
        target = page.items.get(iid)
        if target is None:
            targets = [page.items[child] for child in page.tree.get_children(iid)]
            allowed = [target.key for target in targets if page.reason(target) is None]
            selected = sum(key in page.checked for key in allowed)
            row.update(checked=bool(allowed) and selected == len(allowed), mixed=0 < selected < len(allowed),
                       checkable=bool(allowed), collapsed=iid in getattr(page, '_web_collapsed', set()))
            if allowed and len(values) > 1:
                values[1] = t('quick.group_picked', picked=selected, total=len(allowed))
        else:
            title = target.name
            reason = page.reason(target)
            row['note'] = target.note
            values[2] = _quick_where(page.measures.get(target.key))
            row.update(checked=target.key in page.checked, checkable=reason is None,
                       reason=reason if target.safety != cleaners.INFO else '')
    elif mode in CHECKABLE:
        title = title.removeprefix(devpages.ON + '  ').removeprefix(devpages.OFF + '  ')
        key = page.found[iid].path if mode == 'projects' else iid
        row.update(checked=key in page.checked, checkable=True)
    size = _row_size(page, mode, iid)
    row['ratio'] = round(min(0.92, size / max_size * 0.92), 4) if max_size > 0 and size > 0 else 0
    row['cells'] = [title, *values]
    return row


def _chart_source(page):
    chart = getattr(page, 'chart', None)
    return chart._spec if chart else None


def _chart_item_id(key):
    return json.dumps(key, ensure_ascii=False) if key is not None else None


def _chart_items(kind, spec):
    items = [item for item in spec.get('segments' if kind == 'stacked' else 'items', ()) if item['value'] > 0]
    if kind == 'treemap':
        items.sort(key=lambda item: item['value'], reverse=True)
    return items[:spec.get('max_items')]


def _chart(page, mode):
    source = _chart_source(page)
    if source is None:
        return None
    kind, spec = source
    items = _chart_items(kind, spec)
    total = spec.get('total') or sum(item['value'] for item in items)
    value_cap = max((item['value'] for item in items), default=1)
    points = []
    for index, item in enumerate(items):
        key = item.get('key')
        clickable = spec.get('on_click') is not None and (mode != 'quick' or key == 'safe')
        raw_color = item.get('color')
        color = QUICK_COLORS.get(raw_color, raw_color) if mode == 'quick' else CHART_COLORS[index % len(CHART_COLORS)]
        points.append({
            'id': _chart_item_id(key) if clickable else None,
            'label': item['label'], 'value': item['value'],
            'valueText': item.get('value_text', devpages.pretty(item['value'])),
            'subtitle': item.get('subtitle', ''), 'caption': item.get('caption', ''),
            'color': color or CHART_COLORS[index % len(CHART_COLORS)],
            'tooltip': item.get('tooltip') or item['label'], 'active': bool(item.get('active')),
            'ratio': item['value'] / (value_cap if kind == 'bars' else total),
        })
    if kind == 'treemap':
        width, height = 900, 200
        for point, (x, y, w, h) in zip(points, charts.squarify([p['value'] for p in points], 0, 0, width, height)):
            point['rect'] = [x / width, y / height, w / width, h / height]
    return {'kind': kind, 'title': spec['title'], 'summary': spec['right_text'], 'empty': spec['empty_text'],
            'highlight': spec.get('highlight_ratio'), 'points': points}


def _option(value, source):
    return {'value': next((code for code, label in source if label == value.get()), 'all'),
            'options': [{'value': code, 'label': label} for code, label in source]}


def _collect_preview(roots, *, min_age_days=0, limit=80, max_entries=2500, timeout_s=0.45):
    """Read-only bounded inventory of the largest eligible files under roots."""
    cutoff = time.time() - min_age_days * cleaners.DAY if min_age_days else None
    deadline = time.monotonic() + timeout_s
    entries = []
    stack = []
    total_files = 0
    total_size = 0
    scanned = 0
    truncated = False

    for root in roots:
        if not root:
            continue
        try:
            meta = os.lstat(cleaners.extended(root))
        except OSError:
            continue
        if cleaners.unsafe(meta):
            continue
        if stat.S_ISREG(meta.st_mode):
            if cutoff is None or meta.st_mtime <= cutoff:
                total_files += 1
                total_size += meta.st_size
                entries.append((meta.st_size, meta.st_mtime, root))
        elif stat.S_ISDIR(meta.st_mode):
            stack.append(root)

    while stack and not truncated:
        if time.monotonic() >= deadline:
            truncated = True
            break
        folder = stack.pop()
        try:
            with os.scandir(cleaners.extended(folder)) as it:
                for entry in it:
                    scanned += 1
                    if scanned > max_entries or time.monotonic() >= deadline:
                        truncated = True
                        break
                    try:
                        meta = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if cleaners.unsafe(meta):
                        continue
                    if stat.S_ISDIR(meta.st_mode):
                        stack.append(entry.path)
                    elif stat.S_ISREG(meta.st_mode) and (cutoff is None or meta.st_mtime <= cutoff):
                        total_files += 1
                        total_size += meta.st_size
                        entries.append((meta.st_size, meta.st_mtime, cleaners.plain_path(entry.path)))
        except OSError:
            continue

    if len(entries) > limit:
        truncated = True
    entries.sort(key=lambda item: (-item[0], item[2]))
    items = [
        {
            'id': str(idx),
            'path': path,
            'size': devpages.pretty(size),
            'mtime': datetime.fromtimestamp(mtime).strftime('%Y-%m-%d') if mtime > 0 else '—',
            'isDir': False,
        }
        for idx, (size, mtime, path) in enumerate(entries[:limit])
    ]
    return {
        'totalFiles': total_files,
        'totalSize': devpages.pretty(total_size),
        'truncated': truncated,
        'items': items,
    }


_PREVIEW_TTL_SECONDS = 10.0
_READ_ONLY_ACTIONS = frozenset({'page', 'select', 'sort', 'preview', 'revealPreview', 'reveal', 'askAi', 'askAiPreview',
                                'collapse', 'collapseAll', 'showEmpty', 'preset'})


def _cached_preview(page, cache_key, builder):
    cached = getattr(page, '_web_preview_cache', None)
    now = time.monotonic()
    if cached is not None and cached[0] == cache_key and (now - cached[1]) < _PREVIEW_TTL_SECONDS:
        return cached[2]
    data = builder()
    page._web_preview_cache = (cache_key, now, data)
    return data


def _preview_items(page, mode, focus):
    data = {'totalFiles': 0, 'totalSize': '0 B', 'truncated': False, 'items': []}
    if mode == 'quick':
        target = page.items.get(focus)
        if target is not None and target.key != 'recyclebin':
            measured = page.measures.get(target.key)
            roots = list(measured.roots) if measured and measured.roots else [p for p, _ in cleaners.resolve(target)]
            cache_key = (mode, focus, tuple(roots), target.min_age_days)
            data = _cached_preview(page, cache_key, lambda: _collect_preview(roots, min_age_days=target.min_age_days))
    elif mode == 'projects':
        item = page.found.get(focus)
        if item is not None:
            cache_key = (mode, focus, (item.path,), None)
            data = _cached_preview(page, cache_key, lambda: _collect_preview([item.path]))
    elif mode == 'ai':
        item = page.found.get(focus)
        if item is not None:
            if item.remove == 'ollama':
                data = {
                    'totalFiles': 1,
                    'totalSize': devpages.pretty(item.size),
                    'truncated': False,
                    'items': [{
                        'id': '0',
                        'path': item.path,
                        'size': devpages.pretty(item.size),
                        'mtime': datetime.fromtimestamp(item.mtime).strftime('%Y-%m-%d') if item.mtime > 0 else '—',
                        'isDir': False,
                    }],
                }
            else:
                cache_key = (mode, focus, (item.path,), None)
                data = _cached_preview(page, cache_key, lambda: _collect_preview([item.path]))
    elif mode in ('apps', 'games'):
        item = page.found.get(focus)
        if item is not None and item.path:
            cache_key = (mode, focus, (item.path,), None)
            data = _cached_preview(page, cache_key, lambda: _collect_preview([item.path]))
    page._web_preview_paths = (focus, {entry['id']: entry['path'] for entry in data['items']})
    page._web_preview_sizes = (focus, {entry['id']: entry['size'] for entry in data['items']})
    return {'focus': focus, **data}


def _ask_ai_payload(page, mode, focus):
    detail = getattr(page, 'detail', None)
    detail_text = detail.cget('text') if detail is not None and mode != 'history' else ''
    if mode == 'quick':
        target = page.items.get(focus)
        if target is None:
            return None
        measured = page.measures.get(target.key)
        roots = list(measured.roots) if measured and measured.roots else [p for p, _ in cleaners.resolve(target)]
        path = roots[0] if roots else target.key
        size_text = devpages.pretty(measured.size) if measured and measured.size is not None else '—'
        advice = t('level.safe' if target.safety == cleaners.SAFE else 'level.cost' if target.safety == cleaners.COST else 'level.info')
        return (target.name, path, size_text, t('nav.quick'), advice, detail_text)
    if mode == 'projects':
        item = page.found.get(focus)
        if item is None:
            return None
        return (Path(item.path).name or item.path, item.path, devpages.pretty(item.size),
                getattr(item, 'label', '') or getattr(item, 'stack', '') or t('nav.projects'), '', detail_text)
    if mode == 'ai':
        item = page.found.get(focus)
        if item is None:
            return None
        return (getattr(item, 'name', '') or Path(item.path).name, item.path, devpages.pretty(item.size),
                getattr(item, 'source', '') or t('nav.ai'), '', detail_text)
    if mode == 'apps':
        item = page.found.get(focus)
        if item is None:
            return None
        size_text = devpages.pretty(item.size) if getattr(item, 'size', None) else '—'
        return (getattr(item, 'name', ''), getattr(item, 'path', '') or getattr(item, 'name', ''),
                size_text, getattr(item, 'publisher', '') or t('nav.apps'), '', detail_text)
    if mode == 'games':
        item = page.found.get(focus)
        if item is None:
            return None
        size_text = devpages.pretty(item.size) if getattr(item, 'size', None) else '—'
        return (getattr(item, 'name', ''), getattr(item, 'path', '') or getattr(item, 'name', ''),
                size_text, getattr(item, 'platform', '') or t('nav.games'), '', detail_text)
    return None


def _page_fields(page, mode, focus):
    if mode == 'quick':
        target = page.items.get(focus)
        measured = page.measures.get(target.key) if target else None
        collapsed = getattr(page, '_web_collapsed', set())
        return {'admin': page.admin, 'canApply': _enabled(page.clean_button),
                'presets': _quick_presets(page), 'showEmpty': getattr(page, '_web_show_empty', False),
                'hiddenCount': _quick_hidden(page), 'allCollapsed': bool(page.groups) and
                set(page.groups.values()) <= collapsed,
                'canReveal': bool(measured and measured.roots),
                'canPreview': bool(target and target.key != 'recyclebin' and measured and measured.roots),
                'canAskAi': target is not None}
    if mode == 'projects':
        return {'scope': page.root_path.get(), 'days': page.days.get(),
                'canApply': _enabled(page.delete_button), 'canReveal': bool(focus),
                'canPreview': bool(focus), 'canAskAi': page.found.get(focus) is not None}
    if mode == 'ai':
        opts = [option for option in page._filter_options if option[0] != 'ComfyUI / SD' or not page.hide_comfy.get()]
        groups = [(code, label) for label, code in page._label_to_mode.items()]
        return {'hideComfy': page.hide_comfy.get(), 'grouped': page.group is not None,
                'filter': _option(page.filter, opts), 'group': _option(page.group_mode, groups),
                'canApply': _enabled(page.delete_button), 'canReveal': bool(focus),
                'canPreview': bool(focus), 'canAskAi': page.found.get(focus) is not None}
    if mode == 'games':
        return {'platform': _option(page.platform_filter, page._platform_options),
                'drive': _option(page.drive_filter, page._drive_options),
                'view': _option(page.chart_mode, page._chart_modes),
                'lookup': _enabled(page.lookup_button), 'lookupLabel': page.lookup_button.cget('text'),
                'canReveal': bool(focus), 'canUninstall': bool(focus), 'canPreview': bool(focus),
                'canAskAi': page.found.get(focus) is not None}
    if mode == 'apps':
        item = page.found.get(focus)
        return {'admin': page.admin, 'query': page.query.get(), 'filter': _option(page.filter, page._filters),
                'note': page.usage_note.cget('text'), 'canReveal': bool(item and item.path),
                'canUninstall': bool(item and _enabled(page.uninstall_button)),
                'canPreview': bool(item and item.path), 'canAskAi': item is not None}
    return {'canClear': bool(page.entries), 'canAskAi': False}


def snapshot(app):
    """Read one active page. Only visible records and chart display fields cross the bridge."""
    mode = app.active_page
    page = app.pages.get(mode)
    if mode not in MODES or page is None:
        return {}
    ids = _ids(page, mode)
    max_size = max((_row_size(page, mode, iid) for iid in ids), default=0)
    size = len(ids) if mode == 'quick' else PAGE_SIZE
    pages = max(1, (len(ids) + max(1, size) - 1) // max(1, size))
    index = min(getattr(page, '_web_page', 0), pages - 1)
    focus = page.tree.focus()
    if focus not in ids:
        focus = ''
    columns = _columns(page, mode)
    busy = _busy(page)
    primary, primary_action = PRIMARY[mode]
    detail = getattr(page, 'detail', None)
    sort_key, sort_desc = getattr(page, 'sort', ('', False))
    empty_key = EMPTY.get(mode, 'empty.no_match') if not getattr(page, 'found', None) else 'empty.no_match'
    return {
        'mode': mode, 'busy': busy,
        'columns': [{'key': key, 'label': label, 'sortable': mode in SORTABLE} for key, label in columns],
        'rows': [_row(page, mode, iid, max_size) for iid in ids[index * size:(index + 1) * size]],
        'sort': {'key': sort_key, 'descending': sort_desc}, 'selected': focus,
        'summary': page.summary.cget('text'), 'status': page.status.get(), 'timer': page.timer.get(),
        'detail': (detail.get('1.0', 'end-1c') if mode == 'history' else detail.cget('text'))
                  if detail is not None and focus else '',
        'page': index, 'pages': pages, 'pageLabel': t('page.full', page=index + 1, pages=pages, total=len(ids)),
        'empty': t('empty.scanning' if busy else empty_key),
        'primary': primary, 'primaryAction': primary_action, 'chart': _chart(page, mode),
        'controls': _page_fields(page, mode, focus),
    }


def _select(page, iid):
    page.tree.selection_set(iid)
    page.tree.focus(iid)
    page.tree.see(iid)
    describe = getattr(page, 'describe', None)
    if describe is not None:
        describe()


def _set_option(var, options, code):
    for value, label in options:
        if code == value:
            var.set(label)
            return True
    return False


def _apply_filter(page, mode, key, value):
    if mode == 'apps' and key == 'filter':
        if _set_option(page.filter, page._filters, value):
            page.resort()
    elif mode == 'ai':
        groups = [(code, label) for label, code in page._label_to_mode.items()]
        filters = [option for option in page._filter_options if option[0] != 'ComfyUI / SD' or not page.hide_comfy.get()]
        fields = {'filter': (page.filter, filters), 'group': (page.group_mode, groups)}
        if key in fields and _set_option(*fields[key], value):
            page.leave_group()
    elif mode == 'games':
        fields = {'platform': (page.platform_filter, page._platform_options),
                  'drive': (page.drive_filter, page._drive_options), 'view': (page.chart_mode, page._chart_modes)}
        if key in fields and _set_option(*fields[key], value):
            (page.update_chart if key == 'view' else page.resort)()


def _chart_action(page, mode, chart_id):
    source = _chart_source(page)
    if source is None:
        return
    kind, spec = source
    callback = spec.get('on_click')
    if callback is None:
        return
    for item in _chart_items(kind, spec):
        key = item.get('key')
        if key is not None and chart_id == _chart_item_id(key):
            callback(key)
            ids = _ids(page, mode)
            focus = page.tree.focus()
            page._web_page = ids.index(focus) // PAGE_SIZE if focus in ids else 0
            return


def action(app, name, args):
    """Invoke existing handlers with bridge arguments limited to current rows and known controls."""
    mode = app.active_page
    page = app.pages.get(mode)
    if mode not in MODES or page is None or args.get('mode') != mode or app.closing:
        return
    value = args.get('value')
    if name == 'stop' and mode != 'history':
        page.cancel.set()
        return
    # A completed worker can still have UI events pending. Let the page finish draining those first.
    if _busy(page):
        return
    if name not in _READ_ONLY_ACTIONS:
        # Cleaning, deleting, uninstalling or rescanning can change what a preview lists.
        page._web_preview_cache = None
    ids = _ids(page, mode)
    focus = page.tree.focus()
    if name == 'page' and type(value) is int and mode != 'quick':
        page._web_page = max(0, min(value, (len(ids) - 1) // PAGE_SIZE))
    elif name in ('select', 'toggle') and isinstance(value, str) and value in ids:
        _select(page, value)
        if name == 'toggle' and mode in CHECKABLE:
            page.toggle(value)
    elif name == 'sort' and mode in SORTABLE and value in [key for key, _ in _columns(page, mode)]:
        page.sort_by(value)
        page._web_page = 0
    elif name == 'chart' and isinstance(value, str):
        _chart_action(page, mode, value)
    elif name == 'filter' and isinstance(value, str) and isinstance(args.get('key'), str):
        _apply_filter(page, mode, args['key'], value)
        page._web_page = 0
    elif name == 'search' and mode == 'apps' and isinstance(value, str):
        page.query.set(value[:500])
        page._web_page = 0
    elif name == 'hideComfy' and mode == 'ai' and type(value) is bool:
        page.hide_comfy.set(value)
        page.toggle_comfy()
        page._web_page = 0
    elif name == 'back' and mode == 'ai':
        page.leave_group()
        page._web_page = 0
    elif name == PRIMARY[mode][1]:
        if mode == 'projects' and type(value) is int and 0 <= value <= 999999:
            page.days.set(str(value))
        getattr(page, name)()
        page._web_page = 0
    elif name == 'admin' and mode in ('quick', 'apps') and not page.admin:
        app.relaunch_as_admin()
    elif name == 'reveal' and mode != 'history' and focus in ids:
        page.reveal()
    elif name == 'preview' and mode != 'history' and focus in ids:
        return _preview_items(page, mode, focus)
    elif name == 'revealPreview' and mode != 'history' and isinstance(value, str):
        saved_focus, mapping = getattr(page, '_web_preview_paths', ('', {}))
        target_path = mapping.get(value) if saved_focus == focus else None
        if target_path:
            try:
                windows.reveal(target_path, directory=os.path.isdir(target_path))
            except OSError:
                pass
    elif name == 'askAi' and mode != 'history' and focus in ids:
        provider = args.get('provider')
        if provider is None or (isinstance(provider, str) and provider in askai.PROVIDER_IDS):
            payload = _ask_ai_payload(page, mode, focus)
            if payload is not None:
                return {'notice': app.ask_ai_item(*payload, provider=provider)}
    elif name == 'askAiPreview' and mode != 'history' and isinstance(value, str):
        provider = args.get('provider')
        if provider is None or (isinstance(provider, str) and provider in askai.PROVIDER_IDS):
            saved_focus, mapping = getattr(page, '_web_preview_paths', ('', {}))
            size_focus, size_mapping = getattr(page, '_web_preview_sizes', ('', {}))
            target_path = mapping.get(value) if saved_focus == focus else None
            size_text = size_mapping.get(value, '—') if size_focus == focus else '—'
            if target_path:
                return {'notice': app.ask_ai_item(
                    os.path.basename(target_path) or target_path,
                    target_path,
                    size_text,
                    provider=provider,
                )}
    elif mode == 'quick' and name == 'preset' and value in devpages.QUICK_PRESETS:
        page.select_preset(value)
    elif mode == 'quick' and name == 'collapse' and isinstance(value, str) and value in page.groups.values():
        collapsed = getattr(page, '_web_collapsed', set())
        page._web_collapsed = collapsed ^ {value}
    elif mode == 'quick' and name == 'collapseAll' and type(value) is bool:
        page._web_collapsed = set(page.groups.values()) if value else set()
    elif mode == 'quick' and name == 'showEmpty' and type(value) is bool:
        page._web_show_empty = value
    elif name == 'apply' and mode in CHECKABLE:
        (page.clean if mode == 'quick' else page.delete)()
    elif name == 'check' and type(value) is bool and mode in CHECKABLE:
        if mode == 'quick':
            page.select_all(value)
        elif mode == 'projects':
            page.set_all(value)
        elif not value:
            page.clear()
    elif mode == 'projects':
        if name == 'scope' and value in ('add', 'one', 'auto'):
            page.auto_scope() if value == 'auto' else page.choose(replace=value == 'one')
        elif name == 'stale' and type(value) is int and 0 <= value <= 999999:
            page.days.set(str(value))
            page.check_stale()
    elif mode in ('apps', 'games'):
        if name == 'uninstall' and focus in ids:
            page.uninstall()
        elif name == 'settings':
            if mode == 'apps':
                page.open_settings()
            elif focus in ids:
                page.open_platform_settings()
        elif mode == 'games' and name == 'guide':
            page.open_guide()
        elif mode == 'games' and name == 'lookup':
            page.lookup_names()
