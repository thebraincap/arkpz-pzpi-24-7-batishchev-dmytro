"""Локальний буфер повідомлень (store-and-forward) на SQLite.

Телеметрія та події безпеки, які не вдалося надіслати через відсутність зв'язку, зберігаються
на картці пам'яті Raspberry Pi і надсилаються в порядку надходження після відновлення зв'язку.
Розмір буфера обмежено: за переповнення видаляється найстаріша телеметрія, події безпеки –
ніколи.
"""
import json
import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path


class Outbox:
    """Черга FIFO повідомлень із пріоритетом збереження подій безпеки."""

    def __init__(self, path: str | Path, max_items: int = 10_000) -> None:
        self.max_items = max_items
        self.lock = threading.Lock()
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS outbox (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                        "kind TEXT NOT NULL, payload TEXT NOT NULL)")
        self.db.commit()

    def put(self, kind: str, payload: dict) -> None:
        """Додає повідомлення (kind: telemetry або event)."""
        with self.lock:
            self.db.execute("INSERT INTO outbox (kind, payload) VALUES (?, ?)",
                            (kind, json.dumps(payload, ensure_ascii=False)))
            overflow = len(self) - self.max_items
            if overflow > 0:
                self.db.execute("DELETE FROM outbox WHERE id IN (SELECT id FROM outbox WHERE kind = 'telemetry' "
                                "ORDER BY id LIMIT ?)", (overflow,))
            self.db.commit()

    def __len__(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0]

    def flush(self, send: Callable[[str, dict], None], limit: int = 100) -> int:
        """Надсилає повідомлення по черзі; зупиняється на першій помилці. Повертає кількість надісланих."""
        sent = 0
        with self.lock:
            rows = self.db.execute("SELECT id, kind, payload FROM outbox ORDER BY id LIMIT ?", (limit,)).fetchall()
        for row_id, kind, payload in rows:
            send(kind, json.loads(payload))  # виняток зупиняє надсилання, решта лишається в буфері
            with self.lock:
                self.db.execute("DELETE FROM outbox WHERE id = ?", (row_id,))
                self.db.commit()
            sent += 1
        return sent

    def close(self) -> None:
        self.db.close()
