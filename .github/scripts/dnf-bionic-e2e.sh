#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

PREFIX=/data/data/com.termux/files/usr
export PREFIX
export HOME=/data/data/com.termux/files/home
export PATH="$PREFIX/bin:$PREFIX/bin/applets"
export LD_LIBRARY_PATH="$PREFIX/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export TMPDIR=/data/data/com.termux/files/usr/tmp
mkdir -p "$HOME" "$TMPDIR"

dnf="$PREFIX/bin/dnf5"
rpm="$PREFIX/bin/rpm"
echo "guest: uname=$(uname -m) linker=$PREFIX/bin/dnf5"
test "$(uname -m)" = aarch64
test -x "$dnf"
test -x "$rpm"

"$dnf" --version
"$dnf" repolist
if "$rpm" -q dnf-hello >/dev/null 2>&1; then
  echo "FAIL: dnf-hello was already installed before the disposable transaction" >&2
  exit 1
fi

"$rpm" -qa | LC_ALL=C sort > "$TMPDIR/rpmdb-before.txt"
"$dnf" --assumeyes install dnf-hello
"$rpm" -q dnf-hello
"$PREFIX/bin/dnf-hello" | tee "$TMPDIR/dnf-hello-output.txt"
grep -Fx 'dnf5 funciona en Termux!' "$TMPDIR/dnf-hello-output.txt"
"$rpm" -qa | LC_ALL=C sort > "$TMPDIR/rpmdb-installed.txt"
grep -Eq '^dnf-hello-[^[:space:]]+$' "$TMPDIR/rpmdb-installed.txt"

"$dnf" history list | tee "$TMPDIR/history-installed.txt"
"$dnf" history info last | tee "$TMPDIR/history-last.txt"
grep -Fq 'dnf-hello' "$TMPDIR/history-last.txt"
"$dnf" --assumeyes history undo last

if "$rpm" -q dnf-hello >/dev/null 2>&1; then
  echo "FAIL: dnf-hello remains installed after history undo" >&2
  exit 1
fi
test ! -e "$PREFIX/bin/dnf-hello"
"$rpm" -qa | LC_ALL=C sort > "$TMPDIR/rpmdb-after-undo.txt"
cmp "$TMPDIR/rpmdb-before.txt" "$TMPDIR/rpmdb-after-undo.txt"
"$dnf" history list | tee "$TMPDIR/history-undone.txt"
echo "PASS: signed dnf-hello install, execution, history, undo, and exact RPM DB restoration"
