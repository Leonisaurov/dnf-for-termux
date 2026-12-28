# Resumable signed APT source pipeline

`scripts/resume-apt-source-pipeline.py` is a bounded conversion entry point for
the ten Debian/APT repositories pinned in `config/termux-apt-sources.json`.
Each invocation verifies every source's pinned InRelease signer and the signed
Packages index checksum before selecting packages. Pacman is deliberately not
an input.

The plans are pinned to the same termux-nix registry revision as the source
config. The aarch64 plan includes two incremental batches and a bounded
cross-source coverage batch (16 packages, 1 MiB of signed DEB payload maximum).
The x86_64 plan has a small main-source smoke batch. The aarch64 coverage batch
selects one canary from main, X11, root, glibc, and each of the six TUR
components. Dependency closure and exact-version/source/ABI consistency use the
source canary's existing resolver and policy.

The checkpoint captures the plan hash, converter/verifier hashes, all ten
signed source snapshot identities, and every converted package's source, ABI,
priority, DEB digest, unsigned RPM digest, and batch. A retry reuses an RPM only
when the source snapshot and DEB identity still match and the RPM bytes match
the checkpoint. A changed snapshot or code/plan hash fails closed; start with a
new checkpoint for a new plan. `--roll-forward` explicitly verifies the new
signed source set, starts a generation, and retains rows only for sources whose
snapshot and converter identity remain unchanged. Changed-source rows are
discarded and reconverted; stale unselected rows disappear. Checkpoint writes
are atomic after each RPM.

Unsigned converted RPMs are kept under `--work/rpm-cache`; the staged output is
recreated from a verified cache copy. RPM signing mutates only staged output.
If staged bytes differ, a matching verified unsigned cache entry can safely
replace them; a changed or absent cache entry triggers conversion again.
The output manifest includes verified-source metadata and cross-source package
conflicts for review.

Example from the repository root (run both batches with the same checkpoint):

```sh
python3 scripts/resume-apt-source-pipeline.py --batch incremental-01 \
  --work /tmp/apt-work --out /tmp/apt-out --checkpoint /tmp/apt-checkpoint.json
python3 scripts/resume-apt-source-pipeline.py --batch incremental-02 \
  --work /tmp/apt-work --out /tmp/apt-out --checkpoint /tmp/apt-checkpoint.json
```

The branch workflow repeats batch one to prove retry behavior, converts batch
two, signs staged RPMs and metadata with an ephemeral fixture key, rejects a
tampered repomd.xml, and asks DNF to query and download the three-package
transaction from the staged signed repositories. It is nonpublishing and does
not use production signing secrets. This canary qualifies the small batch and
pipeline mechanics, not full repository conversion or Android runtime behavior.

`scripts/plan-apt-source-inventory.py --arch aarch64 --out inventory.json`
verifies all ten signed indexes, resolves each source's latest package identity
against the full signed index set, and emits deterministic one-seed bounded
batches plus complete indexed/eligible/already-identical/blocked/stale counts.
Older versions, failed dependency or ABI policy checks, and ambiguous providers
remain explicit in the report. Cross-source same-name rows stay distinct; the
report includes configured priority and ABI collision decisions. With a
checkpoint and cache root, only identical snapshot, converter, DEB digest, and
unsigned RPM bytes count as already identical.

The inventory planner has three independent space limits. `--max-deb-bytes`
limits ordinary conversion batches (1 MiB by default). A signed package above
that size and at or below `--max-single-package-bytes` (8 MiB by default) is
put in its own singleton stage, never combined with another package.
`--max-job-deb-bytes` (64 MiB by default) bounds cumulative planned payload;
rollover keeps every dependency closure's ordered stages in one job, and a
closure that cannot fit is reported as deferred. Packages above the hard
singleton cap are also reported as deferred. These are separate from provider,
ABI, collision, version, and cycle blockers. No individual DEB is split.

Closures larger than a batch are not classified as dependency failures. The
planner builds dependency edges, collapses strongly connected components, and
packs components dependency-first. A component that itself exceeds the cap is
blocked with an explicit reason. Later batches can cite exact prior package
identities as prerequisites; execution rechecks source snapshot, signed DEB
digest, converter identity, and unsigned RPM cache bytes before excluding a
prerequisite from the current conversion batch.

The nonpublishing workflow dry-runs both signed architectures with the tiered
caps. It selects the smallest real signed two-stage closure with a large
singleton and small prerequisite stage, converts both stages, signs staged
RPMs and metadata with an ephemeral fixture key, and asks DNF to download the
exact closure from those signed local repositories.

The signed inventory also preserves every successfully resolved root closure
with exact source, architecture, version, DEB hash, converter identity, and
dependency edges. `scripts/build-apt-source-global-schedule.py` merges those
closures by that full conversion identity, keeps each root's dependency edges,
and emits deterministic SCC batches and bounded jobs. Exact verified checkpoint
cache entries are treated as already satisfied; package names alone never
deduplicate work. Conflicting SCC contexts and any dependent root are explicitly
deferred.

For manual secret-free staging, first list the saved schedule, then stage one
bounded job or one batch. Keep the same work directory and checkpoint for
resume; each conversion rechecks the current signed source indexes and package
hashes.

```sh
python3 scripts/stage-apt-source-job.py --arch aarch64 --list \
  --work /tmp/dnf-stage --out /tmp/dnf-stage/out \
  --checkpoint /tmp/dnf-stage/checkpoint.json
python3 scripts/stage-apt-source-job.py --arch aarch64 --job-id job-0001 \
  --work /tmp/dnf-stage --out /tmp/dnf-stage/out \
  --checkpoint /tmp/dnf-stage/checkpoint.json
```

The entry point writes and reuses `global-schedule-aarch64.json` under the work
directory. Run jobs in schedule order when a later job cites an earlier
checkpoint prerequisite. It only stages RPMs; it does not sign or publish them.
