# DNF integration candidate audit

## Branch ancestry

The candidate merges the previously qualified runtime branch
`qualify/dnf-rev2-key-retention` at
`45c363971b232f46684dfe94495f77c49c0c3c56` with the signed source-pipeline
branch `feat/resumable-apt-source-pipeline` at
`2d7e7a114520c3110f78897974d16aff02709044`. The merge base is
`c485888692e29b08681c48f1b340ff61f05d485f`; `git merge-tree` found no
conflicts. The source-pipeline changes do not overlap any paths changed by
the runtime qualification. The candidate merge commit is
`279fd9d40983788758a4f43312581b8a0ae67e72`.

The candidate preserves the exact qualified revision-2 DNF runtime and the
exact source-pipeline commits. It does not delete the runtime qualification
scripts, evidence, or workflows. No main branch, PR, or published repository
was changed.

## Existing source-pipeline CI evidence

Source branch run `52259881076` completed successfully at the exact source
head. ARM64 consumer job `161610854835` and x86_64 smoke job `161610854392`
both passed. The ARM64 run verified ten signed sources and planned 5,606
records: 3,310 eligible, 2,243 deferred at the hard size cap, and 53 blocked.
It exercised global conversion de-duplication, incremental conversion and
resume, split prerequisite ordering, and tiered cap handling. It signed the
staged RPMs and repository metadata, then used DNF for a three-package
download-only transaction and verified the downloaded RPM signatures.

The associated ARM64 and x86_64 artifacts are IDs `18034344955` and
`18036365197`, with digests recorded in the run metadata. These are
qualification artifacts, not a complete production catalog conversion.

## Candidate regression results

On the merged tree, the focused suite passed 73 tests:

- resumable source pipeline, source inventory planner, canary closure and
  signature policy, and global schedule tests;
- bootstrap project-stack, pinned signing key, RPM signature/NEVRA, and RPM
  database tests;
- fmt ABI preflight tests confirming fmt 12 rejects fmt 11 imports.

The earlier revision-2 MicroVM evidence remains tied to the exact qualified
runtime commit and is unchanged by this merge. No duplicate kernel or DNF
build was run for this audit.

## Remaining work

The source planner accounts for the full inventory, but it has not converted
all records. The latest plan had 2,243 hard-cap deferrals and 53 blocked
records: 29 missing/versioned providers, 12 source/provider collisions, and
12 superseded versions. Resolving those records, staging the complete catalog,
and any production repository publication remain separate work. The candidate
does not claim full-catalog or production readiness.
