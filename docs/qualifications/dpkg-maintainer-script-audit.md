# Source-bound dpkg maintainer-script audit

The x86 qualification workflow scans every DEB in its selected, authenticated
Termux source closure before the guest transaction. It binds each extracted
control record to the source manifest's exact DEB SHA-256 and checks package,
version, and architecture with `dpkg-deb`. The manifest also has to identify
the verified InRelease/index hashes and signing-key fingerprint for every
source represented in the closure.

The JSON report records the control-script hashes (`preinst`, `postinst`,
`prerm`, and `postrm`), declarative trigger lines, conffile paths, and
conservative command-reference findings. It is an inventory, not evidence that
a command ran successfully. Runtime qualification remains separate. Package
logs are checked for command-not-found and scriptlet failures even where RPM
returns success.

The initial x86 inventory used a literal command-reference scan. That scan
could miss absolute and `$PREFIX`-qualified executable paths and could count
documentation mentions. It also did not classify runtime evidence by helper.
The follow-up ARM64 workflow changes the static scan to shell executable
positions, adds positive fixtures for absolute and `$PREFIX` paths and
negative fixtures for comments/documentation, and sends yt-dlp install,
runtime, and undo transcripts through the same scriptlet-log checker. Those
new checks are pending their hosted run and do not retroactively strengthen
the earlier x86 inventory.

The current classifications are deliberately narrow:

| Reference | Current classification |
| --- | --- |
| `py3compile`, `py3clean`, `dpkg-query` | Scoped Termux adapter, tested against dpkg and RPM inventories |
| `update-alternatives` | Scoped source rewrite with a verified Termux provider |
| `cpan` | Exact xdg-utils rewrite to a source-pinned offline `File::MimeInfo` bundle |
| MIME, desktop, GTK, schema, and pixbuf helpers | Native command references; require package closure, scriptlet PATH, and runtime checks |
| `dpkg -L`, `dpkg --compare-versions`, `dpkg-trigger`, diversions, maintscript helper, debconf, ucf, `ldconfig` | Unresolved or narrowly package-specific; no general shim is asserted |

The report's scope is the selected source closure, not every package in the
Termux catalogs. The yt-dlp gate additionally checks the installed entrypoint,
shebang, Python interpreter, default `sys.path`, module location, RPM file
ownership, and DNF history undo in the native x86 Bionic PRoot guest. It does
not claim a physical Android-device run.

## x86 runtime evidence, 2026-12-31

The source-bound audit and runtime gate passed on branch
`qualify/x86-supertux-parent-policy-2026-12-31`, commit
`a71c4c0f113b9f3a30462765c67a485421b2c39e`, Actions run `53048929322`, job
`164266266564`. The run verified two signed source indexes, Termux main and
Termux X11, both with source key fingerprint
`CC72CF8BA7DBFA0182877D045A897D96E57CF20C`. It scanned all 146 exact DEBs in
the selected SuperTux plus `python-yt-dlp` dependency closure. The audit found
eight direct helper families in that closure: `cpan`, `update-alternatives`,
the six native MIME/desktop/GTK/schema/pixbuf helpers listed above. It found no
direct references to dpkg-query, dpkg -L, dpkg version comparison/triggers,
py3compile/py3clean, ldconfig, diversions, maintscript helper, debconf, or ucf
in these 146 DEBs. This is a literal command-reference scan, so indirect or
dynamically constructed invocations and packages outside the selected closure
remain outside this result.

The guest was the pinned native x86_64 Termux Runtime PRoot backend, not a
physical Android device and not an SELinux-enforcing MicroVM. The signed
`python-yt-dlp` transaction installed version `2026.12.12-1`; with `PYTHONPATH`
unset, the command ran, Python imported the module from its normal Termux
site-packages directory, and RPM reported both paths owned by the package.
DNF history undo returned the sorted RPM NEVRA inventory to its pre-install
state and removed both package payload paths.

Observed guest output:

```text
yt-dlp path: /data/data/com.termux/files/usr/bin/yt-dlp
yt-dlp shebang: #!/data/data/com.termux/files/usr/bin/python3.14
2026.12.12
python: /data/data/com.termux/files/usr/bin/python
yt_dlp: /data/data/com.termux/files/usr/lib/python3.14/site-packages/yt_dlp/__init__.py
sys.path: ['', '/data/data/com.termux/files/usr/lib/python314.zip', '/data/data/com.termux/files/usr/lib/python3.14', '/data/data/com.termux/files/usr/lib/python3.14/lib-dynload', '/data/data/com.termux/files/usr/lib/python3.14/site-packages']
python-yt-dlp-2026.12.12-1.x86_64
python-yt-dlp-2026.12.12-1.x86_64
PASS: yt-dlp entrypoint and module payload paths are absent after DNF history undo.
PASS: signed yt-dlp installed and ran with default Termux Python search paths; DNF history undo restored NEVRAs and removed its unowned entrypoints.
```

The full workflow reported `PASS: scanned 14 DNF transaction logs; no
scriptlet failure or missing command.` That automatic log scan covered the
SuperTux and Fortune transaction logs; the separate yt-dlp install and undo
logs were inspected directly and contained no scriptlet failure or missing
command. The run's immutable artifact is `18364003105`,
`dnf-x86-supertux-53048929322`, 747,484,014 bytes, digest
`sha256:04df0199f945702aad2212e09d16cd22c94dbdc7ce7f9bd07aef2c60bc9cdd4b`.
It contains the signed source manifest, audit JSON and summary, staged RPMs,
and the captured yt-dlp runtime/undo logs.

The same run passed SuperTux version smoke (`supertux2 v0.7.0.1`), both
Fortune/SuperTux order gates, RPM ownership projection, and history rollback
checks. It did not test graphical rendering or gameplay, D-Bus `ListNames`,
all Termux packages, ARM64, or a physical Android installation. On the absent
`share/games` parent case, history undo leaves an empty unowned mode-0755
directory; the gate checks that state explicitly. This is not a claim of full
filesystem rollback.
