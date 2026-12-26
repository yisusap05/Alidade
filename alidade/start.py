import os
import sys

_FOLDER = getattr(sys, "_MEIPASS", None)
if _FOLDER:
    import ctypes

    os.add_dll_directory(_FOLDER)
    os.add_dll_directory(os.path.join(_FOLDER, "PySide6"))
    ctypes.windll.kernel32.SetDefaultDllDirectories(0x1000)
    ctypes.windll.kernel32.SetDllDirectoryW(None)


def release_environment() -> None:
    if _FOLDER:
        ours = os.path.normcase(_FOLDER)
        os.environ["PATH"] = os.pathsep.join(p for p in os.environ.get("PATH", "").split(os.pathsep) if not os.path.normcase(p).startswith(ours))
        for variable in ("QT_PLUGIN_PATH", "QML2_IMPORT_PATH"):
            os.environ.pop(variable, None)


def convert_pdf_to_docx_direct(source: str, target: str) -> int:
    from pathlib import Path

    from alidade.converters import convert_pdf_to_docx_with_pdf2docx
    from alidade.kinds import Format, Request

    result = convert_pdf_to_docx_with_pdf2docx(
        Request(Path(source), Path(target), Format.PDF, Format.DOCX)
    )
    if result.ok:
        return 0
    print(result.error or "Unknown error", file=sys.stderr)
    return 1


def convert_cli(source: str, target: str) -> int:
    from pathlib import Path

    from alidade.actions import Work, actions_for
    from alidade.config import Config

    path = Path(source).resolve()
    if not path.exists():
        print(f"Not found: {source}", file=sys.stderr)
        return 1
    config = Config.load()
    actions = {a.id: a for a in actions_for([path], config)}
    action = actions.get(target.lower().lstrip("."))
    if action is None:
        print(f"Can't convert to “{target}”. Options: {', '.join(actions)}", file=sys.stderr)
        return 1
    if action.editor:
        print(f"“{action.label}” has its own window: open it from the app.", file=sys.stderr)
        return 1
    if action.engine_missing:
        print(f"{action.engine} is missing. Install it from Engines.", file=sys.stderr)
        return 1
    result = Work(action, None, [path], config).run_it()
    for _, output in result.outputs:
        print(output)
    for _, error in result.errors:
        print(error, file=sys.stderr)
    return 0 if result.outputs else 1


def pass_quickly(paths: list[str]) -> bool:
    import ctypes
    import json
    from getpass import getuser

    message = {"wheel": [os.path.realpath(p) for p in paths]} if paths else {"show": True}
    try:
        with open(rf"\\.\pipe\Alidade-{getuser()}", "r+b", buffering=0) as pipe:
            ctypes.windll.user32.AllowSetForegroundWindow(-1)
            pipe.write(json.dumps(message).encode() + b"\n")
    except OSError:
        return False
    return True


def interface(paths: list[str], keep_running: bool, handover: bool = False) -> int:
    from pathlib import Path

    from PySide6.QtWidgets import QApplication

    from alidade.ui.handover import enter, ask_for_place
    from alidade.ui.logo import app_icon
    from alidade.ui.resident import Resident

    from alidade import diary

    diary.begin("to take over from another copy" if handover else "with files" if paths else "in the background" if keep_running else "with its window")
    application = QApplication(sys.argv[:1])
    application.setApplicationName("Alidade")
    release_environment()
    paths = [str(Path(r).resolve()) for r in paths]
    os.chdir(Path.home())

    from alidade import shell_ext
    from alidade.config import Config

    seen_files = None
    if handover:
        said = ask_for_place()
        if said is None:
            diary.closing("the other copy can't leave now")
            diary.end(0)
            return 0
        seen_files = said["seen"]
    elif not enter({"wheel": paths} if paths else {"show": not keep_running}):
        diary.closing("there was another one, and the job was passed to it")
        diary.end(0)
        return 0

    from alidade import problems

    problems.watch()
    application.commitDataRequest.connect(lambda _: diary.closing("Windows is signing out or shutting down"))
    application.setQuitOnLastWindowClosed(False)
    application.setWindowIcon(app_icon())
    config = Config.load()
    resident = Resident(application, config, seen_files)
    try:
        shell_ext.repair()
    except OSError:
        pass
    if paths:
        resident.receive([Path(r) for r in paths])
    elif not keep_running:
        resident.show_window()
    diary.note("ready")
    code = application.exec()
    diary.end(code)
    return code


def close_running() -> int:
    import time

    from PySide6.QtCore import QCoreApplication

    from alidade.ui.handover import notify_other, free

    _application = QCoreApplication(sys.argv[:1])
    for _ in range(10):
        if not notify_other({"quit": True}) and free():
            return 0
        time.sleep(0.5)
    return 1


def main() -> None:
    arguments = sys.argv[1:]
    if arguments[:1] == ["--convert"]:
        os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"
    if arguments in (["--install-menu"], ["--remove-menu"]):
        from alidade import shell_ext

        shell_ext.install_menu() if arguments[0] == "--install-menu" else shell_ext.remove_menu()
        sys.exit(0)
    if arguments == ["--quit"]:
        sys.exit(close_running())
    if len(arguments) == 3 and arguments[0] == "--pdf-to-docx":
        sys.exit(convert_pdf_to_docx_direct(arguments[1], arguments[2]))
    if len(arguments) == 3 and arguments[0] == "--convert":
        sys.exit(convert_cli(arguments[1], arguments[2]))
    if arguments == ["--index"]:
        from alidade import search

        search.serve()
    files = arguments[1:] if arguments[:1] == ["--shell"] else []
    if (files or not arguments) and pass_quickly(files):
        sys.exit(0)
    if arguments[:1] == ["--shell"]:
        sys.exit(interface(arguments[1:], keep_running=True))
    if arguments == ["--handover"]:
        sys.exit(interface([], keep_running=True, handover=True))
    sys.exit(interface([], keep_running="--background" in arguments))
