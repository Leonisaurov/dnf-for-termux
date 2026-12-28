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

The source-branch baseline run `52259881076` completed successfully at the
exact source head. ARM64 consumer job `161610854835` and x86_64 smoke job
`161610854392` both passed. Its ARM64 plan verified ten signed sources and
counted 5,606 records: 3,310 eligible, 2,243 deferred at the hard size cap,
and 53 blocked. These are the baseline run's dated counts, not the newer
merged-candidate inventory below. It exercised global conversion
de-duplication, incremental conversion and resume, split prerequisite
ordering, and tiered cap handling. It signed staged RPMs and repository
metadata, then used DNF for a three-package download-only transaction and
verified downloaded RPM signatures.

The baseline ARM64 and x86_64 artifacts were IDs `18034344955` and
`18036365197`. These are qualification artifacts, not a complete production
catalog conversion.

The merged-candidate run `52393700232` also passed both jobs. Its ARM64
inventory had 5,613 records: 3,310 eligible, 2,248 deferred, and 55 blocked
(29 missing or versioned providers, 12 source/provider collisions, and 14
superseded versions). Of the deferred set, 627 unique packages exceeded the
hard cap. Its x86_64 inventory had 5,594 records: 3,271 eligible, 2,267
deferred, and 56 blocked (30 missing or versioned providers, 12
source/provider collisions, and 14 superseded versions); 650 unique packages
exceeded the hard cap. Merged-candidate artifacts are ARM64
`18090632408` (`d0ae62d0968290f84f2b44d25f43f480fc4b425c6e47e17f9bd1b0f49d46d71b`)
and x86_64 `18092230287`
(`81b42aaebc33b5e443d1ce9ebb5bf8023977f75230d20d862fe2f2ce72619078`).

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
all records. The latest merged-candidate plan had 2,248 deferrals and 55
blocked ARM64 records: 29 missing/versioned providers, 12 source/provider
collisions, and 14 superseded versions. The x86_64 plan had 2,267 deferrals
and 56 blocked records (30, 12, and 14 in those same categories). Resolving
those records, staging the complete catalog, and any production repository
publication remain separate work. The candidate does not claim full-catalog
or production readiness.
