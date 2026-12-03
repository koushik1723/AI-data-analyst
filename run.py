"""One-command launcher for AI Data Analyst.

    python run.py            # set everything up (first time) and start the app
    python run.py --no-browser

What it does, in order (every step is skipped when already done):
  1. checks .env (creates it from .env.example on first run, then stops so you add your key)
  2. starts Postgres in Docker and waits until it is healthy
  3. creates backend/.venv and installs backend/requirements.txt (again only if it changed)
  4. runs the Alembic migrations
  5. seeds the demo data if the database is empty
  6. asks you to create a login user if there are none
  7. installs frontend packages (again only if package-lock.json changed)
  8. starts the API (127.0.0.1:8000) and the UI (127.0.0.1:5173), opens the browser
Press Ctrl+C to stop the API and the UI (the database container keeps running).
"""
import hashlib
import os
import shutil
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
VENV = BACKEND / ".venv"
IS_WINDOWS = os.name == "nt"
VENV_PYTHON = VENV / ("Scripts/python.exe" if IS_WINDOWS else "bin/python")
API_URL = "http://127.0.0.1:8000"
UI_URL = "http://127.0.0.1:5173"


def step(n: int, text: str) -> None:
    print(f"\n[{n}/8] {text}", flush=True)


def fail(message: str) -> None:
    print(f"\nERROR: {message}", file=sys.stderr)
    sys.exit(1)


def run(cmd: list[str], cwd: Path = ROOT, check: bool = True, **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, check=check, **kwargs)


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stamp_is_current(stamp: Path, source: Path) -> bool:
    return stamp.exists() and stamp.read_text().strip() == file_hash(source)


def backend_python(code: str) -> str:
    """Run a snippet inside the backend venv (cwd=backend so `app` imports work); return stdout."""
    result = run([str(VENV_PYTHON), "-c", code], cwd=BACKEND, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        fail(result.stderr.strip() or "backend check failed")
    return result.stdout.strip()


def load_env() -> dict[str, str]:
    values = {}
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip()
    return values


def check_env() -> None:
    env_file = ROOT / ".env"
    if not env_file.exists():
        example = ROOT / ".env.example"
        if not example.exists():
            fail(".env and .env.example are both missing.")
        shutil.copy(example, env_file)
        fail(".env created from .env.example. Open it, set LLM_API_KEY (your Groq key) and "
             "JWT_SECRET, then run this again.")
    values = load_env()
    for key in ("LLM_API_KEY", "JWT_SECRET"):
        if not values.get(key) or values[key].lower().startswith(("your", "change", "replace", "xxx")):
            fail(f"Set {key} in .env, then run this again.")


def find_docker() -> bool:
    """Docker Desktop is often installed but missing from a terminal's PATH (the terminal was
    opened before the install). Look in the usual places and add the folder to PATH."""
    if shutil.which("docker"):
        return True
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/DockerDesktop/resources/bin",
        Path(os.environ.get("ProgramFiles", "")) / "Docker/Docker/resources/bin",
    ]
    for folder in candidates:
        if (folder / "docker.exe").exists():
            os.environ["PATH"] = str(folder) + os.pathsep + os.environ["PATH"]
            return True
    return False


def start_database() -> None:
    if not find_docker():
        fail("Docker was not found. Install and start Docker Desktop, then run this again.")
    probe = run(["docker", "info"], check=False, capture_output=True)
    if probe.returncode != 0:
        fail("Docker is installed but not running. Start Docker Desktop and run this again.")
    run(["docker", "compose", "up", "-d", "db"])
    print("Waiting for Postgres to be healthy", end="", flush=True)
    for _ in range(60):
        status = run(["docker", "inspect", "-f", "{{.State.Health.Status}}", "analyst_db"],
                     check=False, capture_output=True, text=True).stdout.strip()
        if status == "healthy":
            print(" ok")
            return
        print(".", end="", flush=True)
        time.sleep(2)
    fail("Postgres did not become healthy in 2 minutes. Check: docker logs analyst_db")


def setup_backend() -> None:
    if not VENV_PYTHON.exists():
        print("Creating backend/.venv ...")
        run([sys.executable, "-m", "venv", str(VENV)])
    requirements = BACKEND / "requirements.txt"
    stamp = VENV / ".requirements.sha256"
    if stamp_is_current(stamp, requirements):
        print("Backend packages already installed.")
        return
    print("Installing backend packages (a few minutes the first time) ...")
    run([str(VENV_PYTHON), "-m", "pip", "install", "--quiet", "--upgrade", "pip"])
    run([str(VENV_PYTHON), "-m", "pip", "install", "--quiet", "-r", str(requirements)])
    stamp.write_text(file_hash(requirements))


def migrate_and_seed() -> None:
    run([str(VENV_PYTHON), "-m", "alembic", "upgrade", "head"], cwd=BACKEND)
    orders = backend_python(
        "from sqlalchemy import text\n"
        "from app.db import auth_engine\n"
        "with auth_engine.connect() as c:\n"
        "    print(c.execute(text('select count(*) from orders')).scalar())\n"
    )
    if orders == "0":
        print("Database is empty: seeding demo data ...")
        run([str(VENV_PYTHON), "seed.py"], cwd=BACKEND)
    else:
        print(f"Database already has {orders} orders: not re-seeding.")


def ensure_user() -> None:
    users = backend_python(
        "from sqlalchemy import text\n"
        "from app.db import auth_engine\n"
        "with auth_engine.connect() as c:\n"
        "    print(c.execute(text('select count(*) from auth.users')).scalar())\n"
    )
    if users != "0":
        return
    print("No users yet. Create the account you will log in with.")
    try:
        username = input("Username: ").strip()
    except EOFError:
        fail("No users exist and there is no keyboard to ask. Run: python backend/create_user.py <username>")
    if not username:
        fail("A username is required.")
    run([str(VENV_PYTHON), "create_user.py", username], cwd=BACKEND)  # asks for the password itself


def setup_frontend() -> str:
    npm = shutil.which("npm")
    if not npm:
        fail("Node.js (npm) was not found. Install Node 20+ from nodejs.org and run this again.")
    lock = FRONTEND / "package-lock.json"
    source = lock if lock.exists() else FRONTEND / "package.json"
    stamp = FRONTEND / "node_modules" / ".install.sha256"
    if (FRONTEND / "node_modules").exists() and stamp_is_current(stamp, source):
        print("Frontend packages already installed.")
    else:
        print("Installing frontend packages ...")
        run([npm, "install", "--no-audit", "--no-fund"], cwd=FRONTEND)
        stamp.write_text(file_hash(source))
    return npm


def stop(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    if IS_WINDOWS:  # npm/vite spawn child processes: kill the whole tree
        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                       capture_output=True, check=False)
    else:
        process.terminate()


def serve(npm: str, open_browser: bool) -> None:
    api = subprocess.Popen(
        [str(VENV_PYTHON), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000"],
        cwd=BACKEND)
    ui = subprocess.Popen([npm, "run", "dev"], cwd=FRONTEND)
    processes = [api, ui]
    time.sleep(6)
    print(f"\n  UI:       {UI_URL}\n  API docs: {API_URL}/docs\n  Stop:     Ctrl+C\n", flush=True)
    if open_browser:
        webbrowser.open(UI_URL)
    try:
        while all(p.poll() is None for p in processes):
            time.sleep(1)
        print("\nA server stopped unexpectedly (see the messages above). Shutting down.")
    except KeyboardInterrupt:
        print("\nStopping ...")
    finally:
        for p in processes:
            stop(p)


def main() -> None:
    if sys.version_info < (3, 10):
        fail("Python 3.10 or newer is required.")
    step(1, "Checking .env")
    check_env()
    step(2, "Starting Postgres (Docker)")
    start_database()
    step(3, "Backend environment")
    setup_backend()
    step(4, "Database migrations and demo data")
    migrate_and_seed()
    step(5, "Login user")
    ensure_user()
    step(6, "Frontend packages")
    npm = setup_frontend()
    step(7, "Starting API and UI")
    serve(npm, open_browser="--no-browser" not in sys.argv)
    step(8, "Stopped. The database container is still running (docker compose down to stop it).")


if __name__ == "__main__":
    main()
