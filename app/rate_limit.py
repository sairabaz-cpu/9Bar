import math
import threading
import time
from collections import defaultdict, deque
from typing import Callable


class SlidingWindowLimiter:
    """Потокобезопасный ограничитель частоты на скользящем окне.

    Состояние хранится в памяти процесса. Для нескольких воркеров нужен
    внешний limiter (например, Redis).
    """

    def __init__(
        self,
        limit: int,
        window_seconds: float,
        clock: Callable[[], float] = time.monotonic,
        max_keys: int = 10000,
    ):
        if limit <= 0 or window_seconds <= 0:
            raise ValueError("limit и window_seconds должны быть больше нуля")
        self.limit = limit
        self.window_seconds = window_seconds
        self._clock = clock
        self._max_keys = max_keys
        self._events: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _prune(self, key: str, now: float) -> deque[float] | None:
        events = self._events.get(key)
        if events is None:
            return None
        cutoff = now - self.window_seconds
        while events and events[0] <= cutoff:
            events.popleft()
        if not events:
            self._events.pop(key, None)
            return None
        return events

    def _cleanup_old_keys(self, now: float) -> None:
        if len(self._events) <= self._max_keys:
            return
        for key in list(self._events):
            self._prune(key, now)

    def check(self, key: str) -> tuple[bool, int]:
        """Проверяет лимит, не записывая событие.

        Возвращает (можно_ли_выполнить, секунды_до_освобождения_окна).
        """
        now = self._clock()
        with self._lock:
            events = self._prune(key, now)
            if events is None or len(events) < self.limit:
                return True, 0
            retry_after = self.window_seconds - (now - events[0])
            return False, max(1, math.ceil(retry_after))

    def record(self, key: str) -> None:
        """Записывает событие (например, неудачную попытку входа)."""
        now = self._clock()
        with self._lock:
            events = self._prune(key, now)
            if events is None:
                self._cleanup_old_keys(now)
                events = self._events[key]
            events.append(now)

    def consume(self, key: str) -> tuple[bool, int]:
        """Атомарно проверяет лимит и записывает событие, если лимит не превышен."""
        now = self._clock()
        with self._lock:
            events = self._prune(key, now)
            if events is not None and len(events) >= self.limit:
                retry_after = self.window_seconds - (now - events[0])
                return False, max(1, math.ceil(retry_after))
            if events is None:
                self._cleanup_old_keys(now)
                events = self._events[key]
            events.append(now)
            return True, 0

    def reset(self, key: str | None = None) -> None:
        with self._lock:
            if key is None:
                self._events.clear()
            else:
                self._events.pop(key, None)
