import os
import subprocess
import sys
import unittest


class CoreRuntimeImportsTests(unittest.TestCase):
    def test_core_services_use_shared_primitives_without_legacy_runtime(self):
        code = '''
import sys
from tempfile import TemporaryDirectory
for name in ('legacy', 'engine', 'model_api', 'gateways', 'subscriptions'):
    sys.modules[f'ai_union.{name}'] = None
from ai_union.console import Console
from ai_union.server import Server
from ai_union.tool_roundtrip import complete_tool_call
with TemporaryDirectory() as root:
    app = Console(root)
    server = Server(app)
    try:
        session = app.identity.setup(None, 'owner', 'controlled-password', False)
        token = session['token']
        receipt = app.command(token, {'id':'create-core', 'kind':'create_v1', 'organization_id':None,
            'base_version':None, 'data':{'name':'Core', 'goal':'Retain history', 'board_name':'Owner',
            'charter':{'text':'Test charter', 'allowed_operations':[], 'allowed_tools':[],
                'reserved_matters':[], 'board_can_amend':True},
            'resources':{'max_calls':2, 'timeout_seconds':30}}})
        assert receipt['status'] == 'succeeded', receipt
        au_id = receipt['organization_id']
        assert app.work.read(token, au_id)['works'] == []
        assert app.session_info(token)['organizations'][0]['id'] == au_id
        with app.read_catalog() as cx:
            assert not cx.execute("SELECT 1 FROM sqlite_master WHERE name IN ('gateways', 'subscription_commands')").fetchone()
    finally:
        server.server_close()
        app.close()
message = {'tool_calls': [{'id': 'call-1', 'type': 'function', 'function': {
    'name': 'read_document', 'arguments': '{"path":"notes.md"}'}}]}
assert complete_tool_call(message, 'read_document', {'path': 'notes.md'})['id'] == 'call-1'
'''
        env = os.environ.copy()
        for name in ('UNION_MODELD_CONFIG', 'UNION_SUBSCRIPTION_AUTH_FILE', 'UNION_SUBSCRIPTION_V2_AUTH_FILE'):
            env.pop(name, None)
        result = subprocess.run([sys.executable, '-c', code], capture_output=True,
                                text=True, encoding='utf-8', timeout=20, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
