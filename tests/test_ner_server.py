"""The GPU NER host and the adapter that calls it.

No torch and no gliner here: every test stubs the model, so the batching,
addressing and failure behaviour are checked on a laptop and in CI, where
neither a GPU nor a 1.7 GB checkpoint is available.
"""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from ner_server.batching import BatchRunner
from ner_server.server import Models, make_handler

# ── batching ───────────────────────────────────────────────────────────────

def test_concurrent_calls_are_collected_into_one_batch():
    """The whole reason this host exists: one chunk at a time leaves the GPU
    idle (62.8 ms/chunk), eight at a time is 8.3 ms/chunk."""
    seen: list[int] = []

    def infer(texts):
        seen.append(len(texts))
        time.sleep(0.01)
        return [[{"text": t, "label": "person", "score": 0.9}] for t in texts]

    run = BatchRunner("t", infer, max_batch=8, window_s=0.05)
    out: dict[int, object] = {}
    threads = [threading.Thread(target=lambda i=i: out.__setitem__(i, run.submit(f"doc{i}")))
               for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)

    assert max(seen) > 1, f"nothing batched: {seen}"
    assert sum(seen) == 8
    for i in range(8):
        assert out[i][0]["text"] == f"doc{i}", "a caller got another caller's answer"


def test_each_caller_gets_its_own_answer_back():
    run = BatchRunner("t", lambda ts: [[{"text": t.upper()}] for t in ts],
                      max_batch=4, window_s=0.02)
    assert run.submit("a")[0]["text"] == "A"
    assert run.submit("b")[0]["text"] == "B"


def test_a_model_failure_reaches_every_caller_in_the_batch():
    """Not silently empty: an empty result reads as 'nothing sensitive here'."""
    def boom(texts):
        raise RuntimeError("cuda out of memory")

    run = BatchRunner("t", boom, max_batch=4, window_s=0.01)
    with pytest.raises(RuntimeError, match="cuda out of memory"):
        run.submit("a")


def test_a_short_result_list_is_an_error_not_a_mismatch():
    """Returning fewer results than inputs would pair answers with the wrong
    callers -- caller B silently reading caller A's findings -- which is far
    worse than failing, so the batch fails whole."""
    run = BatchRunner("t", lambda ts: [[{"text": "only one"}]], max_batch=4,
                      window_s=0.05)
    errors: list[BaseException] = []

    def call():
        try:
            run.submit("a")
        except BaseException as exc:          # noqa: BLE001 - collected below
            errors.append(exc)

    threads = [threading.Thread(target=call) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)

    assert len(errors) == 2, "both callers must be told, not just one"
    assert all("returned 1 results for 2 inputs" in str(e) for e in errors)


# ── addressing ─────────────────────────────────────────────────────────────

class _FakeModels(Models):
    def __init__(self, entities=None, fail=None):
        self.device, self.dtype = "cpu", "fp16"
        self.ready = True
        self.loaded = {"contextual": object()}
        self.aliases = {"/mnt/nvme/ctx/model": "contextual"}
        self._runners, self._lock = {}, threading.Lock()
        self._entities = entities if entities is not None else [
            {"text": "Ravi Menon", "label": "person", "score": 0.97,
             "start": 9, "end": 19}]
        self._fail = fail

    def runner(self, name, labels, threshold):
        fail, ents = self._fail, self._entities

        def infer(texts):
            if fail:
                raise fail
            return [list(ents) for _ in texts]
        return BatchRunner("fake", infer, max_batch=4, window_s=0.005)


def test_a_model_is_addressable_by_name_and_by_checkpoint_path():
    """The engine asks for exactly what its own config names (hf_repo), so the
    two sides cannot drift apart over a naming convention."""
    m = _FakeModels()
    assert m.resolve("contextual") == "contextual"
    assert m.resolve("/mnt/nvme/ctx/model") == "contextual"
    assert m.resolve("/mnt/nvme/ctx/model/") == "contextual"      # trailing slash
    assert m.resolve("nope") is None


# ── the HTTP surface ───────────────────────────────────────────────────────

def _serve(models):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(models))
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://127.0.0.1:{httpd.server_address[1]}"


def _post(url, payload, timeout=10):
    req = urllib.request.Request(f"{url}/v1/ner", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def test_the_host_answers_a_scan_and_reports_its_own_health():
    httpd, url = _serve(_FakeModels())
    try:
        body = _post(url, {"model": "/mnt/nvme/ctx/model", "text": "Ravi Menon rang",
                           "labels": ["person"], "threshold": 0.5})
        assert body["entities"][0]["text"] == "Ravi Menon"
        with urllib.request.urlopen(f"{url}/health", timeout=10) as r:
            health = json.loads(r.read())
        assert health["ok"] and health["models"] == ["contextual"]
    finally:
        httpd.shutdown()


def test_a_model_failure_is_a_500_never_an_empty_answer():
    httpd, url = _serve(_FakeModels(fail=RuntimeError("cuda oom")))
    try:
        with pytest.raises(urllib.error.HTTPError) as got:
            _post(url, {"model": "contextual", "text": "x", "labels": ["person"]})
        assert got.value.code == 500
        assert "cuda oom" in got.value.read().decode()
    finally:
        httpd.shutdown()


def test_an_unknown_model_or_empty_labels_is_refused():
    httpd, url = _serve(_FakeModels())
    try:
        for payload, code in (({"model": "nope", "text": "x", "labels": ["p"]}, 404),
                              ({"model": "contextual", "text": "x", "labels": []}, 400)):
            with pytest.raises(urllib.error.HTTPError) as got:
                _post(url, payload)
            assert got.value.code == code
    finally:
        httpd.shutdown()


def test_empty_text_costs_no_gpu_time():
    httpd, url = _serve(_FakeModels(fail=RuntimeError("should not be called")))
    try:
        assert _post(url, {"model": "contextual", "text": "   ",
                           "labels": ["person"]})["entities"] == []
    finally:
        httpd.shutdown()


# ── the engine side of the wire ────────────────────────────────────────────

class _Cfg:
    id = "contextual_2"
    name = "contextual-ner-2"
    type = "gliner"
    enabled = True
    hf_repo = "/mnt/nvme/ctx/model"
    threshold = 0.5
    labels = "person,email"


def _adapter(monkeypatch, url):
    from app.models import gliner_adapter
    monkeypatch.setenv("JG_NER_SERVER_URL", url)
    a = gliner_adapter.GlinerAdapter(_Cfg())
    a.load()
    return a, gliner_adapter


def test_a_remote_adapter_loads_no_weights_at_all(monkeypatch):
    """The point of the host: the engine image keeps its CPU-only torch and
    never pays 1.7 GB of resident checkpoint per ensemble slot."""
    def explode(*a, **k):
        raise AssertionError("from_pretrained must not be called in remote mode")

    import gliner
    monkeypatch.setattr(gliner.GLiNER, "from_pretrained", staticmethod(explode))
    a, _ = _adapter(monkeypatch, "http://127.0.0.1:1")
    assert a._model is None
    assert a._server == "http://127.0.0.1:1"


def test_remote_hits_come_back_as_ordinary_entity_hits(monkeypatch):
    httpd, url = _serve(_FakeModels())
    try:
        a, _ = _adapter(monkeypatch, url)
        hits = a.predict("Ravi Menon rang")
        assert len(hits) == 1
        assert hits[0].value == "Ravi Menon"
        assert hits[0].model == "contextual_2"
        assert hits[0].start == 9 and hits[0].end == 19
    finally:
        httpd.shutdown()


def test_a_dead_host_raises_rather_than_reporting_a_clean_chunk(monkeypatch):
    """The failure this whole design is arranged around. An ensemble that
    returns [] when its host is down turns 'we could not look' into 'we
    looked and found nothing'."""
    a, mod = _adapter(monkeypatch, "http://127.0.0.1:1")      # nothing listening
    with pytest.raises(mod.NerServerUnavailable, match="unreachable"):
        a.predict("Ravi Menon rang")


def test_a_host_error_raises_and_names_the_host(monkeypatch):
    httpd, url = _serve(_FakeModels(fail=RuntimeError("cuda oom")))
    try:
        a, mod = _adapter(monkeypatch, url)
        with pytest.raises(mod.NerServerUnavailable) as got:
            a.predict("Ravi Menon rang")
        assert "500" in str(got.value) and "cuda oom" in str(got.value)
    finally:
        httpd.shutdown()


def test_without_the_env_var_nothing_changes(monkeypatch):
    """CPU, in-process, exactly as before -- the default every deployment
    without a GPU keeps."""
    from app.models import gliner_adapter
    monkeypatch.delenv("JG_NER_SERVER_URL", raising=False)
    assert gliner_adapter.server_url() == ""
    a = gliner_adapter.GlinerAdapter(_Cfg())
    assert a._server == ""
    assert a.predict("anything") == []        # no model loaded, no host: no hits


# ── readiness ──────────────────────────────────────────────────────────────

def test_health_is_503_until_the_checkpoints_are_warm():
    """"Loaded" is not "ready to serve": a cold GLiNER's first forward pass
    measured 492.5 ms against a steady 35 ms. The port must not advertise
    itself as healthy while that is still owed."""
    m = _FakeModels()
    m.ready = False
    httpd, url = _serve(m)
    try:
        with pytest.raises(urllib.error.HTTPError) as got:
            urllib.request.urlopen(f"{url}/health", timeout=10)
        assert got.value.code == 503
        assert json.loads(got.value.read())["ready"] is False

        m.ready = True
        with urllib.request.urlopen(f"{url}/health", timeout=10) as r:
            assert json.loads(r.read())["ready"] is True
    finally:
        httpd.shutdown()


def test_warmup_touches_every_checkpoint_before_serving():
    """Every model, every shape -- not just the first one loaded."""
    from ner_server.server import WARMUP_SHAPES, Models

    calls: list[tuple[str, int, int]] = []

    class _Rec:
        def __init__(self, name):
            self.name = name

        def predict_entities(self, text, labels, threshold=0.5):
            calls.append((self.name, len(labels), len(text)))
            return []

    m = Models.__new__(Models)
    m.device, m.dtype = "cpu", "fp16"
    m.loaded = {"a": _Rec("a"), "b": _Rec("b")}
    m._warm()

    assert {c[0] for c in calls} == {"a", "b"}, "a checkpoint was left cold"
    assert len(calls) == 2 * len(WARMUP_SHAPES)
    assert {c[1] for c in calls} == {n for n, _ in WARMUP_SHAPES}
