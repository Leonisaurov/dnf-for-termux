# ARM64 DNF scriptlet path blocker

## Result

The ARM64 DNF audit at branch commit `c5c42a55136a4f4dc390829456cc2dff5738e5f6`
did not pass its scriptlet gate. GitHub Actions run `53055383171`, job
`164287365244` (`arm64-bionic-scriptlet-audit`), completed with failure. The
run used native aarch64 Termux Runtime PRoot with network isolation.

The RPM transaction log contains all of the following despite RPM printing
`Transaction ID ... finished: 0`:

```text
>>> /data/data/com.termux/files/usr/var/tmp/rpm-tmp.QvnU85: line 3: pip: command not found
>>> FileNotFoundError: [Errno 2] No such file or directory: 'python3.14'
>>> FileNotFoundError: [Errno 2] No such file or directory: '/data/data/com.termux/files/usr/bin/dpkg-query'
```

The transaction-log checker found these errors, and the workflow correctly
returned exit status 1. This is not a clean package/scriptlet qualification.

## Cause established from the exact guest baseline

The workflow pinned bootstrap artifact `18112567673` from run `52445783568`.
Its wrapper SHA-256 is
`cc4f2731acca00a24630e40e4ee5f0c85da10b0e2c73295c6c65fc56c4ff0eac`; its inner
bootstrap SHA-256 is
`48d0b31dc0d37325453c6ca7c76de161c87bbcaffb8d06c9a693d13ba3346388`.
The bootstrap RPM database and the prior runtime evidence identify the
installed package as `rpm-4.18.1-4.aarch64`.

The exact bootstrap file `lib/rpm/macros` sets:

```text
%_install_script_path /sbin:/bin:/usr/sbin:/usr/bin:/usr/X11R6/bin
```

It omits Termux `$PREFIX/bin`. RPM executes package scriptlets with
`%_install_script_path`; the interactive PRoot shell's PATH is not inherited
as a substitute. That accounts for the observed bare `pip`, `python3.14`, and
`dpkg-query` lookups failing in scriptlets even though commands can be found
from the interactive guest shell.

The repository's RPM recipe has a revision-5 change that writes a narrow
`%_install_script_path` containing `$TERMUX_PREFIX/bin`. The ARM64 bootstrap
used by this run is revision 4, so that recipe change was not present in the
guest. The RPM-aware `debpython/files.py` patch in this qualification only
addresses package-file enumeration; it cannot repair the scriptlet child's
PATH. The x86 revision-5 package and fixture evidence do not qualify an ARM64
revision-5 RPM.

## What did pass, and what did not

The run passed the selected signed ARM64 source conversion and signature
checks, local regression tests, pinned bootstrap digest checks, and the
mixed-manager preflight/fixture portions that completed before the final log
gate. The 319-package x86 cache or its evidence is not a substitute for this
ARM64 guest result.

The signed staging artifact was preserved before guest execution as artifact
`18367490871`, 76,861,540 bytes, digest
`sha256:9aa2ac60dd8b2e042dc8e57878524380ba004c4f41b01ed595a481e42471e94b`.
The runtime-output artifact is `18366203461`, 78,455,522 bytes, digest
`sha256:8d9dbacc3df7074902cfb6a1085c3e880cb563146ac30795427345add1fbd95e`.
These are qualification evidence, not production artifacts.

The DNF transaction history/NEVRA comparisons do not clear the scriptlet
errors. The test-only `termux-bionic-system` capability RPM must remain in the
test baseline: the earlier attempt to undo it caused DNF to propose removing
bootstrap packages. No `--ignore-extras`, scriptlet suppression, or ownership
waiver is acceptable.

## Next release gate

Build and verify an architecture-matched ARM64 revision-5 RPM through the
normal pinned Termux package recipe. Before installation, check the exact
NEVRA, signed artifact identity, and package files. In a fresh disposable
ARM64 Bionic guest, make DNF's no-removal transaction plan explicit, install
the candidate, and confirm the installed RPM supplies the intended macro via
`rpm --eval '%{_install_script_path}'`. Then rerun the signed `python-pip`,
`dpkg`, and `python-yt-dlp` transactions and require the existing
fail-closed log scanner to pass on install and undo logs. Verify package
payload and baseline ownership as well as NEVRA state. Until that ARM64
package and runtime gate pass, the ARM64 scriptlet path remains blocked.

The run was Termux Runtime PRoot, not a physical Android phone and not an
SELinux-enforcing MicroVM. The broader source-family audit and full-catalog
qualification also remain incomplete.
