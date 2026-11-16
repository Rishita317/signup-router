#!/usr/bin/env python3
"""Start the signup router: python3 start.py [ask|chat|route|sql|check|setup|pack] ...

The first run creates .venv and installs DuckDB. If that is not possible (no network access to PyPI, no
venv support, an unsupported platform), it falls back to Python's built-in SQLite so the exercise still
runs with the same data, page and handler. `python3 start.py setup` retries DuckDB.
"""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
FAILED_MARKER = ROOT / ".cache" / "duckdb-setup-failed"
DUCKDB_VERSION = "1.4.5"
INSTALL_BUDGET_SECONDS = 120


def venv_python() -> Path:
    return VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def has_duckdb(python: Path) -> bool:
    if not python.exists():
        return False
    probe = subprocess.run(
        [str(python), "-c", f"import duckdb, sys; sys.exit(duckdb.__version__ != '{DUCKDB_VERSION}')"],
        capture_output=True)
    return probe.returncode == 0


def install_duckdb() -> str:
    """Create .venv and install DuckDB. Returns an empty string on success, else the reason."""
    python = venv_python()
    print("Setting up: creating .venv and installing DuckDB (usually under a minute)...", flush=True)
    try:
        if not python.exists():
            import venv
            venv.EnvBuilder(with_pip=True, symlinks=os.name != "nt").create(str(VENV))
        subprocess.run(
            [str(python), "-m", "pip", "install", "--disable-pip-version-check", "--quiet",
             "--only-binary=:all:", "--retries", "1", "--timeout", "15", f"duckdb=={DUCKDB_VERSION}"],
            check=True, timeout=INSTALL_BUDGET_SECONDS,
        )
    except Exception as exc:  # any failure here should fall back, not stop the candidate
        return str(exc) or type(exc).__name__
    return "" if has_duckdb(python) else "DuckDB did not import after installing"


def prepare(retry: bool = False) -> tuple:
    """Return (python executable, engine)."""
    if os.environ.get("ROUTER_ENGINE", "").lower() == "sqlite":
        return sys.executable, "sqlite"
    python = venv_python()
    if has_duckdb(python):
        return str(python), "duckdb"
    if FAILED_MARKER.exists() and not retry:
        reason = FAILED_MARKER.read_text(encoding="utf-8").strip()
        print(f"Using the SQLite fallback (DuckDB setup failed earlier: {reason}).\n"
              "Run `python3 start.py setup` to try DuckDB again.\n", flush=True)
        return sys.executable, "sqlite"
    problem = install_duckdb()
    if not problem:
        FAILED_MARKER.unlink(missing_ok=True)
        print("DuckDB installed.", flush=True)
        return str(python), "duckdb"
    FAILED_MARKER.parent.mkdir(exist_ok=True)
    FAILED_MARKER.write_text(problem[:300], encoding="utf-8")
    print("\n" + "=" * 72 + f"\nCould not set up DuckDB ({problem}).\n"
          "Continuing with the built-in SQLite fallback: same data, page and handler, but SQLite's\n"
          "SQL dialect. If it affects your work, say so in NOTES.md. `python3 start.py setup` tries\n"
          "DuckDB again.\n"
          + "=" * 72 + "\n", flush=True)
    return sys.executable, "sqlite"


PACK_SKIP_DIRS = {".venv", ".cache", "__pycache__", "node_modules"}
PACK_SKIP_SUFFIXES = (".pyc", ".zip", ".duckdb", ".sqlite", ".db")


def pack_skips(path: Path) -> bool:
    if PACK_SKIP_DIRS & set(path.parts) or path.name == ".DS_Store":
        return True
    secret = any(part.startswith(".env") and part != ".env.example" for part in path.parts)
    return secret or path.name.endswith(PACK_SKIP_SUFFIXES)


def pack(args: list[str]) -> int:
    """Zip this folder for submission: code, notes, agent logs and .git, without .venv, caches or .env files.
    Stops if agent-logs/ is empty, unless --no-log is given."""
    import zipfile
    out = ROOT.parent / "signup-router-submission.zip"
    logs = [p for p in (ROOT / "agent-logs").rglob("*")
            if p.is_file() and p.name not in ("README.md", ".DS_Store")]
    if not logs and "--no-log" not in args:
        print("Stopped: agent-logs/ is empty, so your coding agent's conversation would be missing.\n"
              "Export it into agent-logs/ (agent-logs/README.md says how), then run this again. If you have "
              "no conversation to include,\nrun `python3 start.py pack --no-log` and say why in NOTES.md.")
        return 1
    try:
        dirty = subprocess.run(["git", "status", "--porcelain"], cwd=str(ROOT), capture_output=True,
                               text=True).stdout.strip()
    except OSError:
        dirty = ""
    if dirty:
        print("Note: you have uncommitted changes. They're included, but commit them so your history is "
              "complete.\n")
    files = [p for p in sorted(ROOT.rglob("*"))
             if p.is_file() and not p.is_symlink() and not pack_skips(p.relative_to(ROOT))]
    out.unlink(missing_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as bundle:
        for path in files:
            bundle.write(path, str(Path("signup-router") / path.relative_to(ROOT)))
    included = ", ".join(str(p.relative_to(ROOT)) for p in sorted(logs)) or "none (--no-log)"
    print(f"Created {out} ({len(files)} files, {out.stat().st_size / 1024:.0f} KB).\n"
          f"Agent conversation: {included}\n"
          "Attach it to your reply. It leaves out .venv, caches and .env files.")
    return 0


def main() -> int:
    if sys.version_info < (3, 9):
        print(f"Python 3.9 or newer is needed (this is {sys.version.split()[0]}). Install a newer Python "
              "and run this again.")
        return 1
    args = sys.argv[1:]
    if args[:1] == ["pack"]:
        return pack(args[1:])
    if args[:1] == ["setup"]:
        python, engine = prepare(retry=True)
        print(f"Engine: {engine}.")
        return 0 if engine == "duckdb" else 1
    python, engine = prepare()
    env = {**os.environ, "ROUTER_ENGINE": engine, "PYTHONPATH": str(ROOT)}
    command = [python, "-m", "router.kit.cli", *args]
    os.chdir(ROOT)
    if os.name != "nt":
        sys.stdout.flush()
        os.execve(python, command, env)  # becomes the server, so stopping start.py stops everything
    try:
        return subprocess.call(command, env=env)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
