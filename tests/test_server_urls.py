import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(REPO, 'scripts')
STUBS = os.path.join(REPO, 'tests', 'stubs')


class TestScriptsCommon(unittest.TestCase):
    """A throwaway workspace: a conf whose Community holds a stub odoo-bin, and a stub psql on PATH."""

    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix='nimi-skills-test-'))
        self.addCleanup(shutil.rmtree, self.root)
        self.state = os.path.join(self.root, 'stub')
        community = os.path.join(self.root, 'odoo')
        os.makedirs(self.state)
        os.makedirs(os.path.join(community, 'addons'))
        os.symlink(os.path.join(STUBS, 'odoo-bin'), os.path.join(community, 'odoo-bin'))
        conf = os.path.join(self.root, 'odoo-workspace.conf')
        with open(conf, 'w') as file:
            file.write(f'[19.0]\ncommunity = {community}\npython = {sys.executable}\n')
        self.addCleanup(self.stop_servers)
        self.env = {key: value for key, value in os.environ.items() if key != 'ODOO_URL_DOMAIN'}
        self.env.update({
            'PATH': f'{STUBS}{os.pathsep}{os.environ["PATH"]}',
            'ODOO_WORKSPACE_CONF': conf,
            'ODOO_DEV_LOG_DIR': self.state,
            'CLAUDE_JOB_DIR': self.root,
            'STUB_STATE': self.state,
        })
        # A name of its own, so a real server on this machine never collides with the test's.
        self.name = f'url{os.getpid()}'

    def stop_servers(self):
        pids = os.path.join(self.state, 'pids')
        if not os.path.exists(pids):
            return
        with open(pids) as file:
            running = file.read().split()
        for pid in running:
            try:
                os.kill(int(pid), signal.SIGKILL)
            except ProcessLookupError:
                pass

    def script(self, name, *args):
        result = subprocess.run(
            [sys.executable, os.path.join(SCRIPTS, name), *args], env=self.env, cwd=self.root,
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
        if result.returncode:
            self.fail(f'{name} {" ".join(args)} exited {result.returncode}:\n{result.stdout}{result.stderr}')
        return result.stdout

    def ready_url(self, output):
        lines = [line for line in output.splitlines() if line.startswith('>>> READY: ')]
        self.assertEqual(len(lines), 1, output)
        return lines[0].removeprefix('>>> READY: ').split()[0]

    def served_argv(self):
        with open(os.path.join(self.state, 'odoo-bin.jsonl')) as log:
            served = [argv for argv in map(json.loads, log) if any(a.startswith('--http-port=') for a in argv)]
        self.assertEqual(len(served), 1)
        return served[0]


class TestSpinUrls(TestScriptsCommon):

    def test_spin_prints_a_localhost_url_by_default(self):
        """On the Mac, with no domain set, the spin opens at `<db>.localhost`."""
        output = self.script('spin.py', 'start', f'--name={self.name}', '--port=18369')
        self.assertRegex(self.ready_url(output), rf'^http://odoo-spin-{self.name}\.localhost:\d+/web$')

    def test_spin_prints_a_url_on_the_configured_domain(self):
        """In the container, ODOO_URL_DOMAIN=ws1.oarc makes the spin open at `<db>.ws1.oarc`."""
        self.env['ODOO_URL_DOMAIN'] = 'ws1.oarc'
        output = self.script('spin.py', 'start', f'--name={self.name}', '--port=18369')
        self.assertRegex(self.ready_url(output), rf'^http://odoo-spin-{self.name}\.ws1\.oarc:\d+/web$')

    def test_spin_list_shows_running_servers_on_the_configured_domain(self):
        """`spin.py list` gives each running spin the same `<db>.ws1.oarc` URL its start printed."""
        self.env['ODOO_URL_DOMAIN'] = 'ws1.oarc'
        url = self.ready_url(self.script('spin.py', 'start', f'--name={self.name}', '--port=18369'))
        self.assertIn(f'  odoo-spin-{self.name}: {url} (pid ', self.script('spin.py', 'list'))


class TestReproUrls(TestScriptsCommon):

    def setUp(self):
        super().setUp()
        self.project = os.path.join(self.root, 'project')
        os.makedirs(self.project)
        git = ['git', '-C', self.project, '-c', 'user.name=Test', '-c', 'user.email=test@example.com']
        subprocess.run([*git, 'init', '-q'], check=True)
        subprocess.run([*git, 'commit', '-q', '--allow-empty', '-m', 'start'], check=True)

    def serve(self):
        return self.ready_url(self.script('repro.py', self.project, '--serve', f'--name={self.name}', '--port=18269'))

    def test_repro_prints_a_localhost_url_by_default(self):
        """On the Mac, with no domain set, the repro server opens at `<db>.localhost`."""
        self.assertRegex(self.serve(), rf'^http://odoo-repro-{self.name}\.localhost:\d+/web$')

    def test_repro_prints_a_url_on_the_configured_domain(self):
        """In the container, ODOO_URL_DOMAIN=ws1.oarc makes the repro server open at `<db>.ws1.oarc`."""
        self.env['ODOO_URL_DOMAIN'] = 'ws1.oarc'
        self.assertRegex(self.serve(), rf'^http://odoo-repro-{self.name}\.ws1\.oarc:\d+/web$')

    def test_db_filter_selects_the_served_db_for_a_multi_label_host(self):
        """A browser request for `<db>.ws1.oarc:<port>` lands on the repro's database and no other."""
        self.env['ODOO_URL_DOMAIN'] = 'ws1.oarc'
        host = self.serve().removeprefix('http://').partition('/')[0]
        argv = self.served_argv()
        db = argv[argv.index('-d') + 1]
        db_filter = next(arg.removeprefix('--db-filter=') for arg in argv if arg.startswith('--db-filter='))
        dbs = [db, f'{db}-2', 'ws1', 'oarc', f'odoo-spin-{self.name}']
        self.assertEqual(odoo_db_filter(db_filter, dbs, host), [db])


def odoo_db_filter(db_filter, dbs, host):
    """The databases Odoo exposes to a request for host, as odoo.http.db_filter computes them."""
    host = host.partition(':')[0]
    if host.startswith('www.'):
        host = host[4:]
    domain = host.partition('.')[0]
    pattern = re.compile(db_filter.replace('%h', re.escape(host)).replace('%d', re.escape(domain)))
    return [db for db in dbs if pattern.match(db)]


if __name__ == '__main__':
    unittest.main()
