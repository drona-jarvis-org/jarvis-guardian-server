# Running without a GPU

Guardian's default configuration has no GPU in it and no model server behind
it. It runs on a plain CPU box, and it runs on a laptop.

This page is what that costs and what it buys, measured rather than
estimated. [GPU.md](GPU.md) is the other end of the same scale;
[MODEL_HOSTS.md](MODEL_HOSTS.md) is how to run the hosts when you want them.

---

## Three configurations, and what separates them

| | regex + validators | **default** (+ light NER) | + GLiNER ensemble |
|---|---|---|---|
| `JG_NER_LAYER` | `false` | `true` | `true`, slots enabled |
| Models loaded | none | spaCy `en_core_web_lg` | 7 transformer checkpoints |
| Needs a GPU | no | no | not required, but see below |
| Runs on a laptop | yes | **yes** | no |

The third column is the one that changes the machine you need. The first two
are the same program with a different switch.

---

## Measured on a laptop

![Guardian with no GPU](screenshots/31-cpu-no-gpu-speed.png)


Apple M3, 8 cores, 16 GB, no GPU, `JG_MODE=local`. One dense 390-character
record — name, PAN, Aadhaar, email, Indian phone, card, expiry, address,
date of birth, account, IFSC, UPI, a second person and a member id — then
the same text repeated to 1.6 kB and 6.2 kB.

### Regex + validators (`JG_NER_LAYER=false`)

| | |
|---|---|
| Start-up | **0.1 s** |
| Resident memory | **312 MB** |
| First call (cold) | 103 ms |
| 390-character record | **3.9 ms** |
| 1.6 kB | 14.1 ms |
| 6.2 kB | 57.1 ms |
| Throughput | **~112 kB/s** on one core |
| Found | 12 entities |

### Default — regex + validators + light NER

| | |
|---|---|
| Start-up | **0.6 s** |
| Resident memory | **1.2 GB** |
| First call (cold) | 117 ms |
| 390-character record | **15.3 ms** |
| 1.6 kB | 53.3 ms |
| 6.2 kB | 210.6 ms |
| Throughput | **~30 kB/s** on one core |
| Found | 14 entities |

Both are well inside the latency an IDE hook can absorb. The guard sits
between a developer's keystroke and the model; at 15 ms a prompt is checked
faster than the network call it is about to make.

Scaling is linear in document size and flat in variance — p90 was within
2% of the median in every row above, so there is no tail to plan around.

---

## Where the ensemble changes the machine

The seven-checkpoint GLiNER ensemble is a **recall instrument**. Turning it
on is the difference between a tool that finds what it can describe and one
that finds what it can recognise — and it is also the difference between
312 MB and 13.3 GB.

Scoring the same corpus of generated documents against all 89 trained
entities:

| | regex + validators + light NER | + GLiNER ensemble |
|---|---|---|
| Corpus scored in | **6 s** | 866 s |
| micro recall | 0.303 | **0.899** |
| micro precision | **0.562** | 0.305 |
| macro F1 | **0.824** over 29 entities | 0.743 over 83 entities |
| recall where the entity's own rule accepts the planted value | 0.867 | **0.933** |
| Resident memory | 1.2 GB | 13.3 GB |

Read the two middle rows together. Without the ensemble the pipeline is
**precise and narrow**: what it reports is usually right, and it reports a
third of what is there, because an entity with no strong shape — a person's
name in running prose, an address, an employer — cannot be matched by a
rule. With the ensemble it finds nine-tenths of everything and brings a lot
of noise with it, which is what the vote and precision-control layers exist
to spend.

Also worth reading plainly: **144× the time for 3× the recall.** On a CPU
that is the whole trade. On a GPU it stops being a trade at all — the same
ensemble answers in 8.3 ms a chunk, which is why
[MODEL_HOSTS.md](MODEL_HOSTS.md) exists.

---

## Choosing

**An end-user machine, or an agent on a developer's laptop.** Default mode.
1.2 GB and 15 ms a prompt, no GPU, no model server, nothing leaving the
machine. If memory is tight — a shared build box, a container with a small
limit — `JG_NER_LAYER=false` takes it to 312 MB and 3.9 ms, and you keep
every entity that has a rule: every card, Aadhaar, PAN, IFSC, SSN, IBAN,
API key and account number. What you lose is the contextual half.

**A CPU-only server.** Default mode scales by process: it is CPU-bound and
holds no shared state, so throughput is cores × 30 kB/s. Four workers on an
8-core box is comfortable at 1.2 GB each. Turn the ensemble on only if you
have 16 GB to give it and can accept ~1.2 s a chunk.

**A GPU server.** Run the ensemble on the model host and the engine keeps
its small footprint — 1.19 GB — while the checkpoints answer in milliseconds
from the card.

---

## What never needs a model

These run in every configuration, including the 312 MB one, because none of
them is a detection question:

- **Validators and checksums** — Luhn, Verhoeff, mod-97, IFSC and GSTIN
  structure. A number that fails its own check digit is not reported.
- **The credential gate** — 16 issuer-anchored secret patterns plus a
  high-entropy rule, in a standard-library-only package.
- **Anonymisation and de-anonymisation** — surrogates are generated and
  reversed from a stored mapping. The round trip is arithmetic and table
  lookup; de-anonymisation measures in single-digit milliseconds.
- **The URL guard** and the masking gateway.

A deployment that never loads a model is still a working guard. It is a
narrower one.
