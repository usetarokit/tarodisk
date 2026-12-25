"""The AI assistant part of the settings page: what AI programs may do, who is connected and what they did."""

import os
import threading
import time
from tkinter import filedialog

import cleaners
import devpages
import mcp_access
import mcp_connect
from i18n import t, update_settings

SHOWN_CALLS = 60
FRESH = 3.0  # seconds; the page polls faster than settings files need reading


class Assistant:
    def __init__(self):
        self.cached, self.read_at = None, 0.0
        self.working = ''  # the AI program being connected or disconnected
        self.message = ''

    def snapshot(self):
        if self.cached is None or time.monotonic() - self.read_at > FRESH:
            self.cached = {
                'access': mcp_access.level(), 'clients': mcp_connect.overview(), 'private': mcp_access.private_folders(),
                'kept': [{'item': entry['item'], 'reason': entry.get('reason', ''), 'name': _name(entry['item'])}
                         for entry in mcp_access.kept()],
                'calls': [_call(entry) for entry in mcp_access.calls(SHOWN_CALLS)]}
            self.read_at = time.monotonic()
        return {**self.cached, 'working': self.working, 'message': self.message}

    def configure(self, app, name, value):
        """Handle one aiXxx setting. False when the name is not one of them or the value makes no sense."""
        self.cached = None
        if name == 'aiAccess' and value in mcp_access.LEVELS:
            update_settings(mcp_access=value)
        elif name in ('aiConnect', 'aiDisconnect') and isinstance(value, str) and value in mcp_connect.BY_KEY:
            if not self.working:
                self.working, self.message = value, ''
                threading.Thread(target=self._link, args=(name == 'aiConnect', value), daemon=True).start()
        elif name == 'aiPrivateAdd':
            path = devpages.pick(app.root, filedialog.askdirectory, title=t('assistant.private'), mustexist=True)
            if path:
                mcp_access.set_private([*mcp_access.private_folders(), os.path.normpath(path)])
        elif name == 'aiPrivateRemove' and isinstance(value, str):
            mcp_access.set_private([path for path in mcp_access.private_folders() if path != value])
        elif name == 'aiForget' and isinstance(value, str):
            mcp_access.forget([value])
        elif name == 'aiClearLog':
            mcp_access.clear_calls()
        else:
            return False
        return True

    def _link(self, on, key):
        try:
            (mcp_connect.connect if on else mcp_connect.disconnect)(key)
            self.message = t('assistant.restart', name=mcp_connect.BY_KEY[key].label)
        except OSError as error:
            self.message = str(error)
        finally:
            self.cached, self.working = None, ''


def _name(item):
    return cleaners.BY_KEY[item].name if item in cleaners.BY_KEY else item


def _call(entry):
    return {'when': time.strftime('%Y-%m-%d %H:%M', time.localtime(entry.get('time', 0))), 'client': entry.get('client', ''),
            'tool': entry.get('tool', ''), 'detail': entry.get('detail', ''), 'ok': bool(entry.get('ok'))}
