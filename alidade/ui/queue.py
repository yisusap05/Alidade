from __future__ import annotations

from PySide6.QtCore import QThread, Signal

from ..config import Config
from ..engines import download_engine
from ..converters import convert
from ..kinds import Request, Result
from ..processes import explain


class ConversionQueue(QThread):
    file_finished = Signal(int, object, object)
    completed = Signal()

    def __init__(
        self, requests: list[Request], config: Config, parent=None
    ) -> None:
        super().__init__(parent)
        self.requests = requests
        self.config = config

    def run(self) -> None:
        for index, request in enumerate(self.requests):
            try:
                result = convert(request, self.config)
            except Exception as e:
                result = Result(False, error=explain(e, request.source))
            self.file_finished.emit(index, result, request)
        self.completed.emit()


class EngineDownload(QThread):
    progress = Signal(int)
    completed = Signal(bool, str)

    def __init__(self, engine_id: str, parent=None) -> None:
        super().__init__(parent)
        self.engine_id = engine_id

    def run(self) -> None:
        try:
            path = download_engine(self.engine_id, self.progress.emit)
        except Exception as e:
            self.completed.emit(False, str(e))
            return
        self.completed.emit(True, str(path))
