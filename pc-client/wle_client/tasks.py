"""Small QRunnable helpers used for non-blocking I/O tasks."""

from __future__ import annotations

import traceback
from typing import Callable

from PySide6.QtCore import QObject, QRunnable, Signal, Slot


class TaskSignals(QObject):
    succeeded = Signal(object)
    failed = Signal(str)
    completed = Signal()


class Task(QRunnable):
    def __init__(self, function: Callable[[], object]) -> None:
        super().__init__()
        self._function = function
        self.signals = TaskSignals()
        self.setAutoDelete(True)

    @Slot()
    def run(self) -> None:
        try:
            result = self._function()
        except Exception as exc:
            message = str(exc).strip() or exc.__class__.__name__
            # Keep traceback available for terminal debugging without dumping it in UI.
            traceback.print_exc()
            self.signals.failed.emit(message)
        else:
            self.signals.succeeded.emit(result)
        finally:
            self.signals.completed.emit()
