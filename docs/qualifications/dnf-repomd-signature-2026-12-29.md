# DNF repository metadata signature qualification

## Scope and starting evidence

This qualification branch is
`qualify/dnf-repomd-signature-2026-12-28`, based on the directory-policy
qualification head
`0d77c16791b46e5c8f90a94bc9d2cb1ec6d69d69`. It does not modify the
catalogue worker or its architecture lane.

The exact signed canary and pinned bootstrap are reused from CI run
`52405476074`:

- Transaction artifact `18094643993`, digest
  `sha256:23af598f04d6bc4e40f8fe151f16512d48df2e17569671652b44ccd6a6d0d1cb`.
- Previous runtime artifact `18095259347`, digest
  `sha256:ffa8c320a197f43ed2d2a7a66c04d1406cc1016728144ffdcd32fd16b27eeec1`.
- Bootstrap wrapper SHA-256
  `52b6abdcd2977a14827817d4bbb7bf76ba137b725a3a8beded294ea416d1a5cf`;
  inner archive SHA-256
  `7de029de6f9164725fcf07dcf98f651e9ef584f0753e9053d103e29da059b8ab`.
- Fixture RPM SHA-256
  `b03cd62875e469ec71a7c1450c7a1287e08f8b6ece373272d74ba08e38923a29`;
  public key fingerprint
  `5939A7A4F01558FFCCCEA6F572453968093DC250`.

The prior MicroVM successfully installed the signed fixture, rejected a
modified cached RPM, and undid the transaction. Its DNF log also contained a
repomd GPG warning before DNF imported the fixture key. The previous runtime
did not determine whether a cold DNF metadata keyring causes a harmless
first-check warning and successful retry, or whether there is a metadata
trust gap. Host GPG separately verifies the original detached metadata
signature with the pinned fixture key.

## Lightweight runtime experiment

The new workflow builds the exact pinned
`proot-termux` commit
`0317fa618432d7350f2f2d7a4bc941144cde5643` and uses the actual
Termux Runtime `termux run --backend proot --isolated=net` entry point on
native ARM64 Bionic. It does not use a MicroVM or claim kernel SELinux
enforcement.

The gate checks:

1. Exact DNF5 version and verified RPM/repomd inputs.
2. A fresh trusted metadata query for exactly
   `hello-tur-0.3-0.aarch64`.
3. A warm `--cacheonly` query using the same cache.
4. Forced refresh with a changed repomd and its original detached signature,
   using a new cache, which must reject the signature.
5. Forced refresh with repomd signed by an ephemeral unrelated key while
   repository configuration still trusts the pinned fixture key, which must
   reject before returning a package.
6. The canary remains uninstalled throughout; network access is denied in
   the PRoot guest and only file-based repository fixtures are enabled.

Only public keys, hashes, logs, and output are uploaded. The wrong-signer
private key is generated and removed on the disposable runner.

## Result

Final diagnostic run `52427623991` passed, job `162178929222`, at workflow
commit `b9cbfe097cc628573ecb1796b1ddbd60cd63e06b`. It ran on native
`ubuntu-24.04-arm` through Termux Runtime PRoot at pinned
`proot-termux` commit `0317fa618432d7350f2f2d7a4bc941144cde5643`.
It used the exact DNF bootstrap inner archive hash and fixture RPM/key listed
above. DNF5 reported `5.4.2.1`; host RPM and GPG verified the fixture RPM
and detached repomd signature before the guest run.

The cold metadata cache produced the exact query result
`hello-tur-0.3-0.aarch64`. The evidence classified the cold-key behavior as
`DNF imported the pinned fixture key and retried`. A warm `--cacheonly`
query using the same cache also returned that exact NEVRA. Repository config
kept `gpgcheck=1`, `repo_gpgcheck=1`, and
`skip_if_unavailable=0`. The guest used only local file repositories and
PRoot's network-deny policy.

Two fresh-cache negative cases failed closed before returning a package:

- Appending whitespace to repomd while keeping its detached signature intact
  produced `repomd.xml GPG signature verification error: Bad GPG signature`.
- Replacing the detached signature with one made by an unrelated ephemeral
  signer, while retaining the pinned fixture public key in repo config,
  produced the same signature verification failure. The unrelated private
  key was not uploaded.

The canary remained uninstalled. No package install or rollback was attempted
in this metadata-only PRoot gate; the preceding enforcing MicroVM run remains
the install/execute/tamper/undo evidence.

The secret-free evidence artifact is `18103809496`, SHA-256
`2ccf753e33953ea10c0b0d5b138c2ea45b9f91028fb3600390fd8cb283481539`.
It contains the exact RPM hash, key fingerprint, bootstrap/runtime identity,
cold and warm query logs, negative-case logs, key-state summary, and result.
The workflow explicitly removed its disposable PRoot store and ephemeral
wrong-signer key directory after upload.

The original repomd warning is explained by DNF's cold-key retry path in this
fixture: DNF first encounters metadata with a cold repository-key cache,
imports the configured pinned public key, retries, and returns the exact
signed package metadata. The altered and unrelated-signer cases still fail.
This qualifies the isolated fixture on Termux Runtime PRoot; it does not
qualify physical Android or enforcing SELinux behavior.
