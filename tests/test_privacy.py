import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ONLINE = {"engines.py", "update.py", "web.py", "phone.py"}
NETWORK = {"socket", "ssl", "urllib.request", "http", "ftplib", "smtplib", "asyncio", "requests", "httpx", "aiohttp", "urllib3", "websockets",
           "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebSockets"}
LOCAL = {"QLocalServer", "QLocalSocket"}


def _network(path: Path) -> set[str]:
    found = set()
    for node in ast.walk(ast.parse(path.read_text("utf-8"))):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and not node.level:
            names = [f"{node.module}.{alias.name}" for alias in node.names]
            if node.module == "PySide6.QtNetwork":
                found |= {alias.name for alias in node.names} - LOCAL
        else:
            continue
        found |= {name for name in names if any(name == one or name.startswith(f"{one}.") for one in NETWORK)}
    return found


class Privacy(unittest.TestCase):
    def test_only_the_files_the_readme_names_use_the_network(self):
        online = {path.relative_to(ROOT / "alidade").as_posix() for path in (ROOT / "alidade").rglob("*.py") if _network(path)}
        self.assertEqual(online, ONLINE)
        readme = (ROOT / "README.md").read_text("utf-8")
        for name in ONLINE:
            self.assertIn(f"(alidade/{name})", readme)


if __name__ == "__main__":
    unittest.main()
