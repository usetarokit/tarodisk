"""Serialize the scan controller's current view and dispatch its browser actions."""

import re
import sqlite3
from pathlib import Path

import askai
import charts
import comfy
import engine
import verdict
import windows
from app import (
    MODEL_COLORS, PAGE, age_labels, drill_origin, is_drive_root, model_filter_options,
    model_group_options, pretty, remainder_tiles, scope_all, scope_custom, verdict_filter_options,
)
from i18n import t


PALETTE = (
    '#3b82f6',  # clear blue
    '#10b981',  # fresh emerald
    '#f59e0b',  # bright amber
    '#8b5cf6',  # soft violet
    '#06b6d4',  # bright cyan
    '#f43f5e',  # crisp rose
    '#6366f1',  # indigo
    '#ec4899',  # lively pink
    '#14b8a6',  # mint teal
    '#64748b',  # clean slate
)
CHART_COLORS = {
    **dict(zip(charts.PALETTE, PALETTE)),
    **dict(zip(charts.AGE_COLORS, ('#38bdf8', '#3b82f6', '#f59e0b', '#f43f5e'))),
    '#2d8a56': '#10b981',
    '#d0821b': '#f59e0b',
    '#c83737': '#f43f5e',
    '#9aa3b2': '#94a3b8',
}


class View:
    def __init__(self):
        self.targets = {}

    def target(self, callback, *args, **kwargs):
        key = str(len(self.targets))
        self.targets[key] = (callback, args, kwargs)
        return key


def options(items):
    return [{'id': code, 'label': label} for code, label in items]


def rectangles(items, ratio):
    """Return the shared squarified layout in percentages."""
    tiles = sorted((item for item in items if item.get('value', 0) > 0),
                   key=lambda item: item['value'], reverse=True)
    layout = charts.squarify([item['value'] for item in tiles], 0, 0, ratio, 1)
    return [dict(item, rect=[x / ratio * 100, y * 100, w / ratio * 100, h * 100])
            for item, (x, y, w, h) in zip(tiles, layout)]


def folder_items(app, view, rows, total, parent):
    items = []
    for index, (path, size, count) in enumerate(rows):
        label = Path(path).name or path
        items.append({
            'id': view.target(app.open_folder, path),
            'reveal': view.target(windows.reveal, path, directory=True),
            'files': view.target(app.show, 'all', folder=path),
            'browse': view.target(app.browse_folder, path),
            'label': label, 'value': size, 'subtitle': f'{pretty(size)} · {size / max(1, total):.1%}',
            'path': path,
            'color': PALETTE[index % len(PALETTE)],
            'tooltip': t('chart.tooltip_folder', name=label, size=pretty(size),
                         pct=size / max(1, total) * 100, count=count),
        })
    rest = total - sum(size for _, size, _ in rows)
    if not parent:
        return items
    # The folder's own files and its folders too small for a tile: "Direct files" lists exactly
    # the files it counts, and the smaller folders are in the folder list, largest first.
    for kind, size in remainder_tiles(rest, app.direct_sizes.get(parent), total):
        pct = size / max(1, total) * 100
        if kind == 'other':
            item = {'label': t('chart.other_folders'), 'color': '#cbd5e1',
                    'tooltip': t('chart.other_folders_tip', size=pretty(size), pct=pct)}
            if parent != app.folder:
                item['id'] = view.target(app.open_folder, parent)
        else:
            item = {'id': view.target(app.show, 'all', folder=parent), 'color': '#94a3b8',
                    'label': t('chart.direct_files' if kind == 'direct' else 'chart.direct_and_other')}
        item.update(value=size, subtitle=pretty(size))
        items.append(item)
    return items


def overview_chart(app, view):
    chart_rows = app.chart_data
    if not app.folder and chart_rows and all(is_drive_root(row['path']) for row in chart_rows):
        expanded = app.drive_maps_open([row['path'] for row in chart_rows])
        toggles = len(chart_rows) > 2
        metrics = {row['path']: (row['disk_total'], row['disk_used'], row['disk_free'], row['disk_pct'])
                   for row in app.rows.values() if 'disk_total' in row.keys()}
        drives = []
        for row in sorted(chart_rows, key=lambda item: item['path'].upper()):
            path, scanned = row['path'], row['size']
            total, used, free, pct = metrics[path] if path in metrics else app.drive_metrics(path)
            if not total:
                continue
            items = folder_items(app, view, app.drive_children.get(path, ()), scanned, path)

            def toggle(root=path):
                app.expanded_drives ^= {root}

            drives.append({
                'id': view.target(toggle) if toggles else view.target(app.open_folder, path),
                'reveal': view.target(windows.reveal, path, directory=True),
                'files': view.target(app.show, 'all', folder=path),
                'browse': view.target(app.browse_folder, path),
                'label': app.drive_display_name(path), 'open': path in expanded, 'toggles': toggles,
                'total': total, 'scanned': min(used, scanned), 'used': used,
                'right': t('chart.drive_stats', used=pretty(used), free=pretty(free), total=pretty(total),
                           pct=pct * 100),
                'tiles': rectangles(items, 5.5), 'narrowTiles': rectangles(items, 2.6),
            })
        if drives:
            title = t('chart.drives_title_toggle') if toggles else t('chart.drives_title')
            return {'kind': 'drives', 'title': title.partition(' · ')[0], 'drives': drives}
    rows = [(row['path'], row['size'], row['count']) for row in chart_rows]
    total = max(app.chart_parent_total, sum(size for _, size, _ in rows))
    items = folder_items(app, view, rows, total, app.folder)
    return {'kind': 'treemap', 'title': t('chart.title').partition(' · ')[0],
            'empty': t('chart.no_data'), 'items': rectangles(items, 4.3),
            'narrowItems': rectangles(items, 2.1), 'expandable': True}


def chart(app, view, ready):
    if app.mode == 'overview':
        return overview_chart(app, view) if ready else None
    if app.mode == 'issues':
        return None
    canvas = app.viz_chart
    if canvas._spec is None:
        if canvas._loading is not None:
            return {'kind': 'loading', 'empty': canvas._loading[0]}
        return None
    kind, params = canvas._spec
    callback = params.get('on_click')
    source = params.get('items', params.get('segments', []))
    items = []
    for item in source[:params.get('max_items', len(source))]:
        key = item.get('key')
        payload = {field: value for field, value in item.items() if field != 'key'}
        if color := payload.get('color'):
            payload['color'] = CHART_COLORS.get(color, '#94a3b8')
        payload['id'] = view.target(callback, key) if callback is not None and key is not None else None
        items.append(payload)
    return {
        'kind': kind, 'title': params['title'], 'right': params['right_text'],
        'empty': params['empty_text'], 'items': rectangles(items, 4.3) if kind == 'treemap' else items,
        'narrowItems': rectangles(items, 2.1) if kind == 'treemap' else [],
        'total': params.get('total', params.get('target_value')),
    }


def crumbs(app, view):
    if app.mode == 'overview':
        folder = app.folder
        if folder is None:
            return []

        def jump(path):
            app.folder = path
            app.page = 0
            app.refresh()

        found = []
        connection = app.result_db
        while folder and not any(item[0] == folder for item in found):
            found.append((folder, Path(folder).name or folder))
            if connection is None:
                break
            try:
                row = connection.execute('SELECT parent FROM folders WHERE path=?', (folder,)).fetchone()
            except sqlite3.Error:
                break
            folder = row['parent'] if row is not None else None
        return [{'label': t('breadcrumb.all_drives'), 'id': view.target(jump, None)}] + [
            {'label': label, 'id': view.target(jump, path)} for path, label in reversed(found)
        ]
    context = app.file_folder
    if app.type_filter is not None:
        context = verdict.type_label(app.type_filter)
    if app.age_filter is not None:
        context = age_labels()[app.age_filter]
    return [{'label': context, 'id': None}] if context else []


def display_row(app, iid, row, columns):
    keys = row.keys()
    value = row['size'] if 'size' in keys else 0
    share = value / (app.chart_parent_total or 1)
    visible = {}
    for key in columns:
        if key in ('share', 'disk_pct'):
            visible[key] = share if key == 'share' else row[key]
        elif key == 'path' and 'disk_total' in keys:
            visible[key] = app.drive_display_name(row[key])
        elif key == 'path' and app.mode == 'overview':
            visible[key] = Path(row[key]).name or row[key]
        elif key == 'advice':
            visible[key] = verdict.label(row[key])
        elif key == 'model_kind':
            visible[key] = comfy.category_label(row)
        else:
            visible[key] = app.formatted(key, row[key])
    tone = verdict.normalize(row['advice']) if 'advice' in keys else None
    if app.mode == 'models':
        tone = MODEL_COLORS.get(comfy.normalize_status(row['status']))
    path = row['path'] if 'path' in keys else ''
    file = 'advice' in keys
    return {
        'id': iid, 'display': visible, 'tone': tone, 'value': value, 'share': share,
        'path': path, 'reason': row['reason'] if 'reason' in keys else '',
        'keep': row['keep'] if 'keep' in keys else '',
        'newer': row['newer'] if 'newer' in keys else '',
        'workflows': (row['workflows'] or t('detail.no_model_refs')) if 'workflows' in keys else '',
        'reveal': bool(path) and app.mode != 'issues',
        'recycle': file and row['advice'] in engine.RECYCLABLE,
        'tickable': app.mode == 'models' and app.can_tick_model(row),
        'ticked': app.mode == 'models' and path in app.model_checked,
        'memory': file and len(Path(path).parts) == 2 and row['name'].lower() in ('pagefile.sys', 'hiberfil.sys'),
    }


def view_signature(app):
    return (app.active_page, app.mode, app.folder, app.file_folder, app.type_filter, app.age_filter,
            app.page, tuple(app.rows), id(app.chart_data), id(app.viz_chart._spec),
            frozenset(app.expanded_drives))


def snapshot(app):
    """Read the current Tk state on its owner thread, without running a scan query."""
    mode = app.mode
    scope = app.scope.get()
    selection = 'all' if scope == scope_all() else 'custom' if scope == scope_custom() else scope
    settings = {
        'scope': selection,
        'scopes': options([('all', scope_all()), *[(path, app.drive_display_name(path)) for path, _ in app.drive_list],
                           ('custom', scope_custom())]),
        'scopeInfo': app.scope_path.cget('text'), 'fast': app.fast_scan.get(), 'admin': app.is_admin,
        'mft': [widget.cget('text') for widget in app.mft_chip.winfo_children()
                if widget.winfo_class() == 'Label'],
    }
    active = app.active_page
    origin = drill_origin(mode, app.file_folder, app.type_filter, app.age_filter)
    base = {
        **settings, 'mode': mode, 'nav': origin or active, 'job': app.job,
        'canStop': app.stop_button.instate(['!disabled']), 'status': app.status.get(),
        'metrics': [{'value': variable.get(), 'ratio': bar._ratio}
                    for variable, bar in zip(app.metrics, app.card_bars)],
    }
    if active not in (mode, 'age'):
        return base

    table = app.table
    keys = table['columns']
    focus = table.focus()
    placeholder = table.get_children() if not app.rows else ()
    message = str(table.set(placeholder[0], keys[0])) if placeholder and keys else ''
    ready = not message
    view = View()
    trail = crumbs(app, view)
    info = chart(app, view, ready) if ready else None
    # A late action from an older page must never accidentally target a row or tile on its replacement.
    signature = view_signature(app)
    old = getattr(app, '_web_explorer_view', None)
    revision = old[1] + (old[0] != signature) if old else 1
    app._web_explorer_view = (signature, revision, view)
    verdicts, models = verdict_filter_options(), model_filter_options()
    model_count = len(app.model_checked)
    return {
        **base, 'revision': revision, 'tableKey': list(app.rows)[:1], 'subtitle': app.subtitle.cget('text'),
        'focusedRow': focus if focus in app.rows else None,
        'columns': [{'key': key, 'label': re.sub(r' [▲▼]$', '', table.heading(key, 'text'))} for key in keys],
        'rows': [display_row(app, iid, row, keys) for iid, row in app.rows.items()],
        'supportsMulti': bool(app.rows and 'advice' in next(iter(app.rows.values())).keys()),
        'message': message or (app.empty_text if not app.rows else ''),
        'busyTable': message == t('label.loading'), 'chart': info,
        'query': app.search.get(), 'sort': list(app.sort), 'page': app.page, 'pageLabel': app.page_text.get(),
        'previous': ready and app.page > 0, 'next': ready and app.next_button.instate(['!disabled']),
        'nextSteps': bool(getattr(app, 'next_steps_wanted', False) and mode == 'overview' and app.db and not app.job),
        'scanReady': app.db is not None, 'partial': app.partial,
        'preview': app.job == 'scan' and app.preview_db is not None,
        'trail': trail, 'folderFiles': mode == 'overview' and app.folder is not None,
        'threshold': (app.large_threshold if mode == 'large' else app.days if mode == 'old'
                      else app.threshold).get(),
        'target': app.target.get(), 'planVolume': app.plan_volume.get(),
        'volumes': options((path, app.drive_display_name(path)) for path, _ in app.drive_list),
        'baselines': options((index, app.growth_baseline_label(timestamp, index == 0))
                             for index, (timestamp, _) in enumerate(app.growth_baselines)),
        'baseline': next((index for index, (_, path) in enumerate(app.growth_baselines)
                          if path == app.growth_selected_path), 0),
        'verdicts': options(verdicts), 'verdict': {label: code for code, label in verdicts}.get(app.verdict_filter.get(), 'all'),
        'modelFilters': options(models), 'modelFilter': {label: code for code, label in models}.get(app.model_filter.get(), 'all'),
        'modelGroups': options(model_group_options()), 'modelGrouping': app.model_group_by,
        'modelGroup': app.model_group is not None, 'modelCount': model_count,
        'modelAuditStale': mode == 'models' and app.model_audit_stale(),
        'modelAction': app.recycle_button.cget('text') if mode == 'models' else '',
    }


def select(app, args):
    ids = args.get('ids')
    if (not isinstance(ids, list) or not ids or len(ids) > PAGE
            or any(not isinstance(iid, str) or iid not in app.rows for iid in ids)):
        return []
    app.table.selection_set(ids)
    return app.selection()


def action(app, name, args):
    """Only accept fixed commands, known drives, and identities from the current view."""
    if app.closing or app.active_page not in (app.mode, 'age') or app.root.grab_current() is not None:
        return {}
    mode = app.mode
    idle = not app.job
    connected = app.db is not None
    if name == 'stop' and app.stop_button.instate(['!disabled']):
        app.stop()
    elif name == 'scope' and idle:
        scope = args.get('scope')
        choices = {'all': scope_all(), 'custom': scope_custom()}
        choices.update((path, path) for path, _ in app.drive_list)
        if isinstance(scope, str) and scope in choices:
            app.scope.set(choices[scope])
    elif name == 'chooseFolder' and idle:
        app.choose_folder()
    elif name == 'fast' and idle and type(args.get('value')) is bool:
        app.fast_scan.set(args['value'])
        app.toggle_fast_scan()
    elif name == 'elevate' and idle and not app.is_admin:
        app.relaunch_as_admin()
    elif name == 'scan' and idle:
        app.start_scan()
    elif name == 'filter':
        query = args.get('search')
        threshold = args.get('threshold')
        if isinstance(query, str):
            app.search.set(query[:2048])
        if mode in ('large', 'old') and isinstance(threshold, str):
            (app.large_threshold if mode == 'large' else app.days).set(threshold[:32])
        for arg, variable, options_fn in (('verdict', app.verdict_filter, verdict_filter_options),
                                          ('modelFilter', app.model_filter, model_filter_options)):
            code = args.get(arg)
            choices = dict(options_fn())
            if isinstance(code, str) and code in choices:
                variable.set(choices[code])
        app.apply_filter()
    elif name == 'compare' and mode == 'dupes' and idle and connected:
        threshold = args.get('threshold')
        if isinstance(threshold, str):
            app.threshold.set(threshold[:32])
        app.start_compare()
    elif name == 'makePlan' and mode == 'plan' and idle and connected:
        volume, size = args.get('volume'), args.get('size')
        if volume in [path for path, _ in app.drive_list] and isinstance(size, str):
            app.plan_volume.set(volume)
            app.target.set(size[:32])
            app.make_plan()
    elif name == 'export' and idle and (connected or mode == 'models'):
        app.export()
    elif name == 'baseline' and mode == 'growth' and idle and connected:
        index = args.get('index')
        if type(index) is int and 0 <= index < len(app.growth_baselines):
            app.compare_baseline_file(app.growth_baselines[index][1])
    elif name == 'exportBaseline' and mode == 'growth' and idle and connected:
        app.save_baseline()
    elif name == 'importBaseline' and mode == 'growth' and idle and connected:
        app.load_baseline()
    elif name == 'sort' and mode != 'issues' and args.get('key') in app.table['columns']:
        app.sort_by(args['key'])
    elif name == 'page':
        direction = args.get('direction')
        if type(direction) is int and (
                direction == -1 and app.page > 0
                or direction == 1 and app.next_button.instate(['!disabled'])):
            app.change_page(direction)
    elif name == 'up':
        app.back()
    elif name == 'folderFiles' and mode == 'overview':
        app.open_folder_files()
    elif name == 'dismissNextSteps':
        app.dismiss_next_steps()
    elif name == 'modelGroup' and mode == 'models':
        code = args.get('group')
        if isinstance(code, str) and code in dict(model_group_options()):
            app.group_models_by(code)
    elif name == 'modelBack' and mode == 'models':
        app.choose_model_group(None)
    elif name == 'modelFolders' and mode == 'models' and idle:
        app.model_scope()
    elif name == 'modelRescan' and mode == 'models' and idle:
        app.rescan_models()
    elif name == 'modelSelectUnused' and mode == 'models' and idle:
        app.select_unused_models()
    elif name == 'modelClear' and mode == 'models' and idle:
        app.clear_model_ticks()
    elif name == 'modelRecycle' and mode == 'models' and idle:
        app.remove_ticked_models()
    elif name == 'target':
        context = getattr(app, '_web_explorer_view', None)
        key = args.get('id')
        if context and context[1] == args.get('revision') and isinstance(key, str):
            state, _, view = context
            if state == view_signature(app):
                if entry := view.targets.get(key):
                    callback, params, named = entry
                    callback(*params, **named)
    elif name in ('open', 'activate', 'keep', 'previewRecycle', 'modelTick', 'memoryInfo', 'virtualMemory', 'askAi'):
        rows = select(app, args)
        if rows:
            row = rows[0]
            if name == 'open' and mode != 'issues':
                app.open_selection()
            elif name == 'keep':
                app.open_keep()
            elif name == 'askAi' and len(rows) == 1 and mode != 'issues' and 'path' in row.keys() and row['path']:
                provider = args.get('provider')
                if provider is None or (isinstance(provider, str) and provider in askai.PROVIDER_IDS):
                    return {'notice': app.ask_ai_selection(provider)}
            elif name == 'activate' and len(rows) == 1:
                if mode == 'overview':
                    app.open_folder(row['path'])
                elif mode == 'types':
                    app.show('all', kind=row['kind'])
                elif mode == 'age':
                    app.show('all', age=row['age'])
                elif mode not in ('issues',) and 'path' in row.keys():
                    app.open_selection()
            elif name == 'previewRecycle' and idle and all(
                    'advice' in item.keys() and item['advice'] in engine.RECYCLABLE for item in rows):
                app.preview()
            elif name == 'modelTick' and len(rows) == 1:
                app.toggle_model_tick(args['ids'][0])
            elif name in ('memoryInfo', 'virtualMemory') and 'advice' in row.keys():
                app.describe_selection()
                if name == 'virtualMemory' and app.memory_button.winfo_manager():
                    app.memory_button.invoke()
                return {'detail': app.detail.get()}
    return {}
