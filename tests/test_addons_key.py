import json
import os
import subprocess
import unittest

from test_server_urls import TestScriptsCommon


class TestAddonsKey(TestScriptsCommon):
    """A workspace conf whose [19.0] section lists a dev addons folder under `addons`, and a server-wide dev
    module under `server_wide_modules`."""

    def setUp(self):
        super().setUp()
        self.dev_addons = os.path.join(self.root, 'dev-addons')
        os.makedirs(os.path.join(self.dev_addons, 'dev_base'))
        self.project = os.path.join(self.root, 'project')
        os.makedirs(os.path.join(self.project, 'my_module'))
        with open(os.path.join(self.project, 'my_module', '__manifest__.py'), 'w') as manifest:
            manifest.write("{'name': 'My module', 'version': '19.0.1.0'}")
        git = ['git', '-C', self.project, '-c', 'user.name=Test', '-c', 'user.email=test@example.com']
        subprocess.run([*git, 'init', '-q'], check=True)
        subprocess.run([*git, 'add', '.'], check=True)
        subprocess.run([*git, 'commit', '-q', '-m', 'start'], check=True)
        with open(self.env['ODOO_WORKSPACE_CONF'], 'a') as conf:
            conf.write(f'projects = {self.project}\naddons = {self.dev_addons}\n'
                       'server_wide_modules = base, rpc,web,dev_edi_guard\n')

    def odoo_calls(self):
        """The argv of every odoo-bin command the script ran."""
        with open(os.path.join(self.state, 'odoo-bin.jsonl')) as log:
            calls = [json.loads(line) for line in log]
        self.assertTrue(calls, 'no odoo-bin command ran')
        return calls

    def addons_paths(self):
        """The --addons-path of every odoo-bin command the script ran."""
        return [next(arg.removeprefix('--addons-path=').split(',') for arg in argv
                     if arg.startswith('--addons-path=')) for argv in self.odoo_calls()]

    def loads(self):
        """The --load options of every odoo-bin command the script ran."""
        return [[arg for arg in argv if arg.startswith('--load')] for argv in self.odoo_calls()]

    def assert_dev_addons_before_target(self, target):
        for paths in self.addons_paths():
            self.assertIn(self.dev_addons, paths)
            self.assertLess(paths.index(self.dev_addons), paths.index(target))

    def test_spin_serves_with_the_addons_key(self):
        """A developer spins up their project: the dev addons are on every odoo-bin run, ahead of the project, and
        the server-wide modules are loaded."""
        self.script('spin.py', 'start', self.project, f'--name={self.name}', '--port=18369')
        self.assert_dev_addons_before_target(self.project)
        for loads in self.loads():
            self.assertEqual(loads, ['--load=base,rpc,web,dev_edi_guard'])

    def test_repro_serves_with_the_addons_key(self):
        """A developer serves a repro of their project's HEAD: the dev addons are on every odoo-bin run, and the
        server-wide modules are loaded."""
        self.script('repro.py', f'--repo={self.project}', '--ref=HEAD', '--serve', f'--name={self.name}',
                    '--port=18269')
        [worktree] = [entry.path for entry in os.scandir(os.path.join(self.root, 'tmp'))
                      if entry.name.startswith('19.0-')]
        self.assert_dev_addons_before_target(worktree)
        for loads in self.loads():
            self.assertEqual(loads, ['--load=base,rpc,web,dev_edi_guard'])

    def test_run_tests_leaves_the_addons_key_out(self):
        """A developer runs their module's tests: the addons path and loaded modules match Odoo.sh, with no dev
        addons."""
        self.script('run_tests.py', 'my_module', '--python', f'--custom-root={self.project}')
        for paths in self.addons_paths():
            self.assertNotIn(self.dev_addons, paths)
            self.assertIn(self.project, paths)
        for loads in self.loads():
            self.assertEqual(loads, [])


if __name__ == '__main__':
    unittest.main()
