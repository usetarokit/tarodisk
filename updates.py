"""Background update check against tarokit.com.

Fetches the static release.json manifest with zero telemetry or installation ID:
no file names, paths, user names, hardware details, or persistent identifiers are sent.
Turning off automatic checks in Settings stops all update requests. Installing an update is selfupdate.py.
"""

import json
import posixpath
import re
import time
import urllib.parse
import urllib.request

import i18n

RELEASE_URL = 'https://tarokit.com/tarodisk/release.json'
CHECK_INTERVAL = 24 * 3600
TIMEOUT = 8

KEY_ENABLED = 'update_check'
KEY_LAST = 'update_last_check'
KEY_SKIPPED = 'update_skipped'
KEY_INSTALLING = 'update_installing'

_ALLOWED_HOSTS = frozenset(('tarokit.com', 'www.tarokit.com'))


def enabled() -> bool:
    return i18n.read_settings().get(KEY_ENABLED, True) is not False


def set_enabled(value: bool) -> None:
    i18n.update_settings(**{KEY_ENABLED: bool(value)})


def skip(version: str) -> None:
    i18n.update_settings(**{KEY_SKIPPED: version})


def skipped() -> str:
    value = i18n.read_settings().get(KEY_SKIPPED, '')
    return value if isinstance(value, str) else ''


def set_installing(version: str) -> None:
    i18n.update_settings(**{KEY_INSTALLING: version})


def take_installing() -> str:
    """The version a one-click update was installing when the app last closed; reported once."""
    value = i18n.read_settings().get(KEY_INSTALLING, '')
    if value:
        i18n.update_settings(**{KEY_INSTALLING: ''})
    return value if parse_version(value) else ''


def parse_version(text) -> tuple[int, ...]:
    parts = str(text or '').strip().lstrip('vV').split('.')
    if len(parts) != 3 or not all(re.fullmatch(r'[0-9]+', part) for part in parts):
        return ()
    return tuple(int(part) for part in parts)


def is_newer(latest, current) -> bool:
    a, b = parse_version(latest), parse_version(current)
    return bool(a and b and a > b)


def due(now: float | None = None) -> bool:
    if not enabled():
        return False
    last = i18n.read_settings().get(KEY_LAST, 0)
    try:
        last = float(last)
    except (TypeError, ValueError):
        last = 0
    now = time.time() if now is None else now
    return not (0 < now - last < CHECK_INTERVAL)


_ENCODED_DOT_OR_SEP_RE = re.compile(r'%(?:2e|2f|5c)', re.IGNORECASE)


def _allowed_url(url, fallback='https://tarokit.com/'):
    """Allow only HTTPS links on tarokit.com or our GitHub repository."""
    if not isinstance(url, str) or not url or any(ch.isspace() or ord(ch) < 32 for ch in url):
        return fallback
    try:
        parsed = urllib.parse.urlparse(url)
    except ValueError:
        return fallback
    if parsed.scheme != 'https' or parsed.username is not None or parsed.password is not None:
        return fallback
    try:
        port = parsed.port
    except ValueError:
        return fallback
    if port not in (None, 443):
        return fallback
    if '\\' in parsed.path or _ENCODED_DOT_OR_SEP_RE.search(parsed.path):
        return fallback
    decoded = urllib.parse.unquote(parsed.path)
    if '\\' in decoded or '..' in decoded.split('/'):
        return fallback
    norm_path = posixpath.normpath(decoded) if decoded else '/'
    host = (parsed.hostname or '').lower()
    if host in _ALLOWED_HOSTS:
        return url
    repo_prefixes = ('/usetarokit/tarodisk', '/usetarokit/disk-inspector')
    if host == 'github.com' and (norm_path in repo_prefixes or norm_path.startswith(tuple(p + '/' for p in repo_prefixes))):
        return url
    return fallback


class _HttpsOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        if urllib.parse.urlparse(target).scheme.lower() != 'https':
            raise ValueError('insecure redirect')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_HTTPS_OPENER = urllib.request.build_opener(_HttpsOnlyRedirectHandler())


def _get(url: str) -> dict:
    request = urllib.request.Request(url, headers={'User-Agent': 'TaroDisk', 'Accept': 'application/json'})
    with _HTTPS_OPENER.open(request, timeout=TIMEOUT) as response:
        data = json.loads(response.read(64 * 1024).decode('utf-8'))
    if not isinstance(data, dict):
        raise ValueError('unexpected response')
    return data


def check(current: str, *, manual: bool = False) -> dict:
    """Fetch release.json from tarokit.com. Raises OSError/ValueError on network or data errors.

    Returns {'latest', 'update', 'notes', 'url', 'setup'}. Meant to run on a worker thread.
    """
    lang = i18n.active_locale()
    raw = _get(RELEASE_URL)
    if not manual:
        i18n.update_settings(**{KEY_LAST: time.time()})
    latest = str(raw.get('version') or '')
    if not parse_version(latest):
        raise ValueError('no version in response')
    notes_map = raw.get('notes') or {}
    notes = (notes_map.get(lang) or notes_map.get('en') or '') if isinstance(notes_map, dict) else ''
    if not isinstance(notes, str):
        notes = ''
    pages = raw.get('pages') or {}
    page_url = (pages.get(lang) or pages.get('en')) if isinstance(pages, dict) else None
    url = _allowed_url(page_url, fallback='https://tarokit.com/')
    setup = _allowed_url(raw.get('setup'), fallback=None)
    return {'latest': latest, 'update': is_newer(latest, current), 'notes': notes[:400], 'url': url, 'setup': setup}
