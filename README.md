# skills

Claude Code skills for working on Odoo projects locally.

| Skill | What it does |
|---|---|
| `/setup-nimi-skills` | Finds the local Odoo checkouts, Enterprise checkouts, venvs and project repos, confirms them, and writes the workspace conf the other skills read. Run it once before the other skills. |
| `/reprodoo` | Reproduces an Odoo bug against a branch's exact code, in `odoo-bin shell` for Python errors or a local server plus Chrome for UI errors. See [its README](skills/reprodoo/README.md). |
| `/spin-db` | Spins up a local server with a database of its own for the workflow being discussed: installs the modules, seeds the records with a data generator (one the user supplies, a saved one, or one it writes and offers to save), and hands over a URL and walkthrough. Serves the worktree live, so edits show up. |

## Install

The skills can be installed in two ways. Only one is needed; installing both makes every skill appear twice.

### Plugin

Managed by Claude Code and updated with `/plugin update`.

```
/plugin marketplace add nimi-odoo/skills
/plugin install nimi-skills@nimi
```

- Installed and updated from inside Claude Code, with no clone or shell script
- Skills are namespaced (`/nimi-skills:reprodoo`), so they never clash with existing skills of the same name
- Only released versions are installed

### Clone and link

Plain files, updated with `git pull`.

```bash
git clone https://github.com/nimi-odoo/skills.git
cd skills
./link-skills.sh
```

- Updates are a `git pull`
- Skills keep their short names (`/reprodoo`)

`link-skills.sh` symlinks each skill into `~/.claude/skills`. A skill whose name is already taken there is skipped, never replaced. `./link-skills.sh --unlink` removes the links.

### Then

Run `/setup-nimi-skills`. It asks where the Odoo checkouts are kept (a folder is enough; it finds the rest), presents what it found, and writes only after confirmation:
- the conf, at a chosen location
- a short `## nimi-skills` section in `~/.claude/CLAUDE.md` recording where the conf is

## Requirements

- Python 3.10+ as `python3` (the scripts use only the standard library)
- PostgreSQL client tools (`psql`, `dropdb`) that reach the server with no extra flags, via `PGHOST`/`PGUSER` in the shell if needed
- Chrome, for browser repros and JS tests
- Browser repros use the Claude in Chrome extension

## The workspace conf

One section per Odoo version; see [`odoo-workspace.conf.example`](odoo-workspace.conf.example). Each version needs its own Odoo and Enterprise checkout, as a separate clone or a git worktree. Scripts take the conf as `--conf=PATH` or from `$ODOO_WORKSPACE_CONF`.

Each run picks a version and prints which one and why, e.g. `Odoo 19.0 (__manifest__ versions)`:

1. `--odoo-version=19.0`, if passed
2. The section whose `community` or `enterprise` checkout contains the target
3. The target's `__manifest__.py` versions (`19.0.1.2.0` → `[19.0]`) and branch name (`19.0-fix-foo`, `saas-19.1-bar`)
4. The only section, when just one is configured

Otherwise the run stops and lists what it found instead of guessing: no version in either place, modules declaring several versions, manifests and branch name disagreeing, or a version the conf has no section for.

A section's optional `addons` key lists extra addons folders, such as local dev modules (any password logs in, no expired-subscription block). `spin.py` and `repro.py` put them on the addons path, ahead of the target; `run_tests.py` leaves them out, so tests run on the addons Odoo.sh has. Its optional `server_wide_modules` key goes to the same two scripts' servers as `--load` (list `base,rpc,web` too, since it replaces Odoo's default), for a dev module that must be active on every database the server opens, such as an outbound EDI guard.

## Scripts

Shared by the skills, in `scripts/`. They also work by hand.

| Script | Use |
|---|---|
| `repro.py` | Run a bug script in `odoo-bin shell`, or serve HTTP for browser repros |
| `run_tests.py` | `run_tests.py MODULE[,MODULE...]\|all [Test.method] [--python\|--js] [--fresh] [--custom-root=PATH]`: Python and JS tests for any number of modules in one run, or one suite with `--python` / `--js`. JS tests use Hoot, which arrived in Odoo 18.0; on earlier versions only the Python tests run, and the output says the JS tests were skipped |
| `spin.py` | `spin.py start\|seed\|generators\|list\|stop\|cleanup`: serve a worktree (or Community/Enterprise only) against its own database, run data generators against it, and clean it up |
| `odoo_workspace.py` | The conf, version picking, database naming, and `find` for setup |

## Databases

The scripts reuse their databases between runs:

| Name | Made by | Holds |
|---|---|---|
| `odoo-repro-<name>` | `repro.py` | One bug's setup. `<name>` is a short slug for what's being reproduced, picked by the skill |
| `odoo-tests-<repo>-<branch>` | `run_tests.py` | Every module tested on that branch so far; new ones are installed on the run that asks for them |
| `odoo-spin-<name>` | `spin.py` | One workflow's modules and seeded records. `<name>` is a short slug for the workflow, picked by the skill |

Each database is tagged with the code it was built from (repo and branch, or for spins the version and served folder). When a name is already taken by a database built from other code, the script uses `<name>-2`, `-3`, … and says so. Names are cut to Postgres' 63-byte limit, ending in a short hash when cut.

To reset databases:
- `--fresh`, on any of the scripts, drops the database for that run and builds it again, e.g. after a branch removes a module.
- `run_tests.py --cleanup` drops every `odoo-tests-*` database at once. Repro databases are dropped one at a time with `dropdb odoo-repro-<name>`, and spins with `spin.py cleanup --name=<name>`, which also stops the server and removes the filestore.

## Ports

| Server | Default port | Changed with |
|---|---|---|
| An Odoo started by hand for development | 8069 | |
| `run_tests.py` | 8169 | `ODOO_TEST_PORT` |
| `repro.py --serve` | 8269 | `--port` |
| `spin.py start` | 8369 | `--port` |

The defaults differ so all of them can run at the same time. When a script's port is already taken, for example by a second repro, it uses the next free one and prints which.

Each server opens at a hostname of its own, `http://<db>.<domain>:<port>/web`, so its login cookie doesn't clash with other servers. The domain is `ODOO_URL_DOMAIN`, default `localhost`; an obox container sets it to its `<name>.oarc` domain, which the Mac browser reaches.

## Submodules from shared stores

A project's git submodules go on the addons path the way Odoo.sh puts them there. A submodule left uninitialized loads from a shared store instead, when `$ODOO_BASE/repositories/<org>/<name>/.git` is a bare clone of the `<org>/<name>` its `.gitmodules` URL names. The scripts read the commit the target's `HEAD` pins (`git ls-tree HEAD <path>`), extract it once into `<store root>/.commit-snapshots/<sha>/` with `git archive`, and put that folder on the addons path ahead of the target. So every server runs exactly the submodule commit Odoo.sh builds for the same project commit, and worktrees on the same pin share one snapshot.

A pin the store lacks gets one `git fetch origin`. A pin still missing after that was never pushed, and the run stops naming the store and commit. When the fetch itself fails, for example in a sandbox with no GitHub keys, the run stops too, naming the `git -C <store> fetch origin` to run where the keys are; the store is shared, so the next start finds the pin. Working offline on purpose, `ODOO_PIN_FALLBACK=1` serves the store's `origin/<version>` instead, with a warning naming the pin it replaced. Snapshots hold no `.git`, so git and editors see them as part of the store, never as repos of their own. Uninitialized submodules with no store are left out, with a warning.

`repro.py` checks out only the submodules no store serves. To keep a stray `git submodule update --init` from checking out store-backed ones, set `submodule.<name>.update = none` in the project's repo config.

## Data generators

`/spin-db` seeds its databases with generators: Python files run in `odoo-bin shell` with `env` as a global. The first line of the docstring says what one creates, `seed_args()` (from `spin.py`) reads its `key=value` arguments, and it's safe to run twice. Keep the ones worth reusing in folders listed under the version's `generators` key in the conf; `spin.py generators` lists them.

## Tests

The tests run the scripts' command lines against a stub `odoo-bin` and `psql` and a throwaway conf, so they need no Odoo checkout or Postgres:

```sh
python3 -m unittest discover -s tests
```
