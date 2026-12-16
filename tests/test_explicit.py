"""Explicit tools work without a host hook, network or user notes."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
import test_memory_use as base


class Explicit(unittest.TestCase):
    def setUp(self):
        self.repo = base.SyncTest()
        self.repo.setUp()
        self.addCleanup(self.repo.tearDown)
        self.cli = [sys.executable, str(base.mu.TOOL_ROOT / 'scripts/memory_use.py')]
        self.env = {**os.environ, 'MEMORY_USE_DIR': str(self.repo.a),
                    'MEMORY_USE_CONFIG_DIR': str(self.repo.home / 'config'),
                    'MEMORY_USE_STATE_DIR': str(self.repo.home / 'state'),
                    'MEMORY_USE_SECRETS': str(self.repo.home / 'known'),
                    'MEMORY_USE_SECRET_HASHES': str(self.repo.home / 'hashes')}

    def run_cli(self, *args, data=None):
        return subprocess.run([*self.cli, *args], env=self.env, text=True, capture_output=True,
                              input=data, timeout=20)

    def test_stdio_round_trip(self):
        requests = [('initialize', {}), ('tools/list', {}),
                    ('tools/call', {'name':'memory_note', 'arguments':{'title':'Fjord', 'body':'Fjord uses port 8300'}}),
                    ('tools/call', {'name':'memory_recall', 'arguments':{'query':'Fjord'}}),
                    ('tools/call', {'name':'memory_read', 'arguments':{'path':'README.md'}}),
                    ('tools/call', {'name':'memory_sync'}),
                    ('tools/call', {'name':'memory_read', 'arguments':{'path':'../README.md'}})]
        payload = ''.join(json.dumps({'jsonrpc':'2.0','id':i,'method':method,'params':params})+'\n'
                          for i,(method,params) in enumerate(requests))
        p = self.run_cli('mcp', data=payload)
        self.assertEqual(p.returncode, 0, p.stderr)
        rows = [json.loads(line)['result'] for line in p.stdout.splitlines()]
        self.assertEqual([t['annotations']['readOnlyHint'] for t in rows[1]['tools']], [True,True,True,False,False])
        self.assertIn('committed', rows[2]['content'][0]['text'])
        self.assertIn('8300', rows[3]['content'][0]['text'])
        self.assertIn('# notes', rows[4]['content'][0]['text'])
        self.assertIn('synced', rows[5]['content'][0]['text'])
        self.assertEqual(self.repo.head(self.repo.a), self.repo.remote_head(self.repo.bare))
        self.assertTrue(rows[6]['isError'])

    def test_cli_recall_and_secret_refusal(self):
        Path(self.env['MEMORY_USE_SECRETS']).write_text('fixturesecretvalue\n')
        original = self.repo.head(self.repo.a)
        bad = self.run_cli('note','--title','unsafe','--body','fixturesecretvalue')
        self.assertNotEqual(bad.returncode, 0)
        self.assertNotIn('fixturesecretvalue', bad.stderr)
        self.assertFalse((self.repo.a / 'inbox').exists())
        self.assertEqual(self.run_cli('note','--title','Fjord','--body','Fjord on port 8300').returncode, 0)
        self.assertEqual(self.repo.remote_head(self.repo.bare), original)
        self.assertTrue(json.loads(self.run_cli('recall','Fjord','--json').stdout)['found'])
