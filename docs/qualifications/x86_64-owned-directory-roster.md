# x86_64 bootstrap RPM-owned directory roster

The policy list in `config/termux-bootstrap-owned-directories-x86_64.txt` is derived from the installed RPM headers in the exact bootstrap RPM database, not from extracted filesystem directories.

Provenance:

- Inner bootstrap ZIP SHA-256: `d10250679dc34fcc2f280439a4e39a77a6e7b0222b5f51e5077c5c6916fc975e`
- Extracted `var/lib/rpm/rpmdb.sqlite` SHA-256: `5252f1c95cc79e50615685cc79250537cb97363a9297b74a05d8e3b866b70dac`
- RPM database: 107 rows; SQLite `integrity_check` returned `ok`
- Sorted installed NEVRA inventory: 107 rows; SHA-256 `56b984553f11182ae5d1a93968f9dad673c60d0cde56c2316f0176b4be40e7bd`

The inventory contains four RPM directory entries. The JSON audit records each entry's package, mode, RPM file flags, owner and group. Two `/usr/lib/.build-id*` entries are from `libc++` and carry RPM flag 4096 (ghost); they remain visible in the exact RPM-owned roster. The 661 extracted prefix directories are filesystem structure and are not substituted for RPM ownership.

The source RPM database records and installed NEVRA inventory agree after RPM's `(none)` value for the signing-key pseudo-package is normalized. The roster follows the path-only format used by the aarch64 policy; metadata needed to review mode and flags is in the accompanying JSON.
