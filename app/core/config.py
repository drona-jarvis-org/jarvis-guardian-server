"""
Configuration — non-secret pipeline behaviour lives in config/config.yml
(hot-editable, checked into git); secrets live in .env (JGS_* vars, never
committed). Settings is a singleton built once at import time.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel
from pydantic_settings import BaseSettings, SettingsConfigDict

_ROOT = Path(__file__).resolve().parents[2]
_CONFIG_PATH = Path(os.environ.get("JGS_CONFIG_PATH", _ROOT / "config" / "config.yml"))


class EnsembleModelConfig(BaseModel):
    id: str
    name: str
    type: str                      # "gliner" | "token_classification"
    enabled: bool = False
    # A Hugging Face repo id OR a path to a checkpoint on disk. GLiNER's
    # from_pretrained takes either, which is what lets a private or
    # not-yet-published fine-tune be used without publishing it.
    hf_repo: str = ""
    threshold: float = 0.30
    aggregation_strategy: str = "simple"
    # Which label set this adapter is asked to find. Zero-shot NER takes the
    # labels at call time, so a checkpoint fine-tuned on its own label names
    # has to be ASKED in those names or it answers badly — the label list is
    # part of the model's interface, not a global constant.
    #
    #   pii       the curated PII list in app/core/prompts.py (default, and
    #             what the stock zero-shot checkpoints were chosen against)
    #   taxonomy  every entity's display name, lower-cased — the convention a
    #             checkpoint fine-tuned on this taxonomy will have been
    #             trained in
    #   a,b,c     an explicit comma-separated list
    labels: str = "pii"


class LLMProviderConfig(BaseModel):
    provider: str = "litellm"      # litellm | ollama | bedrock
    model: str = ""
    url: str = ""
    region: str = "us-east-1"
    granted_by_role: bool = False
    timeout_s: int = 60
    max_tokens: int = 4096
    # Reasoning models (gpt-oss, o-series) spend completion tokens on reasoning
    # before emitting content. Left at default, gpt-oss-20b consumed the entire
    # budget reasoning and returned EMPTY content with finish_reason=length —
    # every detection stage then saw zero entities. Raising max_tokens does not
    # help: reasoning expands to fill it (16384 tokens still finished on
    # 'length' with an unparseable partial array). "low" is what makes it finish.
    # Set "" to omit the parameter for models that reject it.
    reasoning_effort: str = "low"
    # Retries on a FAILED call. Default 0, against langchain's own default of 2,
    # because that default silently triples every timeout: a call configured
    # with timeout_s=180 that hangs takes 180x3 = 540s to report failure, and
    # the observed 542,642ms for one detection batch was exactly that. The
    # caller upstream has its own budget (jarvis_server's
    # JARVIS_GUARD_SERVER_TIMEOUT), so a silent 3x overrun inside here does not
    # buy a retry, it just guarantees the caller gives up first and sees
    # nothing. A detection batch that times out is also not obviously worth
    # retrying — the same prompt against the same model usually hangs again.
    max_retries: int = 0


class PrecisionConfig(BaseModel):
    """Which adjudicator precision control uses, and how sure it must be.

    See app/pipeline/precision/__init__.py for what `auto` resolves to and the
    rule it will not break.
    """
    backend: str = "auto"          # auto | laya | nli | kev | llm | none
    # Two-sided band, not a cutoff: p >= threshold confirms, p <= 1-threshold
    # rejects, in between is undecided and the bucket is left alone. 0.5 would
    # make every near-tie move a bucket, which is the opposite of precision.
    threshold: float = 0.65
    # May a "no" verdict DROP a finding?
    #
    # A downgrade sends a candidate to `low`, and finalize drops `low`. So a
    # backend allowed to downgrade is a backend allowed to delete a detection
    # — and measured zero-shot, the local backends get that wrong in the
    # expensive direction. scripts/probe_precision.py, 10 cases:
    #
    #   nli  (deberta-v3-base-zeroshot-v2.0)  6/10, and it rejected a REAL
    #        payment card in a chargeback note at p=0.238
    #   laya (convaiinnovations/laya 0.3.22)  1/4, rejected a real PAN and a
    #        real email, and confirmed a documented placeholder at p=1.000
    #        (it also warns its own temperatures are uncalibrated)
    #
    # So the local backends CONFIRM by default and never delete: an upgrade
    # raises confidence on a true hit, and a "no" is recorded without dropping
    # anything. That is the same fail-toward-scanning rule the guardian gate
    # and the gateway already follow — for a DLP tool the false negative is
    # the costly error.
    #
    # The chat LLM is exempt: downgrading is what `llm` mode's precision
    # control has always done, on a model that reads the whole chunk.
    # Fine-tune a local backend on your own labels, measure it with the probe,
    # and set this true when it earns it.
    allow_downgrade: bool = False
    # How much text around a candidate the decision models get to see when a
    # chunk is too long to send whole.
    window_chars: int = 320
    laya_repo: str = "convaiinnovations/laya"
    laya_max_chars: int = 1600     # English encoder is 512 tokens
    nli_repo: str = "MoritzLaurer/deberta-v3-base-zeroshot-v2.0"
    nli_max_chars: int = 1600      # DeBERTa-v3 is 512 tokens
    kev_url: str = ""              # e.g. http://kev:8009
    kev_model: str = "kev-latest"
    kev_max_chars: int = 6000      # kev-4b is 8192 tokens for the whole request
    kev_timeout_s: int = 30


class PresidioConfig(BaseModel):
    # CPU-only spaCy NLP engine backing the Presidio analyzer — no GPU is
    # ever used regardless of what's installed (see app/models/presidio_adapter.py).
    spacy_model: str = "en_core_web_lg"
    score_threshold: float = 0.35


class Secrets(BaseSettings):
    """Loaded from the environment / .env — never from config.yml."""
    model_config = SettingsConfigDict(env_file=".env", env_prefix="JGS_", extra="ignore")

    llm_api_key: str = ""
    aws_access_key_id: str = ""
    aws_secret_access_key: str = ""
    aws_session_token: str = ""
    secret_key: str = ""
    secret_password: str = ""


_ENV_REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


def _expand_env(value: Any) -> Any:
    """Expand ${VAR} and ${VAR:-default} anywhere in the loaded YAML.

    Every tunable in config.yml can therefore be overridden by an environment
    variable without editing the file, which is what lets one image serve every
    deployment and what docker-compose.yml relies on. A ${VAR} with no default
    and no value in the environment collapses to the empty string rather than
    raising, so a config that references a provider you are not using still
    loads.
    """
    if isinstance(value, str):
        expanded = _ENV_REF.sub(
            lambda m: os.environ.get(m.group(1), m.group(2) if m.group(2) is not None else ""),
            value,
        )
        # A fully-substituted scalar should keep its YAML type: "8600" from the
        # environment must become an int, "false" a bool, or every int()/bool()
        # below would be reading a string.
        if expanded != value:
            # An unset ${VAR} with no default collapses to "". Returning
            # yaml.safe_load("") here would hand back None, and a None where
            # the model expects a str fails validation on a provider you are
            # simply not using — so empty stays the empty string.
            if expanded == "":
                return ""
            try:
                return yaml.safe_load(expanded)
            except yaml.YAMLError:
                return expanded
        return value
    if isinstance(value, dict):
        return {k: _expand_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand_env(v) for v in value]
    return value


# ── Detection modes ──────────────────────────────────────────────────────────
# A mode is a named preset over the four detection-layer switches. It exists so
# an operator picks one word rather than reasoning about which combination of
# layers is coherent; config.yml's own `detection:` block still wins if it sets
# a layer explicitly, so a mode is a default, not a cage.
#
# local is the default deliberately. It makes no network call of any kind, so
# the text being scanned never leaves the host — the correct posture for a DLP
# tool, and the only one that needs no credentials to run at all.
MODES: dict[str, dict[str, bool]] = {
    # MODE 1 — hybrid: regex + validators + the NER ensemble, and OPTIONALLY
    # a precision check.
    #
    # The precision check is OFF by default. It is useful but unproven: the
    # local adjudicators were measured rejecting real PII
    # (scripts/probe_precision.py), which is why they are confirm-only even
    # once enabled. A stage that cannot be trusted to delete a finding, and
    # that costs a model download and latency per candidate, is one the
    # operator should switch on deliberately:
    #
    #   JG_PRECISION_CONTROL=true
    #   JG_PRECISION_BACKEND=nli | laya | kev | llm
    #   # and for llm: JG_LLM_PROVIDER=bedrock|litellm plus its credentials
    "local": {
        "regex_layer": True,
        "ner_layer": True,
        "llm_layer": False,
        "precision_control": False,
    },
    # MODE 2 — llm-only: regex + validators + an LLM that both reads each
    # chunk and adjudicates. No NER models are loaded at all, which is the
    # point: this mode downloads nothing and pays a provider instead. Set
    # JG_NER_LAYER=true to put the ensemble back alongside it.
    "llm": {
        "regex_layer": True,
        "ner_layer": False,
        "llm_layer": True,
        "precision_control": True,
    },
    # deterministic only — no model of any kind. Fastest, and auditable:
    # every hit traces to a named pattern plus its checksum validator.
    "regex": {
        "regex_layer": True,
        "ner_layer": False,
        "llm_layer": False,
        "precision_control": False,
    },
}
DEFAULT_MODE = "local"

# "hybrid" and "llm-only" are what the two modes are called in the docs, since
# those names say what the pipeline does rather than where it runs. The config
# keys stay "local" and "llm" so no existing .env, compose file or deployment
# breaks on upgrade.
# How a detected value is replaced. See app/pipeline/anonymisation.py.
ANONYMISATION_STRATEGIES: tuple[str, ...] = ("tag", "bank", "llm")

MODE_ALIASES: dict[str, str] = {
    "hybrid": "local",
    "llm-only": "llm",
    "llm_only": "llm",
}


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as f:
        return _expand_env(yaml.safe_load(f) or {})


class EnsembleVoteConfig(BaseModel):
    """When does an ensemble-only finding survive?

    Three rules, any one of which keeps it (app/pipeline/ensemble_vote.py):

        1  one model  >= high_confidence  and precision control agrees
        2  two models >= vote_confidence  and precision control agrees
        3  three models >= vote_confidence -- precision control not consulted

    plus, in every case, a measured per-entity F1 above `f1_floor`.

    Before this existed, one model firing once was enough, which is how a
    GitLab token came to be reported as a card service code.

    Rule 3 deliberately outranks the adjudicator: three independent models
    agreeing is better evidence than one decision model's opinion. Rules 1
    and 2 are too thin to stand alone and so require it.
    """
    enabled: bool = True
    f1_floor: float = 0.7
    high_confidence: float = 0.90   # rule 1: one model, this sure
    vote_confidence: float = 0.80   # rules 2 and 3: each agreeing model
    majority_votes: int = 2         # rule 2
    consensus_votes: int = 3        # rule 3
    # An entity with no published F1: keep it, or drop it? False is the
    # strict reading -- no measurement, no finding -- and it disables any
    # entity whose score has not been published, so the number of entities
    # in that position is logged when the table loads.
    unmeasured_keeps: bool = False


class Settings:
    def __init__(self, raw: dict[str, Any], secrets: Secrets):
        self._raw = raw
        self.secrets = secrets

        server = raw.get("server", {})
        self.host: str = server.get("host", "0.0.0.0")
        self.port: int = int(server.get("port", 8600))

        chunking = raw.get("chunking", {})
        self.chunk_chars: int = int(chunking.get("chunk_chars", 4000))
        self.batch_size: int = int(chunking.get("batch_size", 20))

        # ── Detection: three independent layers, run in parallel per chunk ──
        # (app/pipeline/graph.py). Each can be switched off independently —
        # e.g. llm_layer=false + precision_control=false runs entirely
        # offline (Presidio regex/NER only, no network call at all).
        detection = raw.get("detection", {}) or {}
        # JG_MODE (or detection.mode) picks the preset; an explicit layer key in
        # config.yml still overrides it, so `mode: local` + `llm_layer: true` is
        # a coherent thing to write and does what it says.
        self.mode: str = str(
            os.environ.get("JG_MODE") or detection.get("mode") or DEFAULT_MODE
        ).strip().lower()
        self.mode = MODE_ALIASES.get(self.mode, self.mode)
        if self.mode not in MODES:
            raise ValueError(
                f"unknown detection mode {self.mode!r}; expected one of "
                f"{', '.join(sorted(set(MODES) | set(MODE_ALIASES)))}"
            )
        preset = MODES[self.mode]

        def _layer(name: str) -> bool:
            """Resolve one layer switch: env > config.yml > mode preset."""
            env = os.environ.get("JG_" + name.upper())
            if env is not None and env.strip() != "":
                return env.strip().lower() in ("1", "true", "yes", "on")
            if name in detection:
                return bool(detection[name])
            return preset[name]

        self.regex_layer_enabled: bool = _layer("regex_layer")
        self.ner_layer_enabled: bool = _layer("ner_layer")
        self.llm_layer_enabled: bool = _layer("llm_layer")
        # Precision control: a second LLM call, but ONLY for candidates the
        # LLM layer above did not already independently confirm (regex-only /
        # ner-only / regex+ner). See app/pipeline/voting.needs_precision_check.
        self.precision_control_enabled: bool = _layer("precision_control")

        # ── llm layer: how many entity DEFINITIONS go in one detection call ──
        # The whole taxonomy in one prompt is ~39,000 characters. On a small
        # model that request stops coming back: a 41KB body to the same
        # endpoint answers in 3.4s with a 4-token budget, but the real call —
        # same size, 4096-token budget — ran past five minutes with no
        # response. So the layer sends the categories in batches against the
        # SAME chunk and collates the findings (app/pipeline/llm_layer.detect).
        #
        # 0 or a negative value disables batching and sends one prompt with
        # every entity in it, which is the old behaviour.
        self.llm_detection_batch_size: int = int(detection.get("llm_batch_size", 10))
        # Batches for one chunk run concurrently. Kept low by default because
        # these already run underneath the per-request concurrency limit in
        # app/api/offload.py — the two multiply, and the far side is one model
        # server whose throughput is the actual constraint.
        self.llm_detection_max_parallel: int = max(1, int(detection.get("llm_batch_parallel", 3)))

        self.contextual_anonymisation: bool = bool(raw.get("contextual_anonymisation", False))

        # How a detected value is replaced. See app/pipeline/anonymisation.py.
        #
        #   bank  (default)  a realistic value from the entity's surrogate bank
        #   tag              <type>randomstring<type>
        #   llm              an LLM invents one; needs a provider
        #
        # `contextual_anonymisation` is the older switch and still works:
        # true selected "something better than a tag", which used to mean the
        # LLM and now means the bank. It meant the LLM even in mode 1, where
        # there is no provider, so every call failed and fell back to tags --
        # the default was effectively a wasted request per chunk.
        strategy = str(raw.get("anonymisation_strategy", "") or "").strip().lower()
        if not strategy:
            strategy = "bank" if self.contextual_anonymisation else "tag"
        elif strategy not in ANONYMISATION_STRATEGIES:
            # Loud, like an unknown mode: a typo here would silently change
            # what every anonymised document looks like.
            raise ValueError(
                f"anonymisation_strategy='{strategy}' is not a known strategy. "
                f"Use one of: {', '.join(ANONYMISATION_STRATEGIES)}"
            )
        self.anonymisation_strategy: str = strategy
        self.pool_ttl_seconds: int = int(raw.get("pool_ttl_seconds", 86400))

        ensemble = raw.get("ner_ensemble", {}) or {}
        self.ensemble_models: list[EnsembleModelConfig] = [
            EnsembleModelConfig(**m) for m in ensemble.get("models", [])
        ]

        # Confidence rules: which layer-combinations reach "high" vs "medium".
        # See app/pipeline/voting.py for the default and the reasoning behind
        # it; load_rules() validates/falls back rather than raising, so a
        # malformed section degrades to the default instead of crashing
        # startup.
        from app.pipeline import voting
        voting.load_rules(raw.get("confidence_rules"))

        # Single LLM provider for BOTH the llm detection layer and precision
        # control — previously two near-identical configs (llm_provider,
        # gpu_llm_provider) drove two near-identical LLM calls per chunk for
        # what was really one signal ("does an LLM think this is real PII").
        self.llm_provider = LLMProviderConfig(**(raw.get("llm_provider", {}) or {}))
        self.presidio = PresidioConfig(**(raw.get("presidio", {}) or {}))

        # ── Precision control's adjudicator ─────────────────────────────────
        # Which model answers "is this candidate real". `auto` picks one from
        # the mode and the device; app/pipeline/precision/__init__.py has the
        # table and the rule that auto will not send text off a host whose
        # mode says it stays put.
        self.precision = PrecisionConfig(**(raw.get("precision", {}) or {}))

        # ── Duplicate-scan cache (jarvis-dedup) ─────────────────────────────
        # Large documents dominate scan cost and the same ones are submitted
        # repeatedly. jarvis-dedup fingerprints them so a repeat can be
        # answered from the previous verdict. Fingerprints and entity TYPES
        # only -- never the text, never a detected value -- which is also why
        # a hit cannot serve mask or anonymise. See app/services/dedup_cache.py.
        dedup = raw.get("dedup_cache", {}) or {}
        self.dedup_cache_enabled: bool = bool(dedup.get("enabled", True))
        self.dedup_cache_dir: str = str(dedup.get("dir") or "data/dedup")
        self.dedup_threshold: float = float(dedup.get("threshold", 0.95))

        # ── The ensemble's vote ─────────────────────────────────────────────
        # How much of the ensemble must agree before an ensemble-only finding
        # is reported. Without this the answer was "one member, once".
        self.ensemble_vote = EnsembleVoteConfig(
            **(raw.get("ensemble_vote", {}) or {}))

        # ── Guardian (credential/secret gate — /api/v1/guardian/*) ─────────
        # A view over the detection pipeline, selecting findings by entity
        # category. See app/services/guardian_service.py for what this
        # replaced and why.
        guardian = raw.get("guardian", {}) or {}
        self.guardian_enabled: bool = bool(guardian.get("enabled", True))
        self.guardian_categories: tuple[str, ...] = tuple(
            c.strip().lower()
            for c in (guardian.get("categories") or ["secret"])
            if str(c).strip()
        ) or ("secret",)

        # ── LLM/SLM trace log (logs/jarvis_guard_server_llm.log) ────────────
        # llm_log_raw writes full prompt/response bodies, which in this service
        # means the PII and credentials being scanned land verbatim on disk. The
        # file is created 0600 and never goes to stdout; keep raw off outside
        # local debugging. See app/core/logging.py.
        logcfg = raw.get("logging", {}) or {}
        self.llm_log_enabled: bool = bool(logcfg.get("llm_log", True))
        self.llm_log_raw: bool = bool(logcfg.get("llm_log_raw", False))
        self.llm_log_max_chars: int = int(logcfg.get("llm_log_max_chars", 20000))
        # Per-request pipeline trace (logs/jarvis_guard_server_pipeline.log):
        # every stage's in/out counts, timings, and why a stage did not run.
        # pipeline_trace_values adds the entity values, i.e. the PII itself.
        self.pipeline_trace: bool = bool(logcfg.get("pipeline_trace", True))
        self.pipeline_trace_values: bool = bool(logcfg.get("pipeline_trace_values", False))

        apps = raw.get("apps", {}) or {}
        self.apps_db_path: Path = _ROOT / apps.get("db_path", "db/app.json")
        self.app_key_default_expiry_days: int = int(apps.get("default_expiry_days", 365))

    def reload(self) -> None:
        fresh = _load_yaml(_CONFIG_PATH)
        self.__init__(fresh, self.secrets)


settings = Settings(_load_yaml(_CONFIG_PATH), Secrets())
