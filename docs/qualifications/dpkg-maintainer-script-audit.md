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
