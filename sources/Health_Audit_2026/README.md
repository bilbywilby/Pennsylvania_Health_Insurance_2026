# archive-by-keyword

Find files and directories related to a topic scattered across a large,
messy home directory, and consolidate them into `~/ARCHIVE/<domain>/`
without touching the originals. One engine (`archive-by-keyword.sh`),
swappable domain definitions (`profiles/*.profile`).

Originally built to consolidate Pennsylvania health-insurance research
files scattered across a home directory that also holds a dozen unrelated
projects — where directory names alone were too unreliable to key off of.

## Requirements

- bash >= 4 (uses `mapfile`)
- GNU `find` and GNU `grep` (uses `-regextype posix-extended` and
  `--exclude-dir`). Termux, Debian, and most Linux distros ship these by
  default. On macOS: `brew install findutils grep`, then invoke via
  `gfind`/`ggrep` or put coreutils ahead of `/usr/bin` on `PATH`.
- Optionally the `gh` CLI, authenticated, for phase 4 (cross-checking
  local git repos against your GitHub repo list). Everything else works
  without it.

The script checks for both bash 4+ and GNU find/grep at startup and exits
with a clear message rather than failing partway through with a cryptic
`find: unknown predicate` error.

## Usage

```bash
chmod +x archive-by-keyword.sh
./archive-by-keyword.sh profiles/health-insurance.profile.example          # dry run
./archive-by-keyword.sh profiles/health-insurance.profile.example --apply  # copies
```

Dry run writes a report to `~/ARCHIVE/<domain>/reports/` and copies
nothing. `--apply` additionally copies matches into
`~/ARCHIVE/<domain>/dirs/` and `~/ARCHIVE/<domain>/files/`, mirroring each
match's original path relative to `$HOME` so two differently-located
matches that happen to share a basename never collide or nest into each
other. Everything is `cp`, never `mv` — originals are untouched; clean them
up yourself once you've verified the archive.

## Writing a profile

Copy `profiles/TEMPLATE.profile.example` to
`~/.archive-profiles/<domain>.profile` and fill in:

| Variable | Required | Used by |
|---|---|---|
| `DOMAIN` | yes | archive path, report filename, log headers |
| `KEYWORDS` | yes | phase 2, `grep -E` against file contents |
| `DIR_NAME_PATTERN` | yes | phase 1, `find -iregex` against directory paths |
| `GH_FILTER` | no (defaults to `DOMAIN`) | phase 4, `grep -iE` against `gh repo list` |
| `EXTRA_EXCLUDE_DIRS` | no | appended to the engine's built-in exclusion list |

A new domain is just this file — no engine changes needed.

## What it does

1. **Phase 1** — directory names matching `DIR_NAME_PATTERN`, whole
   directories.
2. **Phase 2** — file contents matching `KEYWORDS`, individual files
   (skips anything already covered by a phase-1 directory match).
3. **Phase 3** — every local git repo + its `origin` remote URL.
4. **Phase 4** — if `gh` is installed and authenticated, cross-references
   phase 3 against `gh repo list`, filtered by `GH_FILTER`, to help spot
   which related repos are public on GitHub.

## Design notes (why it's built this way)

Two bugs surfaced during development that are worth knowing about if
you're modifying this — see `CHANGELOG.md` for the full history:

- **No `set -e`, on purpose.** `grep`/`find` returning exit 1 for "no
  matches" is expected control flow here, not an error. `set -e` also
  interacts badly with bash's post-increment arithmetic (`((i++))` returns
  exit status 1 when `i` was `0`, killing the script on the very first
  increment) — a real footgun, not a hypothetical one.
- **No `{ ...; } | tee`.** Wrapping a block of `mapfile` calls in a piped
  compound command puts the whole block in a subshell, so any arrays
  populated inside it vanish once the block exits — before `--apply` can
  use them. The engine uses a `log()` helper (`printf | tee -a`) per line
  instead, keeping every `mapfile` in the main shell process.
- **The report file lives under `$ARCHIVE_DIR/reports/`**, not `$HOME`
  directly — `ARCHIVE` is already excluded from both the `find` and `grep`
  passes, so a domain whose keywords happen to overlap its own report
  header text can't match its own in-progress report.
- **Directory copies mirror their source path** relative to `$HOME` rather
  than flattening to `basename`, so two matched directories with the same
  name in different locations don't overwrite or nest into each other.

## Testing

```bash
tests/run_tests.sh
```

Builds a throwaway fixture, runs the engine against it in both dry-run and
`--apply` mode, and asserts the specific behaviors above (collision
safety, self-contamination, exclusion parity) rather than just checking
the exit code. Run this after any engine change.

## License

MIT — see `LICENSE`.
