# Revision-2 DNF5 key-retention qualification

This isolated qualification branch starts from
`62fd43256766fc6224b3d52bc6bf2ac611837ea3`. It repairs staging evidence for
the exact revision-2 DNF5 payload; it does not rebuild DNF5 or change a
production release.

## Immutable payload input

The workflow downloads `dnf5-fmt12-revision2-pacman` from Actions run
`52261450220`, artifact `18037665739`. It requires the compiled
`dnf5-5.4.2.1-2-aarch64.pkg.tar.xz` SHA-256 to equal
`3b6aabb4c7a9512f1cc40c7876c4f22c66a24b193bade127a76ce914644a7042`, then
converts those unchanged package bytes to RPM. A payload comparison checks
path, mode, content hash, and symlink target for every file under the Termux
prefix. This is a package-format conversion, not a DNF5 rebuild.

The previous RPM SHA-256
`185918fd12da60b22562ab386ac68e16d5be7dc6f89900a770cd21bf61ea366e` remains
unqualified because its ephemeral public key was omitted from the original
staging artifact. It is not used as the replacement RPM.

## Signature and runtime evidence

The repair workflow creates a fresh ephemeral test signer. That key signs the
converted test RPMs and the unchanged DNF5 payload RPM; it is not a production
signing key. Before publishing the private-safe artifact, the workflow verifies
that the DNF5 RPM fails trust validation in a clean RPM keyring, imports the
matching public key, and then requires `rpm -K` to report valid signatures.
The artifact retains the public key, fingerprint, public-key hash, RPM hash,
source-package identity, payload equivalence result, and both clean-keyring
signature results. Private key material stays in the disposable runner and is
removed after artifact upload.

The same job generates a staged bootstrap through the project generator and
runs the existing pinned `proot-termux` ARM64 Bionic MicroVM gate at
`0317fa618432d7350f2f2d7a4bc941144cde5643`. The gate checks actual `dnf5`
execution, the pinned repository key, signed `dnf-hello` install and execution,
history undo, restored sorted installed-NEVRA inventory, and cached RPM
tamper rejection. This MicroVM is not a physical Android device.

While generating the test bootstrap, the disposable runner temporarily uses
revision 1 metadata only to validate the currently published baseline RPM
stack. The generator then replaces that baseline `dnf5` RPM with the
hash-pinned, signed revision-2 test RPM. This change exists only in the runner
workspace and does not alter the branch recipe or published repository.

The resulting RPM has the same NEVRA as the old artifact and is a separate
test artifact with a different signature. It is evidence for the immutable
compiled revision-2 payload only. It is not a production RPM or release.

## Completed run evidence

The successful qualification was run `52390090698`, job `162052143955`, at
workflow head `4da00b8b90760c11f9f2bb1955e74e151f89dbb0` on the dedicated
branch. The source package SHA-256 was
`3b6aabb4c7a9512f1cc40c7876c4f22c66a24b193bade127a76ce914644a7042`.
The separately signed RPM is `dnf5-5.4.2.1-2.aarch64.rpm`, SHA-256
`e97c3563b3e6c2ed278dff6fd49138746caef7c959292a2385eff1eb5295a737`.
Its ephemeral test public key fingerprint is
`72B84267DB634D5241A415CEFCCEC502A960067C`, and the public key SHA-256 is
`c0e5f41f313f310f1c7bd2a32449edeb74d38ffb48a661d637ca0d8602523093`.

The private-safe evidence artifact is `18091176036`, SHA-256
`52b6abdcd2977a14827817d4bbb7bf76ba137b725a3a8beded294ea416d1a5cf`. It
contains the RPM and public key, their checksums, clean-keyring negative and
positive signature results, payload equivalence result, bootstrap checksum,
and guest evidence. The guest gate passed on ARM64 Bionic with SELinux
enforcing: `dnf5 --version`, the pinned repository key check, signed canary
install and execution, tampered RPM rejection, DNF history undo, and restored
sorted installed-NEVRA inventory. The RPM database integrity check is separate
from that inventory comparison.
