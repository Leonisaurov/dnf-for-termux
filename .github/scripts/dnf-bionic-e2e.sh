#!/usr/bin/env bash
set -euo pipefail

image="${1:?microVM image directory required}"
rootfs_image="${2:?Termux rootfs image required}"
overlay="${3:?disposable overlay path required}"
out="${4:?evidence directory required}"
runtime="$GITHUB_WORKSPACE/proot-termux/termux-runtime"
prefix=/data/data/com.termux/files/usr
mkdir -p "$out"
run_number=0

run_guest() {
  run_number=$((run_number + 1))
  local json="$out/guest-$run_number.json"
  python3 "$runtime/microvm/run-microvm.py" \
    --image "$image" --arch aarch64 --rootfs-image "$rootfs_image" \
    --persistent-overlay "$overlay" --mode auto --timeout 1800 --network \
    --no-pty --json-out "$json" \
    --env "PATH=$prefix/bin" --env "LD_LIBRARY_PATH=$prefix/lib" \
    -- "$@"
  python3 - "$json" <<'PY'
import json, sys
result = json.load(open(sys.argv[1], encoding="utf-8"))
assert result.get("ok") is True, result
assert result.get("arch") == "aarch64", result
assert str(result.get("enforce_boot")) == "1", result
assert result.get("exit_code") == 0, result
print("Verified ARM64 Bionic microVM, SELinux enforcing, command exit 0", file=sys.stderr)
PY
}

echo "Test target: isolated Android/Bionic AArch64 guest; overlay=$overlay"
run_guest "$prefix/bin/dnf5" --version
run_guest "$prefix/bin/dnf5" repolist

run_guest "$prefix/bin/rpm" -qa | LC_ALL=C sort > "$out/rpmdb-before.txt"
if grep -Eq '^dnf-hello-[^[:space:]]+$' "$out/rpmdb-before.txt"; then
  echo "FAIL: dnf-hello was already installed before the disposable transaction" >&2
  exit 1
fi

# Confirm bootstrap generation imported the repository's pinned key before the
# first transaction; DNF retains its normal signature checks throughout.
run_guest "$prefix/bin/rpm" -qa 'gpg-pubkey*' --qf '%{NAME}-%{VERSION}-%{RELEASE}\n' \
  | tee "$out/guest-initial-pinned-keys.txt"
grep -E '^gpg-pubkey-6aa25ec9-' "$out/guest-initial-pinned-keys.txt"

cache_dir="$prefix/var/cache/dnf-rev2-e2e"
run_guest "$prefix/bin/dnf5" --setopt=keepcache=True \
  --setopt="cachedir=$cache_dir" --assumeyes install dnf-hello
run_guest "$prefix/bin/rpm" -qa | LC_ALL=C sort > "$out/rpmdb-installed.txt"
grep -Eq '^dnf-hello-[^[:space:]]+$' "$out/rpmdb-installed.txt"
run_guest "$prefix/bin/sh" -c 'set -eu
cached=$(find /data/data/com.termux/files/usr/var/cache/dnf-rev2-e2e -type f -name "dnf-hello*.rpm" -print -quit)
[ -n "$cached" ] || { echo "FAIL: signed dnf-hello RPM not retained in cache" >&2; exit 1; }
tampered=/data/data/com.termux/files/usr/tmp/dnf-hello-tampered.rpm
cp "$cached" "$tampered"
printf x >> "$tampered"
if /data/data/com.termux/files/usr/bin/rpm -K "$tampered" > /data/data/com.termux/files/usr/tmp/tamper-check.txt 2>&1; then
  cat /data/data/com.termux/files/usr/tmp/tamper-check.txt
  echo "FAIL: rpm accepted tampered dnf-hello package" >&2
  exit 1
fi
cat /data/data/com.termux/files/usr/tmp/tamper-check.txt
grep -Eq "NOT OK|BAD" /data/data/com.termux/files/usr/tmp/tamper-check.txt
rm -f "$tampered" /data/data/com.termux/files/usr/tmp/tamper-check.txt
echo "PASS: pinned repository key is present and tampered RPM is rejected"'
run_guest "$prefix/bin/dnf-hello" | tee "$out/dnf-hello-output.txt"
grep -Fx 'dnf5 funciona en Termux!' "$out/dnf-hello-output.txt"

run_guest "$prefix/bin/dnf5" history list | tee "$out/history-installed.txt"
run_guest "$prefix/bin/dnf5" history info last | tee "$out/history-last.txt"
grep -Fq 'dnf-hello' "$out/history-last.txt"
run_guest "$prefix/bin/dnf5" --assumeyes history undo last

run_guest "$prefix/bin/rpm" -qa | LC_ALL=C sort > "$out/rpmdb-after-undo.txt"
cmp "$out/rpmdb-before.txt" "$out/rpmdb-after-undo.txt"
run_guest "$prefix/bin/dnf5" history list | tee "$out/history-undone.txt"
echo "PASS: signed dnf-hello install, execution, history, undo, and installed NEVRA inventory restoration"
echo "RPM database integrity is verified separately; this is the sorted installed NEVRA inventory, not byte-for-byte rpmdb equality."
