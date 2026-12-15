"""Zero-API-key web AI lookup for unfamiliar files, with automatic username redaction."""

import os
import re
import urllib.parse

import i18n
from i18n import t

DEFAULT_PROVIDER = 'chatgpt'
PROVIDERS = (
    ('chatgpt', 'ChatGPT', 'https://chatgpt.com/?q={q}', True),
    ('gemini', 'Gemini', 'https://gemini.google.com/app', False),
    ('perplexity', 'Perplexity', 'https://www.perplexity.ai/search?q={q}', True),
    ('google', 'Google', 'https://www.google.com/search?q={q}', True),
)
PROVIDER_MAP = {item[0]: item for item in PROVIDERS}
PROVIDER_IDS = frozenset(PROVIDER_MAP)
_PUBLIC_PROFILES = frozenset({'public', 'default', 'default user', 'all users'})
_USERS_DIR_RE = re.compile(
    # The profile name may hold spaces ("John Smith"): take up to four words when the same separator as the one
    # after "Users" follows them, and only the first word otherwise ("C:\Users\bob and docs/readme" is prose after
    # a bare profile path, not a profile called "bob and docs").
    r'(?:\\\\\?\\(?:UNC\\)?)?(?:[A-Za-z]:|\\\\[^\\/\s]+(?:[\\/][^\\/\s]+)?)[\\/]Users(?P<sep>[\\/])'
    r'(?P<name>[^\\/\s"\'<>|:;,\)\]\}]+(?: [^\\/\s"\'<>|:;,\)\]\}]+){0,3}(?=(?P=sep))|[^\\/\s"\'<>|:;,\)\]\}]+)',
    re.IGNORECASE,
)
MAX_URL_PROMPT = 1500


def redact_text(text: str) -> str:
    """Replace user profile paths or \\Users\\<name> segments anywhere in text with %USERPROFILE%."""
    if not text:
        return ''
    candidates = []
    for candidate in (os.environ.get('USERPROFILE'), os.path.expanduser('~')):
        if candidate and candidate != '~':
            candidates.append(candidate.rstrip('\\/'))
    result = text
    for home in sorted(set(candidates), key=len, reverse=True):
        # Match optional \\?\ prefix and either backslash or forward-slash separators.
        parts = [re.escape(part) for part in re.split(r'[\\/]+', home) if part]
        if not parts:
            continue
        pattern = re.compile(r'(?:\\\\\?\\)?' + r'[\\/]+'.join(parts) + r'(?=[\\/\s"\'<>|]|$)', re.IGNORECASE)
        result = pattern.sub('%USERPROFILE%', result)

    def _mask_user(match):
        if match.group('name').casefold() in _PUBLIC_PROFILES:
            return match.group(0)
        return '%USERPROFILE%'

    return _USERS_DIR_RE.sub(_mask_user, result)


def redact_path(path: str) -> str:
    """Replace the current user's profile path or \\Users\\<name> segment with %USERPROFILE%."""
    return redact_text(path)


def build_prompt(name: str, path: str, size_text: str, what: str = '', advice: str = '', reason: str = '') -> str:
    """Build a plain-language question about a file without exposing local usernames."""
    safe_path = redact_text(path)
    prompt = t(
        'askai.prompt',
        name=redact_text(name) or safe_path,
        path=safe_path,
        size=size_text or '—',
        what=redact_text(what) or t('askai.unknown'),
        advice=redact_text(advice) or t('askai.unknown'),
    )
    if reason:
        prompt += f'\n{redact_text(reason)}'
    return prompt


def default_provider() -> str:
    """Return the persisted web AI provider, defaulting to ChatGPT."""
    saved = i18n.read_settings().get('ai_provider')
    return saved if isinstance(saved, str) and saved in PROVIDER_IDS else DEFAULT_PROVIDER


def set_default_provider(provider: str) -> str:
    """Persist the user's preferred web AI provider."""
    if provider not in PROVIDER_IDS:
        raise ValueError(f'Unknown AI provider: {provider}')
    i18n.update_settings(ai_provider=provider)
    return provider


def provider_info(provider: str) -> tuple[str, bool]:
    """Return (display_label, supports_url_prefill) for a known web AI provider."""
    entry = PROVIDER_MAP.get(provider)
    if entry is None:
        raise ValueError(f'Unknown AI provider: {provider}')
    return entry[1], entry[3]


def provider_url(provider: str, prompt: str) -> str:
    """Build the HTTPS URL to open in the user's default browser."""
    entry = PROVIDER_MAP.get(provider)
    if entry is None:
        raise ValueError(f'Unknown AI provider: {provider}')
    template = entry[2]
    if '{q}' not in template:
        return template
    return template.format(q=urllib.parse.quote_plus(prompt[:MAX_URL_PROMPT]))
