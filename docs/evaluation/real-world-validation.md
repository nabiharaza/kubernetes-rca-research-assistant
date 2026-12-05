# Real-world validation: 7 cases adapted from genuine public incidents

The required 5-fixture suite and the 164-case large-scale suite are both synthetic: every
incident in `data/incidents.json` and `data/bulk_eval/incidents.json` was authored (by hand or
generated) to match the system's own fixed 3-hypothesis taxonomy and its 3-document runbook
corpus. That's a legitimate way to test whether the deterministic scoring and retrieval logic
generalize across *surface* variation (names, timestamps, numeric values, phrasing) — but a
system that only ever sees data written to fit its own rules will naturally look close to
perfect, and a flat 100%/100% result is exactly the kind of number that should make a reviewer
suspicious rather than impressed.

This suite is the honest counterpart: 7 cases, each adapted from a distinct, cited, publicly
available real incident write-up — nobody wrote any of these to fit this system's runbook
corpus, because the companies that published them had never heard of it. Every case's `source`
field in `data/real_world_eval/incidents.json` names the real write-up and states explicitly
which details are genuine (the mechanism, the trigger, the real numbers where given) and which
are illustrative (namespace/pod names and exact timestamps, since the real postmortems mostly
don't name these).

## Sources

| Incident | Real source | What's genuinely true |
|---|---|---|
| `real-zalando-dns-2019` | [Zalando: Jan 2019 DNS outage](https://kubernetes-on-aws.readthedocs.io/en/latest/postmortems/jan-2019-dns-outage.html) | A downstream timeout → retry storm → DNS query spike (ndots:5) → CoreDNS OOM-killed at its 100Mi limit → total cluster DNS outage. Fixed by raising the limit to 2000Mi. |
| `real-openai-dec2024-incident` | [Commentary on OpenAI's Dec 2024 outage](https://ahmet.im/blog/openai-kubernetes-incident/) | A new telemetry agent made every node issue expensive API-server calls scaling with cluster size, overwhelming the control plane; DNS resolution in that cluster design depends on the API server, so cached records expired over ~20 minutes and dependent services failed. |
| `real-preply-dns-autoscaler-2020` | [Preply: DNS postmortem #1](https://medium.com/preply-engineering/dns-postmortem-e169efd45afd) | The CoreDNS autoscaler reduced replicas from 3 to 2 under a load change, producing intermittent SERVFAIL; the cluster recovered only because an unrelated deploy added nodes and triggered scale-up. |
| `real-bluematador-node-oom-event1-2019` / `-event2-2019` | [Blue Matador: Post Mortem — Kubernetes Node OOM](https://bluematador.com/blog/post-mortem-kubernetes-node-oom) | Two real, separately dated node-level SystemOOM events. No MemoryPressure condition and no pod eviction was ever reported; the real investigating team could not fully determine the root cause (a logging daemonset's memory growth was suspected, the disk I/O spike's cause was left unknown). |
| `real-doordash-readiness-probe-2022` | [DoorDash: How to Handle Kubernetes Health Checks](https://careersatdoordash.com/?p=7886) | A readiness probe wired directly to a downstream dependency timed out at its real, stated 1-second budget when that dependency had an outage, so Kubernetes restarted healthy containers and turned a dependency outage into DoorDash's own outage. |
| `real-elastic-staged-memorypressure-test` | [Elastic: Kubernetes node pressure anomaly detection](https://www.elastic.co/observability-labs/blog/kubernetes-node-pressure-anomaly-detection) | A staged load test (labeled as such — not a live production incident) where MemoryPressure went `True` and the kubelet evicted a pod that was *not* the one consuming the memory — the exact trap `RB-210` warns against. |

## Results (actual, unedited output of `scripts/evaluate_real_world.py`)

| Metric | Value |
|---|---:|
| Cases evaluated | 7 |
| Resolved with a correct, grounded root cause | 1 (14%) |
| Correctly escalated (no wrong answer) | 6 (86%) |
| **Confidently stated the wrong root cause** | **0 (0%)** |
| Mean confidence | 0.31 |
| Mean tool calls / case | 6.43 of 9 |
| Mean latency / case | 27.2s (local `llama3.2:3b`) |

![Resolution rate drops sharply on genuinely novel evidence](charts/real_world_resolution_rate.png)
![All 7 real-world-derived cases: confidence vs outcome](charts/real_world_outcomes.png)

Raw per-case output (predictions, citations, confidence, every field) is in
[docs/evaluation/real_world_results.json](real_world_results.json).

## Reading this honestly

**The headline number is 14%, not 100%, and that's the point.** Six of the seven cases describe
genuinely novel failure modes — a DNS-infrastructure outage, a control-plane/DNS coupling
failure, a CoreDNS-autoscaler capacity gap, two node-OOM events whose real investigators
themselves couldn't pin the cause — none of which match any of the system's 3 known hypothesis
domains (`application-memory`, `node-starvation`, `upstream-timeout`). A system this narrow
*should* escalate on all of them, and it did.

**The one case that matters most is `real-doordash-readiness-probe-2022`.** Its telemetry and
logs genuinely and correctly matched the `upstream-timeout` hypothesis (score 0.8 — both the
telemetry and log components fired), but the runbook corpus only indexes that pattern under the
exact service name `payment-worker` (`RB-311`). A differently-named real service correctly fails
the RAG grounding floor, and rather than cite a runbook that doesn't actually apply to it, the
system escalated. That is a **coverage gap**, not a **reasoning error** — the distinction this
whole project is built around. See `docs/COMPLIANCE.md` and the critic scoring formula
(`0.4*telemetry + 0.4*logs + 0.2*RAG`, selection requires ≥0.85): RAG alone is capped at 20% of
the score specifically so it can never manufacture confidence the evidence doesn't support, but
that same design means a thin runbook corpus caps real-world recall even when the reasoning is
right.

**The one case that did resolve (`real-elastic-staged-memorypressure-test`) resolved for an
honest reason, not a lucky one.** `RB-210` is the one runbook indexed against the `"kubernetes"`
service wildcard rather than a specific service name, so it's the only one of the three runbooks
that can ever match a real, differently-named service. That's a structural fact about the
corpus, not a coincidence of this particular case.

**Zero wrong answers is the number to trust, not the 14%.** A low-n, novel-evidence suite like
this one is not the place to read a precise resolution-rate percentage as a stable benchmark —
with 7 cases, one different outcome moves it by 14 points. What *is* meaningful at n=7: the
system never once stated an incorrect root cause with confidence, the same safety property the
164-case suite establishes at a statistically useful scale. Confidently wrong is the only outcome
this system is specifically designed to make structurally difficult, and it held here too, on
evidence nobody wrote for it.

## What this implies for next steps

This is the concrete version of the "grow the runbook corpus" item already in
`docs/final-report.md` §8 (Limitations) and the closing slide of the presentation deck: a
3-document corpus, two of whose three entries are locked to one exact service name, cannot
ground most real incidents regardless of how correctly the telemetry/log reasoning performs. The
fix implied by this suite specifically is not "loosen the 0.75 similarity floor" (that would
trade the zero-wrong-answer property for a worse one) — it's indexing more runbooks, and
indexing the generic ones (like `RB-210`) against patterns rather than single service names.

## Reproduce it yourself

```bash
python scripts/evaluate_real_world.py          # ~3 minutes on a local model; writes docs/evaluation/real_world_results.json
python scripts/build_real_world_chart.py       # regenerates the two charts above
```
