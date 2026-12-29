# x86_64 bootstrap qualification preflight

The x86_64 qualification uses the immutable signed eight-RPM project stack
artifact 18108501870 and its retained public key. The project stack contains
`libpopt-static`, which declares a runtime dependency on `libpopt`; the x86
APT seed file therefore selects `libpopt` from the official signed Termux
APT index. The staged stack is not substituted for that dependency.

The converter closure is architecture-aware and the bootstrap generator runs
an RPM transaction test without `--nodeps` before creating the bootstrap RPM
DB. RPM also reports `/system/bin/sh` as an interpreter requirement for Termux
scriptlets. That path is supplied by Android Bionic and is absent on the Ubuntu
builder. The qualification adds a signed, payload-free `termux-bionic-system`
RPM with ghost path provides for `/system/bin/sh` and `/system/bin/linker64`.
The lightweight Termux Runtime gate verifies both real Bionic paths before and
after installing the generated bootstrap. The generator's existing final RPM
DB population is metadata assembly (`--nodeps --noscripts`); file collisions
are checked separately and every input RPM is hash and signature checked.

This qualification artifact uses disposable keys and remains non-publishing.
It does not qualify an x86 release until the exact archive passes the actual
Termux Runtime DNF entrypoint check.
