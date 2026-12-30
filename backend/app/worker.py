import logging
import threading
import time

from sqlalchemy import delete, func, select

from .categorize import classifier, ollama
from .config import get_settings, today
from .db import read_session, write_session
from .models import AuditLog, Budget, IdempotencyRecord, Import, SmsMessage
from .planning import alerts

log = logging.getLogger(__name__)


class Worker(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True, name="worker")
        self.stop_event, self.wake = threading.Event(), threading.Event()
        self.last_llm = 0.0
        self.seen = None

    def run(self):
        while not self.stop_event.is_set():
            for job in (self.housekeeping, alerts.deliver, self.llm):
                try:
                    job()
                except Exception:
                    log.exception("worker: %s failed", getattr(job, "__name__", job))
            self.wake.wait(30)
            self.wake.clear()

    def housekeeping(self):
        """Refresh alerts and the classifier only when data or the day has changed."""
        with read_session() as db:
            mark = (today(), int(time.monotonic() // 900), *(db.scalar(select(func.max(m.id))) for m in (AuditLog, Import, SmsMessage)),
                    db.scalar(select(func.sum(Budget.monthly_limit))))
        if mark == self.seen:
            return
        with read_session() as db:
            classifier.train(db)
        with write_session() as db:
            alerts.refresh(db)
            db.execute(delete(IdempotencyRecord).where(IdempotencyRecord.created_at < func.datetime("now", "-7 days")))
        self.seen = mark

    def llm(self):
        if time.monotonic() - self.last_llm >= get_settings().ollama_poll_seconds or self.last_llm == 0:
            self.last_llm = time.monotonic()
            ollama.drain()

    def run_llm_now(self):
        self.last_llm = 0
        self.wake.set()

    def stop(self):
        self.stop_event.set()
        self.wake.set()


worker = Worker()
