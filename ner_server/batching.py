"""Collect concurrent requests into one GPU batch.

Why this exists, in measured numbers (L40S, contextual GLiNER-PII, 58 labels,
1.1 kB chunks, fp16):

    batch  1    62.8 ms total    62.83 ms/chunk     15.9 chunks/s
    batch  2    36.3 ms total    18.17 ms/chunk     55.0 chunks/s
    batch  4    40.5 ms total    10.13 ms/chunk     98.7 chunks/s
    batch  8    66.4 ms total     8.30 ms/chunk    120.5 chunks/s
    batch 16   144.6 ms total     9.04 ms/chunk    110.6 chunks/s
    batch 32   325.5 ms total    10.17 ms/chunk     98.3 chunks/s

One chunk at a time leaves the card almost idle: a single 1.1 kB chunk is far
too little work to fill an L40S, so nearly all of those 62.8 ms are fixed
overhead that eight chunks pay exactly once. Past eight the batch is genuinely
compute-bound and per-chunk time climbs again, so MAX_BATCH is 8 rather than
"as many as arrive".

The engine calls predict() one chunk per request (GlinerAdapter.predict takes a
single text), and a scan of a real folder has several of those in flight at
once. This turns that concurrency into batches without the engine having to
know anything about it.
"""
from __future__ import annotations

import queue
import threading
import time

MAX_BATCH = 8          # measured optimum above; larger is slower per chunk
WINDOW_S = 0.004       # how long the first waiter holds the door open


class _Job:
    __slots__ = ("text", "result", "error", "done")

    def __init__(self, text: str) -> None:
        self.text = text
        self.result = None
        self.error: BaseException | None = None
        self.done = threading.Event()


class BatchRunner:
    """One worker thread per model, so the model is never touched concurrently.

    GLiNER is not documented as safe for concurrent inference on one instance,
    and a single CUDA stream gains nothing from several Python threads taking
    turns anyway. Serialising through one thread is both correct and as fast.
    """

    def __init__(self, name: str, infer, max_batch: int = MAX_BATCH,
                 window_s: float = WINDOW_S) -> None:
        self.name = name
        self._infer = infer                       # (list[str]) -> list[list[dict]]
        self._max_batch = max_batch
        self._window = window_s
        self._q: queue.Queue[_Job] = queue.Queue()
        self._thread = threading.Thread(target=self._run, name=f"ner-{name}",
                                        daemon=True)
        self.batches = 0
        self.requests = 0
        self._thread.start()

    def submit(self, text: str, timeout: float = 120.0):
        job = _Job(text)
        self._q.put(job)
        if not job.done.wait(timeout):
            raise TimeoutError(f"{self.name}: no result in {timeout:.0f}s")
        if job.error is not None:
            raise job.error
        return job.result

    def _gather(self) -> list[_Job]:
        """The first job waits up to `window` for company; the rest is free."""
        jobs = [self._q.get()]
        deadline = time.monotonic() + self._window
        while len(jobs) < self._max_batch:
            left = deadline - time.monotonic()
            if left <= 0:
                break
            try:
                jobs.append(self._q.get(timeout=left))
            except queue.Empty:
                break
        return jobs

    def _run(self) -> None:
        while True:
            jobs = self._gather()
            self.batches += 1
            self.requests += len(jobs)
            try:
                out = self._infer([j.text for j in jobs])
                if len(out) != len(jobs):          # a silent mismatch would
                    raise RuntimeError(            # hand answers to the wrong
                        f"{self.name}: model returned {len(out)} results "    # caller
                        f"for {len(jobs)} inputs")
                for job, res in zip(jobs, out, strict=True):
                    job.result = res
            except BaseException as exc:           # noqa: BLE001 - re-raised in submit()
                for job in jobs:
                    job.error = exc
            finally:
                for job in jobs:
                    job.done.set()

    def stats(self) -> dict:
        return {"batches": self.batches, "requests": self.requests,
                "queued": self._q.qsize(), "max_batch": self._max_batch}
