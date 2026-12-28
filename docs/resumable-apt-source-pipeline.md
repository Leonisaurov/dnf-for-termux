# Resumable signed APT source pipeline

`scripts/resume-apt-source-pipeline.py` is a bounded conversion entry point for
the ten Debian/APT repositories pinned in `config/termux-apt-sources.json`.
Each invocation verifies every source's pinned InRelease signer and the signed
Packages index checksum before selecting packages. Pacman is deliberately not
an input.

The plan in `config/termux-source-pipeline.json` is pinned to the same
termux-nix registry revision as the source config. It defines two small batches
and limits each batch to four packages and 128 KiB of signed DEB payload. The
first batch selects `snowflake` from main; the second selects `xcape` from X11
and `bfm` from stable TUR. Dependency closure and exact-version/source/ABI
consistency use the source canary's existing resolver and policy.

The checkpoint captures the plan hash, converter/verifier hashes, all ten
signed source snapshot identities, and every converted package's source, ABI,
priority, DEB digest, unsigned RPM digest, and batch. A retry reuses an RPM only
when the source snapshot and DEB identity still match and the RPM bytes match
the checkpoint. A changed snapshot or code/plan hash fails closed; start with a
new checkpoint for a new snapshot. Checkpoint writes are atomic after each RPM.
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
