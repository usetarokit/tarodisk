"""Exercise the installed Node bridge on an isolated Windows runner without scanning or cleaning."""
import json
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
cmd = sys.argv[1:] or ['node', str(root / 'mcp/index.js')]
messages = [
    dict(id=1, method='initialize', params=dict(protocolVersion='2025-06-18', capabilities={},
                                               clientInfo=dict(name='tarodisk-ci', version='1'))),
    dict(method='notifications/initialized'),
    dict(id=2, method='tools/list'),
    dict(id=3, method='tools/call', params=dict(name='overview', arguments={})),
]
payload = ''.join(json.dumps(dict(jsonrpc='2.0', **m)) + '\n' for m in messages)
run = subprocess.run(cmd, input=payload, stdout=subprocess.PIPE, encoding='utf-8', timeout=60, check=True)
responses = {r['id']: r['result'] for r in map(json.loads, run.stdout.splitlines())}
tools = {tool['name'] for tool in responses[2]['tools']}
if not responses[1]['serverInfo'] or not {'overview', 'what_changed', 'find_duplicates', 'cleanup_history'} <= tools:
    raise RuntimeError('Incomplete MCP handshake or tools list')
if responses[3].get('isError') or not json.loads(responses[3]['content'][0]['text'])['drives']:
    raise RuntimeError('No drives in overview')
print(f'MCP handshake, {len(tools)} tools and drive overview OK')
