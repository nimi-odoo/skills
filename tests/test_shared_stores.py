import json
import os
import subprocess
import sys
import unittest

from test_server_urls import SCRIPTS, TestScriptsCommon

PIN_URL = 'git@github.com:acme/edi.git'


class TestSharedStores(TestScriptsCommon):
    """A client project pinning `acme/edi` as a submodule it never initializes, with the shared bare store
    for that repo in $ODOO_BASE/repositories/acme/edi/.git, cloned from a stand-in for GitHub."""

    def setUp(self):
        super().setUp()
        self.env.update({'GIT_AUTHOR_NAME': 'Test', 'GIT_AUTHOR_EMAIL': 'test@example.com',
                         'GIT_COMMITTER_NAME': 'Test', 'GIT_COMMITTER_EMAIL': 'test@example.com'})
        self.base = os.path.join(self.root, 'base')
        self.env['ODOO_BASE'] = self.base
        self.github = os.path.join(self.root, 'github', 'acme', 'edi')
        self.git('init', '-q', '-b', '19.0', self.github)
        self.pin = self.commit_edi('PINNED')
        self.tip = self.commit_edi('TIP')
        self.store_root = os.path.join(self.base, 'repositories', 'acme', 'edi')
        self.store = os.path.join(self.store_root, '.git')
        self.git('clone', '-q', '--bare', self.github, self.store)
        self.git('-C', self.store, 'config', 'remote.origin.fetch', '+refs/heads/*:refs/remotes/origin/*')
        self.git('-C', self.store, 'fetch', '-q', 'origin')
        self.project = os.path.join(self.root, 'project')
        self.git('init', '-q', self.project)
        self.write(os.path.join(self.project, 'my_module', '__manifest__.py'),
                   "{'name': 'My module', 'version': '19.0.1.0', 'depends': ['edi_base']}")
        self.write(os.path.join(self.project, '.gitmodules'), f'[submodule "edi"]\n\tpath = edi\n\turl = {PIN_URL}\n')
        self.git('-C', self.project, 'add', '.')
        self.pin_project(self.pin)
        with open(self.env['ODOO_WORKSPACE_CONF'], 'a') as conf:
            conf.write(f'projects = {self.project}\n')

    def git(self, *args):
        return subprocess.run(['git', *args], env=self.env, check=True, capture_output=True, text=True).stdout.strip()

    def write(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w') as file:
            file.write(text)

    def commit_edi(self, marker):
        """A commit on GitHub's 19.0 whose edi_const.py holds marker; returns its sha."""
        self.write(os.path.join(self.github, 'edi_base', '__manifest__.py'), "{'name': 'EDI base'}")
        self.write(os.path.join(self.github, 'edi_const.py'), f'MARKER = {marker!r}\n')
        self.git('-C', self.github, 'add', '.')
        self.git('-C', self.github, 'commit', '-q', '-m', marker)
        return self.git('-C', self.github, 'rev-parse', 'HEAD')

    def pin_project(self, sha):
        """Commit sha as the project's edi pin, the way a pin is bumped without a submodule checkout."""
        self.git('-C', self.project, 'update-index', '--add', '--cacheinfo', f'160000,{sha},edi')
        self.git('-C', self.project, 'commit', '-q', '-m', f'pin edi {sha[:7]}')

    def run_script(self, name, *args):
        return subprocess.run([sys.executable, os.path.join(SCRIPTS, name), *args], env=self.env, cwd=self.root,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)

    def unpushed_commit(self):
        """A commit that exists nowhere GitHub or the store can see; returns its sha."""
        elsewhere = os.path.join(self.root, 'elsewhere')
        self.git('init', '-q', elsewhere)
        self.git('-C', elsewhere, 'commit', '-q', '--allow-empty', '-m', 'never pushed')
        return self.git('-C', elsewhere, 'rev-parse', 'HEAD')

    def snapshot(self, sha):
        return os.path.join(self.store_root, '.commit-snapshots', sha)

    def addons_paths(self):
        """The --addons-path of every odoo-bin command the script ran."""
        with open(os.path.join(self.state, 'odoo-bin.jsonl')) as log:
            calls = [json.loads(line) for line in log]
        self.assertTrue(calls, 'no odoo-bin command ran')
        return [next(arg.removeprefix('--addons-path=').split(',') for arg in argv
                     if arg.startswith('--addons-path=')) for argv in calls]

    def assert_serves_snapshot(self, sha, target, marker='PINNED'):
        """Every odoo-bin run loads edi from sha's snapshot, ahead of target, and the snapshot holds sha's code."""
        for paths in self.addons_paths():
            self.assertIn(self.snapshot(sha), paths)
            self.assertLess(paths.index(self.snapshot(sha)), paths.index(target))
        with open(os.path.join(self.snapshot(sha), 'edi_const.py')) as const:
            self.assertEqual(const.read(), f'MARKER = {marker!r}\n')
        self.assertTrue(os.path.isfile(os.path.join(self.snapshot(sha), 'edi_base', '__manifest__.py')))
        self.assertFalse(os.path.exists(os.path.join(self.snapshot(sha), '.git')))
        self.assertFalse(os.path.exists(os.path.join(target, 'edi', 'edi_const.py')), 'edi was checked out')

    def test_spin_serves_the_pinned_commit(self):
        """A developer spins up the client project: EDI loads from the commit the project pins, not the EDI tip."""
        self.script('spin.py', 'start', self.project, f'--name={self.name}', '--port=18369')
        self.assert_serves_snapshot(self.pin, self.project)

    def test_repro_serves_the_pinned_commit(self):
        """A developer serves a repro of the project's HEAD: its worktree loads EDI from the pinned snapshot."""
        self.script('repro.py', f'--repo={self.project}', '--ref=HEAD', '--serve', f'--name={self.name}',
                    '--port=18269')
        [worktree] = [entry.path for entry in os.scandir(os.path.join(self.root, 'tmp'))
                      if entry.name.startswith('19.0-')]
        self.assert_serves_snapshot(self.pin, worktree)

    def test_run_tests_runs_against_the_pinned_commit(self):
        """A developer runs the project's tests: EDI loads from the pinned snapshot, as Odoo.sh builds it."""
        self.script('run_tests.py', 'my_module', '--python', f'--custom-root={self.project}')
        self.assert_serves_snapshot(self.pin, self.project)

    def test_the_snapshots_folder_explains_itself(self):
        """Someone finds .commit-snapshots in the store: its README says what the folders are and that they can go."""
        self.script('spin.py', 'start', self.project, f'--name={self.name}', '--port=18369')
        with open(os.path.join(self.store_root, '.commit-snapshots', 'README.txt')) as readme:
            self.assertEqual(readme.read(), 'Read-only copies of the commits client repos pin as submodules; created '
                                            'by spin/repro/run_tests; safe to delete, recreated on demand.\n')

    def test_a_submodule_without_a_store_keeps_the_warning(self):
        """The project also pins a repo with no shared store: the server starts, warning that it isn't initialized."""
        with open(os.path.join(self.project, '.gitmodules'), 'a') as gitmodules:
            gitmodules.write('[submodule "other"]\n\tpath = other\n\turl = git@github.com:acme/other.git\n')
        self.git('-C', self.project, 'add', '.gitmodules')
        self.git('-C', self.project, 'update-index', '--add', '--cacheinfo', f'160000,{self.pin},other')
        self.git('-C', self.project, 'commit', '-q', '-m', 'pin other')
        result = self.run_script('spin.py', 'start', self.project, f'--name={self.name}', '--port=18369')
        self.assertFalse(result.returncode, result.stdout + result.stderr)
        self.assert_serves_snapshot(self.pin, self.project)
        warnings = [line for line in result.stderr.splitlines() if line.startswith('WARNING: submodules not initialized')]
        self.assertEqual(len(warnings), 1, result.stderr)
        self.assertIn(': other.', warnings[0])

    def test_a_relative_submodule_url_finds_the_store(self):
        """The project names its submodule relative to its own GitHub repo: EDI still loads from the pinned snapshot."""
        self.git('-C', self.project, 'remote', 'add', 'origin', 'git@github.com:acme/project.git')
        self.write(os.path.join(self.project, '.gitmodules'), '[submodule "edi"]\n\tpath = edi\n\turl = ../edi.git\n')
        self.git('-C', self.project, 'add', '.gitmodules')
        self.git('-C', self.project, 'commit', '-q', '-m', 'relative edi url')
        self.script('spin.py', 'start', self.project, f'--name={self.name}', '--port=18369')
        self.assert_serves_snapshot(self.pin, self.project)

    def test_a_submodule_not_yet_committed_is_left_out(self):
        """A developer stages a new submodule without committing it: the server starts, warning it isn't initialized."""
        with open(os.path.join(self.project, '.gitmodules'), 'a') as gitmodules:
            gitmodules.write(f'[submodule "staged"]\n\tpath = staged\n\turl = {PIN_URL}\n')
        self.git('-C', self.project, 'add', '.gitmodules')
        self.git('-C', self.project, 'update-index', '--add', '--cacheinfo', f'160000,{self.tip},staged')
        result = self.run_script('spin.py', 'start', self.project, f'--name={self.name}', '--port=18369')
        self.assertFalse(result.returncode, result.stdout + result.stderr)
        self.assert_serves_snapshot(self.pin, self.project)
        warnings = [line for line in result.stderr.splitlines() if line.startswith('WARNING: submodules not initialized')]
        self.assertEqual(len(warnings), 1, result.stderr)
        self.assertIn(': staged.', warnings[0])

    def test_a_pin_the_store_has_is_served_without_fetching(self):
        """The store already has the pinned commit: the run extracts it without reaching GitHub."""
        fetched = os.stat(os.path.join(self.store, 'FETCH_HEAD')).st_mtime_ns
        self.script('run_tests.py', 'my_module', '--python', f'--custom-root={self.project}')
        self.assert_serves_snapshot(self.pin, self.project)
        self.assertEqual(os.stat(os.path.join(self.store, 'FETCH_HEAD')).st_mtime_ns, fetched, 'the store fetched')

    def test_a_pin_newer_than_the_store_is_fetched(self):
        """The project pins an EDI commit pushed after the store's last fetch: the run fetches it and serves it."""
        new = self.commit_edi('NEW')
        self.pin_project(new)
        self.script('run_tests.py', 'my_module', '--python', f'--custom-root={self.project}')
        self.assert_serves_snapshot(new, self.project, marker='NEW')

    def test_a_second_worktree_on_the_same_pin_reuses_the_snapshot(self):
        """Two worktrees of the project pin the same new EDI commit: only the first run fetches and extracts it."""
        new = self.commit_edi('NEW')
        self.pin_project(new)
        self.script('run_tests.py', 'my_module', '--python', f'--custom-root={self.project}')
        fetched = os.stat(os.path.join(self.store, 'FETCH_HEAD')).st_mtime_ns
        # Any extraction adds and removes a folder in .commit-snapshots, which moves its mtime.
        extracted = os.stat(os.path.dirname(self.snapshot(new))).st_mtime_ns
        second = os.path.join(self.root, 'project-2')
        self.git('-C', self.project, 'worktree', 'add', '-q', '--detach', second, 'HEAD')
        os.remove(os.path.join(self.state, 'odoo-bin.jsonl'))
        self.script('run_tests.py', 'my_module', '--python', f'--custom-root={second}')
        self.assert_serves_snapshot(new, second, marker='NEW')
        self.assertEqual(os.stat(os.path.join(self.store, 'FETCH_HEAD')).st_mtime_ns, fetched, 'the store fetched again')
        self.assertEqual(os.stat(os.path.dirname(self.snapshot(new))).st_mtime_ns, extracted, 'the pin was extracted again')

    def test_a_pin_missing_from_github_stops_the_server(self):
        """The project pins an EDI commit never pushed: the server doesn't start, and the error names the commit."""
        missing = self.unpushed_commit()
        self.pin_project(missing)
        result = self.run_script('spin.py', 'start', self.project, f'--name={self.name}', '--port=18369')
        self.assertTrue(result.returncode, result.stdout)
        failed = [line for line in result.stdout.splitlines() if line.startswith('>>> FAILED: ')]
        self.assertEqual(len(failed), 1, result.stdout + result.stderr)
        self.assertIn(missing, failed[0])
        self.assertIn(self.store, failed[0])
        self.assertFalse(os.path.exists(os.path.join(self.state, 'pids')), 'a server started')

    def test_a_failed_fetch_stops_the_server(self):
        """In a sandbox with no GitHub keys, the project pins a commit the store lacks: the server doesn't start,
        and the error names the pin and the fetch to run where the keys are."""
        new = self.commit_edi('NEW')
        self.pin_project(new)
        self.git('-C', self.store, 'remote', 'set-url', 'origin', os.path.join(self.root, 'unreachable'))
        result = self.run_script('spin.py', 'start', self.project, f'--name={self.name}', '--port=18369')
        self.assertTrue(result.returncode, result.stdout)
        failed = [line for line in result.stdout.splitlines() if line.startswith('>>> FAILED: ')]
        self.assertEqual(len(failed), 1, result.stdout + result.stderr)
        self.assertIn(new, failed[0])
        self.assertIn(f'git -C {self.store} fetch origin', failed[0])
        self.assertFalse(os.path.exists(os.path.join(self.state, 'pids')), 'a server started')

    def test_offline_opt_in_falls_back_to_the_version_branch(self):
        """Working offline on purpose, with a pin the store lacks: the server runs the store's 19.0 and warns
        which pin it replaced."""
        new = self.commit_edi('NEW')
        self.pin_project(new)
        self.git('-C', self.store, 'remote', 'set-url', 'origin', os.path.join(self.root, 'unreachable'))
        self.env['ODOO_PIN_FALLBACK'] = '1'
        result = self.run_script('spin.py', 'start', self.project, f'--name={self.name}', '--port=18369')
        self.assertFalse(result.returncode, result.stdout + result.stderr)
        self.assert_serves_snapshot(self.tip, self.project, marker='TIP')
        warnings = [line for line in result.stderr.splitlines() if line.startswith('WARNING:') and new in line]
        self.assertEqual(len(warnings), 1, result.stderr)


if __name__ == '__main__':
    unittest.main()
