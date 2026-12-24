import atexit
import os
import shutil
import tempfile
from pathlib import Path

from alidade import actions, config, engines
from alidade.ui import handover

_folder = tempfile.mkdtemp(prefix="alidade-tests-")
atexit.register(shutil.rmtree, _folder, ignore_errors=True)

actions.TEMPORARY = Path("Z:/missing")
config.CONFIG_FILE = Path(_folder) / "config.json"
engines.RECENT = 0.0
handover.CHANNEL = f"Alidade-tests-{os.getpid()}"
