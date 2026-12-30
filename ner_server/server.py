"""The GPU NER host: load the checkpoints once, answer /v1/ner over HTTP."""
from __future__ import annotations

import json
import os
import threading
import time
import warnings
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .batching import BatchRunner

MAX_RUNNERS = 32          # distinct (model, labels, threshold) combinations held
MAX_BODY = 4_000_000      # a chunk is ~4 kB; this is three orders of room

# Shapes to warm each checkpoint at, as (label count, text length). A freshly
# loaded GLiNER pays cuDNN algorithm selection and allocator growth on its
# first real forward pass: measured on an L40S, the first request to a cold
# model took 492.5 ms and the second 118.7 ms against a steady 35 ms. Running
# that here means the port opens only once every model is genuinely ready, so
# the first scan after a restart is not the slow one.
#
# The counts bracket what the taxonomy actually asks in (31 pattern labels,
# 58 contextual); the lengths bracket a chunk. Label content is irrelevant --
# cost follows the token count, not the words.
WARMUP_SHAPES = ((32, 256), (64, 256), (64, 2048))


class Models:
    """The loaded checkpoints, plus one BatchRunner per distinct call shape.

    A batch may only hold jobs that share a label list and a threshold -- GLiNER
    takes both per call, and mixing them would hand one caller another caller's
    question. So the runner is keyed on all three, not on the model alone.
    In practice the engine asks in exactly two shapes (pattern, contextual).
    """

    def __init__(self, specs: dict[str, str], device: str = "cuda",
                 dtype: str = "fp16", warmup: bool = True) -> None:
        self.device, self.dtype = device, dtype
        self.loaded: dict[str, object] = {}
        self.aliases: dict[str, str] = {}      # checkpoint path -> name
        self._runners: dict[tuple, BatchRunner] = {}
        self._lock = threading.Lock()
        self.ready = False
        self._load(specs)
        if warmup:
            self._warm()
        self.ready = True

    def _load(self, specs: dict[str, str]) -> None:
        import torch
        from gliner import GLiNER
        cast = {"fp16": torch.float16, "bf16": torch.bfloat16,
                "fp32": torch.float32}[self.dtype]
        for name, path in specs.items():
            t = time.time()
            model = GLiNER.from_pretrained(path, local_files_only=True).eval()
            if self.device != "cpu":
                model = model.to(self.device)
            if cast is not torch.float32:
                model = model.to(cast)
            self.loaded[name] = model
            # Addressable by checkpoint path as well as by name, so the engine
            # can ask for exactly what its own config names (hf_repo) and the
            # two sides never drift apart over a naming convention.
            self.aliases[str(path).rstrip("/")] = name
            print(f"loaded {name} from {path} on {self.device}/{self.dtype} "
                  f"in {time.time() - t:.1f}s", flush=True)
        if not self.loaded:
            raise SystemExit("no models given: pass --model name=/path at least once")

    def runner(self, name: str, labels: tuple[str, ...], threshold: float) -> BatchRunner:
        key = (name, labels, threshold)
        with self._lock:
            got = self._runners.get(key)
            if got is not None:
                return got
            if len(self._runners) >= MAX_RUNNERS:
                raise ValueError(
                    f"too many distinct label sets ({MAX_RUNNERS}); this host is "
                    "meant for a fixed taxonomy, not ad-hoc label lists")
            model = self.loaded[name]
            labs = list(labels)

            def infer(texts: list[str], _m=model, _l=labs, _t=threshold):
                import torch
                with torch.no_grad(), warnings.catch_warnings():
                    warnings.simplefilter("ignore")      # batch_predict_entities
                    return _m.batch_predict_entities(texts, _l, threshold=_t)

            run = BatchRunner(f"{name}:{len(labs)}L@{threshold}", infer)
            self._runners[key] = run
            return run

    def _warm(self) -> None:
        """One pass per shape per checkpoint, before the port opens."""
        import torch
        text = ("Customer Ravi Menon, PAN ABCDE1234F, rang on +91 98200 11009 "
                "about invoice 2291 at 12 MG Road, Bengaluru 560001. ")
        for name, model in self.loaded.items():
            t = time.time()
            with torch.no_grad(), warnings.catch_warnings():
                warnings.simplefilter("ignore")
                for n_labels, chars in WARMUP_SHAPES:
                    labels = [f"entity type {i}" for i in range(n_labels)]
                    body = (text * (chars // len(text) + 1))[:chars]
                    model.predict_entities(body, labels, threshold=0.5)
            print(f"warmed {name} in {time.time() - t:.1f}s", flush=True)

    def resolve(self, want: str) -> str | None:
        """A name as given to --model, or the checkpoint path it was loaded from."""
        want = (want or "").rstrip("/")
        if want in self.loaded:
            return want
        return self.aliases.get(want)

    def stats(self) -> dict:
        with self._lock:
            return {k[0] + f"[{len(k[1])} labels @ {k[2]}]": r.stats()
                    for k, r in self._runners.items()}


def make_handler(models: Models):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "jarvis-ner/1.0"

        def log_message(self, fmt, *args):        # quiet: one line per request
            pass                                   # would drown the load lines

        def _send(self, code: int, payload: dict) -> None:
            body = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):                          # noqa: N802 - stdlib name
            if self.path in ("/health", "/"):
                return self._send(200 if models.ready else 503,
                                       {"ok": models.ready, "ready": models.ready,
                                        "device": models.device,
                                        "dtype": models.dtype,
                                        "models": sorted(models.loaded),
                                        "runners": models.stats()})
            if self.path == "/v1/models":
                return self._send(200, {"models": sorted(models.loaded),
                                        "device": models.device,
                                        "dtype": models.dtype})
            return self._send(404, {"error": "not found"})

        def do_POST(self):                         # noqa: N802 - stdlib name
            if self.path != "/v1/ner":
                return self._send(404, {"error": "not found"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n <= 0 or n > MAX_BODY:
                    return self._send(413, {"error": f"body must be 1..{MAX_BODY} bytes"})
                req = json.loads(self.rfile.read(n))
                name = models.resolve(req["model"])
                if name is None:
                    return self._send(404, {"error": f"no such model {req['model']!r}; "
                                                     f"have {sorted(models.loaded)}"})
                text = req.get("text") or ""
                labels = tuple(req.get("labels") or ())
                if not labels:
                    return self._send(400, {"error": "labels must be a non-empty list"})
                threshold = float(req.get("threshold", 0.5))
                if not text.strip():
                    return self._send(200, {"entities": []})
                t = time.time()
                ents = models.runner(name, labels, threshold).submit(text)
                return self._send(200, {"entities": ents,
                                        "took_ms": round((time.time() - t) * 1000, 1)})
            except ValueError as exc:
                return self._send(400, {"error": str(exc)})
            except Exception as exc:               # noqa: BLE001
                # Loudly: the engine turns any non-200 into a failed detection
                # rather than an empty one, so a broken host can never read as
                # "nothing sensitive here".
                return self._send(500, {"error": f"{type(exc).__name__}: {exc}"})

    return Handler


def serve(specs: dict[str, str], host: str, port: int,
          device: str = "cuda", dtype: str = "fp16", warmup: bool = True) -> None:
    models = Models(specs, device=device, dtype=dtype, warmup=warmup)
    httpd = ThreadingHTTPServer((host, port), make_handler(models))
    httpd.daemon_threads = True
    print(f"serving {sorted(models.loaded)} on http://{host}:{port} "
          f"({device}/{dtype}, pid {os.getpid()})", flush=True)
    httpd.serve_forever()
