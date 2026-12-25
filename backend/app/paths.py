import os
import pathlib
import tempfile

_BACKEND_DIR = pathlib.Path(__file__).resolve().parent.parent


def get_data_dir() -> pathlib.Path:
    """Return writable data directory.

    Uses ENTERPRISE_DATA_DIR if set, <tempdir>/enterprise-data on Vercel serverless
    (/tmp/enterprise-data on Linux), and backend/data locally/Docker.
    """
    override = os.environ.get("ENTERPRISE_DATA_DIR")
    if override:
        path = pathlib.Path(override)
    elif os.environ.get("VERCEL"):
        path = pathlib.Path(tempfile.gettempdir()) / "enterprise-data"
    else:
        path = _BACKEND_DIR / "data"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_traces_dir() -> pathlib.Path:
    """Return writable traces directory (<tempdir>/enterprise-traces on Vercel)."""
    if os.environ.get("VERCEL"):
        path = pathlib.Path(tempfile.gettempdir()) / "enterprise-traces"
    else:
        path = _BACKEND_DIR.parent / "traces"
    path.mkdir(parents=True, exist_ok=True)
    return path
