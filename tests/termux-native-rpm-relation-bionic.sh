#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -ne 6 ]; then
  echo "usage: $0 TERMUX_PREFIX RUNTIME_EXECUTABLE RUNTIME_STORE RPM_REV5_REPO RPM_REV5_PUBLIC_KEY RPM_REV5_SHA256_FILE" >&2
  exit 2
fi
prefix="$1"
runtime="$2"
store="$3"
rev5_repo="$4"
rev5_public="$5"
rpm_hash="$6"
rev5_rpm="$(find "$rev5_repo" -maxdepth 1 -type f -name 'rpm-4.18.1-5.aarch64.rpm' -print -quit 2>/dev/null || true)"
printf 'fixture inputs: prefix=%s repo=%s public-key=%s sha-file=%s rpm=%s\n' \
  "$prefix" "$rev5_repo" "$rev5_public" "$rpm_hash" "${rev5_rpm:-missing}"
for tool in rpm rpmbuild gpg createrepo_c python3; do
  tool_path="$(command -v "$tool" || true)"
  if [ -z "$tool_path" ]; then
    echo "missing host fixture tool: $tool" >&2
    exit 2
  fi
  printf 'host tool %s=%s\n' "$tool" "$tool_path"
done
if [ -z "$rev5_rpm" ] || [ ! -s "$rev5_repo/repodata/repomd.xml.asc" ] || [ ! -s "$rev5_public" ] || [ ! -s "$rpm_hash" ]; then
  echo 'missing pinned RPM revision-5 repository, signer, or checksum input' >&2
  find "$(dirname "$rev5_repo")" -maxdepth 3 -type f -print 2>&1 | head -100 >&2 || true
  exit 2
fi
expected_rev5_sha="$(awk 'NR==1 {print $1}' "$rpm_hash")"
test "${#expected_rev5_sha}" -eq 64
runtime_run() { TERMUX_RUNTIME_STORE="$store" "$runtime" run --backend proot --isolated=net -- "$@"; }
inventory() {
  runtime_run rpm -qa --qf '[%{NAME}-%{VERSION}-%{RELEASE}.%{ARCH}\n]' | LC_ALL=C sort
}

work="$RUNNER_TEMP/bionic-relation-fixture"
top="$work/rpmbuild"
mkdir -p "$top"/{BUILD,BUILDROOT,RPMS,SOURCES,SPECS,SRPMS} "$work/host-rpmdb" "$work/home"
export HOME="$work/home"
export GNUPGHOME="$work/gnupg"
trap 'rm -rf "$GNUPGHOME" "$HOME"' EXIT
install -d -m 0700 "$GNUPGHOME"
gpg --batch --pinentry-mode loopback --passphrase '' \
  --quick-generate-key 'DNF Bionic relation fixture <fixture@invalid>' rsa2048 sign 1d
key_fpr="$(gpg --batch --with-colons --list-secret-keys | awk -F: '$1=="fpr" {print $10; exit}')"
test -n "$key_fpr"
public_key="$work/public.asc"
gpg --batch --armor --export "$key_fpr" > "$public_key"
rpm --dbpath "$work/host-rpmdb" --initdb
rpm --dbpath "$work/host-rpmdb" --import "$public_key"
printf '%%_gpg_name %s\n%%__gpg_sign_cmd %s --batch --no-tty --no-verbose --no-armor --output %%{__signature_filename} --detach-sign --local-user %%{_gpg_name} %%{__plaintext_filename}\n' \
  "$key_fpr" "$(command -v gpg)" > "$HOME/.rpmmacros"

make_rpm() {
  local name="$1" version="$2" release="$3" requires="$4" provides="$5"
  local spec="$top/SPECS/$name-$version.spec"
  cat > "$spec" <<EOF
Name: $name
Version: $version
Release: $release
Summary: Disposable Bionic relation solver fixture
License: MIT
BuildArch: noarch
${requires:+Requires: $requires}
${provides:+Provides: $provides}
%description
Synthetic package for native Termux/Bionic DNF5 relation qualification.
%install
install -D -m 0644 /dev/null %{buildroot}%{_datadir}/doc/$name/payload
%files
%{_datadir}/doc/$name/payload
EOF
  rpmbuild --define "_topdir $top" --define '_buildhost native-bionic-qualification' -bb "$spec" >/dev/null
  local rpm_file="$top/RPMS/noarch/$name-$version-$release.noarch.rpm"
  test -s "$rpm_file"
  cp "$rpm_file" "$work/"
  rpm --addsign "$work/$(basename "$rpm_file")"
  rpm --dbpath "$work/host-rpmdb" -K "$work/$(basename "$rpm_file")" \
    | tee -a "$work/host-signature-checks.txt" | grep -Eq 'digests signatures OK'
}

make_fs_rpm() {
  local name="$1" case_name="$2" leaf="$3" content="$4"
  local spec="$top/SPECS/$name-1.spec"
  cat > "$spec" <<EOF
Name: $name
Version: 1
Release: 1
Summary: Disposable Bionic filesystem transaction fixture
License: MIT
BuildArch: noarch
%define _prefix /data/data/com.termux/files/usr
%define _datadir /data/data/com.termux/files/usr/share
%description
Synthetic package for native Termux/Bionic directory ownership qualification.
%install
install -d -m 0750 %{buildroot}%{_datadir}/dnf5-fs/$case_name
printf '%s' '$content' > %{buildroot}%{_datadir}/dnf5-fs/$case_name/$leaf
chmod 0644 %{buildroot}%{_datadir}/dnf5-fs/$case_name/$leaf
%files
%dir %attr(0750,root,root) %{_datadir}/dnf5-fs/$case_name
%attr(0644,root,root) %{_datadir}/dnf5-fs/$case_name/$leaf
EOF
  rpmbuild --define "_topdir $top" --define '_buildhost native-bionic-qualification' \
    -bb "$spec" >/dev/null
  local rpm_file="$top/RPMS/noarch/$name-1-1.noarch.rpm"
  test -s "$rpm_file"
  cp "$rpm_file" "$work/"
  rpm --addsign "$work/$(basename "$rpm_file")"
  rpm --dbpath "$work/host-rpmdb" -K "$work/$(basename "$rpm_file")" \
    | tee -a "$work/host-signature-checks.txt" | grep -Eq 'digests signatures OK'
}

make_repo() {
  local repo="$1"; shift
  mkdir -p "$repo"
  cp "$@" "$repo/"
  createrepo_c "$repo" >/dev/null
  gpg --batch --yes --armor --detach-sign --output "$repo/repodata/repomd.xml.asc" \
    "$repo/repodata/repomd.xml"
}

make_rpm fixture-exact-api 2.0 1 '' ''
make_rpm fixture-exact-api 1.0 1 '' ''
make_rpm fixture-virtual-high 1 1 '' 'virtual-api = 2:1.0-1'
make_rpm fixture-virtual-low 1 1 '' 'virtual-api = 2:1.0~rc1-1'
make_rpm fixture-consumer-exact 1 1 'fixture-exact-api >= 2.0-1' ''
make_rpm fixture-consumer-alt 1 1 '(fixture-exact-api >= 2.0-1 or virtual-api >= 2:1.0~rc1-1)' ''
make_rpm fixture-consumer-wrong-version 1 1 'virtual-api >= 2:1.0-1' ''
make_rpm fixture-legacy-owner 1 1 '' ''
make_rpm fixture-safe-consumer 1 1 '' ''
make_fs_rpm fixture-shared-ab-owner shared-ab owner.payload owner-ab
make_fs_rpm fixture-shared-ab-peer shared-ab peer.payload peer-ab
make_fs_rpm fixture-shared-ba-owner shared-ba owner.payload owner-ba
make_fs_rpm fixture-shared-ba-peer shared-ba peer.payload peer-ba
make_fs_rpm fixture-shared-empty-owner initially-absent owner.payload owner-empty
make_fs_rpm fixture-shared-empty-peer initially-absent peer.payload peer-empty
make_fs_rpm fixture-collision-owner collision shared.payload original-owner
make_fs_rpm fixture-collision-takeover collision shared.payload rejected-takeover
make_fs_rpm fixture-parent-probe parent-probe payload should-not-appear

make_repo "$work/repo-good" \
  "$work/fixture-exact-api-2.0-1.noarch.rpm" \
  "$work/fixture-consumer-exact-1-1.noarch.rpm"
make_repo "$work/repo-alt" \
  "$work/fixture-exact-api-1.0-1.noarch.rpm" \
  "$work/fixture-virtual-high-1-1.noarch.rpm" \
  "$work/fixture-consumer-alt-1-1.noarch.rpm"
make_repo "$work/repo-wrong" \
  "$work/fixture-virtual-low-1-1.noarch.rpm" \
  "$work/fixture-consumer-wrong-version-1-1.noarch.rpm"
make_repo "$work/repo-keep" \
  "$work/fixture-legacy-owner-1-1.noarch.rpm" \
  "$work/fixture-safe-consumer-1-1.noarch.rpm"
make_repo "$work/repo-fs" \
  "$work/fixture-shared-ab-owner-1-1.noarch.rpm" \
  "$work/fixture-shared-ab-peer-1-1.noarch.rpm" \
  "$work/fixture-shared-ba-owner-1-1.noarch.rpm" \
  "$work/fixture-shared-ba-peer-1-1.noarch.rpm" \
  "$work/fixture-shared-empty-owner-1-1.noarch.rpm" \
  "$work/fixture-shared-empty-peer-1-1.noarch.rpm" \
  "$work/fixture-collision-owner-1-1.noarch.rpm" \
  "$work/fixture-collision-takeover-1-1.noarch.rpm" \
  "$work/fixture-parent-probe-1-1.noarch.rpm"
make_repo "$work/repo-rpm-rev5" "$rev5_rpm"
printf 'RPM revision-5 payload is reused unchanged; only isolated repodata is freshly test-signed. sha256=%s\n' \
  "$expected_rev5_sha"
cp -a "$work/repo-good" "$work/repo-tampered"
printf ' ' >> "$work/repo-tampered/repodata/repomd.xml"

repo_root="$prefix/var/tmp/dnf5-native-relation"
install -d -m 0755 "$repo_root"
cp -a "$work/repo-rpm-rev5" "$repo_root/rpm-rev5"
cp "$rev5_public" "$repo_root/rpm-rev5-public.asc"
cat > "$prefix/etc/yum.repos.d/native-relation-rpm-rev5.repo" <<EOF
[native-relation-rpm-rev5]
name=Previously qualified test-signed ARM64 RPM revision 5
baseurl=file:///data/data/com.termux/files/usr/var/tmp/dnf5-native-relation/rpm-rev5
enabled=1
gpgcheck=1
repo_gpgcheck=1
skip_if_unavailable=0
gpgkey=file:///data/data/com.termux/files/usr/var/tmp/dnf5-native-relation/public.asc
metadata_expire=0
EOF
for name in good alt wrong keep fs tampered; do
  cp -a "$work/repo-$name" "$repo_root/repo-$name"
  cat > "$prefix/etc/yum.repos.d/native-relation-$name.repo" <<EOF
[native-relation-$name]
name=Native Bionic relation fixture ($name)
baseurl=file:///data/data/com.termux/files/usr/var/tmp/dnf5-native-relation/repo-$name
enabled=1
gpgcheck=1
repo_gpgcheck=1
skip_if_unavailable=0
gpgkey=file:///data/data/com.termux/files/usr/var/tmp/dnf5-native-relation/public.asc
metadata_expire=0
EOF
done
cp "$public_key" "$repo_root/public.asc"
printf '%s  %s\n' "$expected_rev5_sha" "$rev5_rpm" | sha256sum --check
runtime_run rpm --import /data/data/com.termux/files/usr/var/tmp/dnf5-native-relation/rpm-rev5-public.asc
runtime_run rpm --import /data/data/com.termux/files/usr/var/tmp/dnf5-native-relation/public.asc

rpm_nevra="$(runtime_run rpm -q rpm --qf '%{VERSION}-%{RELEASE}.%{ARCH}')"
dnf_version="$(runtime_run dnf5 --version)"
printf 'Bionic RPM package: %s\n' "$rpm_nevra"
printf '%s\n' "$dnf_version"
test "$rpm_nevra" = '4.18.1-4.aarch64'
grep -Fx 'dnf5 version 5.4.2.1' <<<"$dnf_version"
inventory > "$work/rpm-rev5-inventory-before.txt"
grep -Fx 'rpm-4.18.1-4.aarch64' "$work/rpm-rev5-inventory-before.txt"
runtime_run rpm -K /data/data/com.termux/files/usr/var/tmp/dnf5-native-relation/rpm-rev5/rpm-4.18.1-5.aarch64.rpm \
  | tee "$work/rpm-rev5-guest-signature.txt" | grep -Eq 'digests signatures OK'
runtime_run dnf5 --assumeyes repoquery --available --disablerepo='*' \
  --enablerepo=native-relation-rpm-rev5 --queryformat='%{name}-%{version}-%{release}.%{arch}' rpm \
  | tee "$work/rpm-rev5-repoquery.txt"
grep -Fx 'rpm-4.18.1-5.aarch64' "$work/rpm-rev5-repoquery.txt"
set +e
runtime_run dnf5 --assumeno --disablerepo='*' --enablerepo=native-relation-rpm-rev5 \
  install rpm-4.18.1-5.aarch64 > "$work/rpm-rev5-plan.txt" 2>&1
plan_status=$?
set -e
printf 'assumeno-exit=%s\n' "$plan_status" | tee "$work/rpm-rev5-plan-status.txt"
cat "$work/rpm-rev5-plan.txt"
if [ "$plan_status" -gt 1 ]; then echo 'RPM revision-5 DNF plan failed'; exit "$plan_status"; fi
grep -q 'Transaction Summary' "$work/rpm-rev5-plan.txt"
grep -q '4.18.1-5' "$work/rpm-rev5-plan.txt"
grep -Eiq 'Upgrading:[[:space:]]+1 package' "$work/rpm-rev5-plan.txt"
grep -Eiq 'Replacing:[[:space:]]+1 package' "$work/rpm-rev5-plan.txt"
grep -E '^[[:space:]]+rpm[[:space:]]+aarch64[[:space:]]+0:4\.18\.1-5[[:space:]]+native-relation-rpm-rev5[[:space:]]' \
  "$work/rpm-rev5-plan.txt"
grep -E '^[[:space:]]+replacing rpm[[:space:]]+aarch64[[:space:]]+0:4\.18\.1-4[[:space:]]' \
  "$work/rpm-rev5-plan.txt"
if grep -Eiq '^[[:space:]]+(Installing|Downgrading|Reinstalling):[[:space:]]+[1-9]|Removing:|Removing unused dependencies:' \
  "$work/rpm-rev5-plan.txt"; then
  echo 'refusing RPM revision-5 plan with additional package actions' >&2
  exit 1
fi
runtime_run dnf5 --assumeyes --disablerepo='*' --enablerepo=native-relation-rpm-rev5 \
  install rpm-4.18.1-5.aarch64 | tee "$work/rpm-rev5-install.txt"
test "$(runtime_run rpm -q rpm --qf '%{VERSION}-%{RELEASE}.%{ARCH}')" = '4.18.1-5.aarch64'
runtime_run rpm --eval '%{_install_script_path}' | tee "$work/rpm-rev5-scriptlet-path.txt"
grep -Fx '/data/data/com.termux/files/usr/bin:/sbin:/bin:/usr/sbin:/usr/bin:/usr/X11R6/bin' \
  "$work/rpm-rev5-scriptlet-path.txt"
runtime_run rpm -qa --qf '[%{NAME}-%{VERSION}-%{RELEASE}.%{ARCH}\n]' \
  | LC_ALL=C sort > "$work/rpm-rev5-inventory.txt"
grep -Fx 'rpm-4.18.1-5.aarch64' "$work/rpm-rev5-inventory.txt"
grep -v -E '^rpm-4\.18\.1-[45]\.aarch64$' "$work/rpm-rev5-inventory-before.txt" \
  > "$work/rpm-rev5-inventory-before-rest.txt"
grep -v -E '^rpm-4\.18\.1-[45]\.aarch64$' "$work/rpm-rev5-inventory.txt" \
  > "$work/rpm-rev5-inventory-after-rest.txt"
diff -u "$work/rpm-rev5-inventory-before-rest.txt" "$work/rpm-rev5-inventory-after-rest.txt"
echo 'PASS: test-signed rpm-4.18.1-5 upgraded in native ARM64 Bionic; scriptlet macro is loaded.'

history_undo() {
  local repo_id="$1" history_id="$2" before_id="$3"
  runtime_run dnf5 --assumeyes --disablerepo='*' --enablerepo="$repo_id" \
    history undo "$history_id"
  test "$(inventory | sha256sum | awk '{print $1}')" = "$before_id"
}
guest_path_snapshot() {
  local path="$1"
  runtime_run stat -c '%F|%a|%u|%g|%i' "$path"
}
latest_history_id() {
  local history_id
  history_id="$(runtime_run dnf5 history list | awk '/^[[:space:]]*[0-9]+[[:space:]]/ {if ($1+0 > max) max=$1+0} END {if (max) print max}')"
  test -n "$history_id"
  printf '%s\n' "$history_id"
}

baseline_hash="$(inventory | sha256sum | awk '{print $1}')"
runtime_run dnf5 --assumeyes --disablerepo='*' --enablerepo=native-relation-good \
  install fixture-consumer-exact
runtime_run rpm -q --qf '%{NAME}\n' fixture-exact-api | grep -Fx fixture-exact-api
exact_history_id="$(latest_history_id)"
history_undo native-relation-good "$exact_history_id" "$baseline_hash"

runtime_run dnf5 --assumeyes --disablerepo='*' --enablerepo=native-relation-alt \
  install fixture-consumer-alt
runtime_run rpm -q --qf '%{NAME}\n' fixture-virtual-high | grep -Fx fixture-virtual-high
if runtime_run rpm -q fixture-exact-api >/dev/null 2>&1; then
  echo 'Bionic DNF5 installed the too-old exact package for the rich alternative' >&2
  exit 1
fi
alt_history_id="$(latest_history_id)"
history_undo native-relation-alt "$alt_history_id" "$baseline_hash"

if runtime_run dnf5 --assumeyes --disablerepo='*' --enablerepo=native-relation-wrong \
  install fixture-consumer-wrong-version >"$work/wrong-version.log" 2>&1; then
  echo 'Bionic DNF5 accepted a virtual provider below the required tilde/epoch EVR' >&2
  exit 1
fi
grep -Eqi 'nothing provides|cannot install|no provider|requires.*virtual-api' "$work/wrong-version.log"
test "$(inventory | sha256sum | awk '{print $1}')" = "$baseline_hash"
echo 'expected rejection: virtual-api 2:1.0~rc1-1 does not satisfy >= 2:1.0-1'

if runtime_run dnf5 --refresh --assumeyes --disablerepo='*' --enablerepo=native-relation-tampered \
  makecache >"$work/tampered-metadata.log" 2>&1; then
  echo 'Bionic DNF5 accepted tampered repomd.xml with repo_gpgcheck enabled' >&2
  exit 1
fi
grep -Eqi 'signature|gpg|repomd|metadata' "$work/tampered-metadata.log"
echo 'expected rejection: tampered repomd.xml failed repo_gpgcheck'

runtime_run dnf5 --assumeyes --disablerepo='*' --enablerepo=native-relation-keep \
  install fixture-legacy-owner
legacy_history_id="$(latest_history_id)"
legacy_inventory_hash="$(inventory | sha256sum | awk '{print $1}')"
runtime_run dnf5 --assumeyes --disablerepo='*' --enablerepo=native-relation-keep \
  install fixture-safe-consumer
runtime_run rpm -q --qf '%{NAME}\n' fixture-legacy-owner | grep -Fx fixture-legacy-owner
test -z "$(rpm --dbpath "$work/host-rpmdb" -qp --obsoletes "$work/fixture-safe-consumer-1-1.noarch.rpm")"
safe_history_id="$(latest_history_id)"
history_undo native-relation-keep "$safe_history_id" "$legacy_inventory_hash"
runtime_run rpm -q --qf '%{NAME}\n' fixture-legacy-owner | grep -Fx fixture-legacy-owner
history_undo native-relation-keep "$legacy_history_id" "$baseline_hash"
if runtime_run rpm -q fixture-legacy-owner >/dev/null 2>&1; then
  echo 'legacy owner remains installed after undoing its own transaction' >&2
  exit 1
fi

# Both transaction orders share an explicitly owned directory. Preserve an
# unrelated pre-existing sentinel and its exact directory metadata through
# each install and reverse-order history undo. RPM inventory is checked
# separately from filesystem observations.
set -x
for order in ab ba; do
  shared_dir="/data/data/com.termux/files/usr/share/dnf5-fs/shared-$order"
  sentinel="$shared_dir/preexisting.sentinel"
  runtime_run install -d -m 0750 "$shared_dir"
  runtime_run sh -c 'printf sentinel-bytes > "$1"' sh "$sentinel"
  pre_dir_stat="$(guest_path_snapshot "$shared_dir")"
  pre_sentinel_sha="$(runtime_run sha256sum "$sentinel" | awk '{print $1}')"
  shared_baseline_hash="$(inventory | sha256sum | awk '{print $1}')"
  if [ "$order" = ab ]; then
    first=fixture-shared-ab-owner
    second=fixture-shared-ab-peer
    first_payload=owner.payload
    second_payload=peer.payload
  else
    first=fixture-shared-ba-peer
    second=fixture-shared-ba-owner
    first_payload=peer.payload
    second_payload=owner.payload
  fi
  runtime_run dnf5 --assumeyes --disablerepo='*' --enablerepo=native-relation-fs install "$first"
  first_fs_history="$(latest_history_id)"
  runtime_run dnf5 --assumeyes --disablerepo='*' --enablerepo=native-relation-fs install "$second"
  second_fs_history="$(latest_history_id)"
  runtime_run rpm -ql "$first" | grep -Fx "$shared_dir"
  runtime_run rpm -ql "$second" | grep -Fx "$shared_dir"
  if [ "$order" = ba ]; then
    test "$(runtime_run cat "$shared_dir/$first_payload")" = 'peer-ba'
    test "$(runtime_run cat "$shared_dir/$second_payload")" = 'owner-ba'
  else
    test "$(runtime_run cat "$shared_dir/$first_payload")" = 'owner-ab'
    test "$(runtime_run cat "$shared_dir/$second_payload")" = 'peer-ab'
  fi
  test "$(runtime_run sha256sum "$sentinel" | awk '{print $1}')" = "$pre_sentinel_sha"
  runtime_run dnf5 --assumeyes --disablerepo='*' --enablerepo=native-relation-fs \
    history undo "$second_fs_history"
  runtime_run rpm -q "$first" >/dev/null
  test "$(runtime_run sha256sum "$sentinel" | awk '{print $1}')" = "$pre_sentinel_sha"
  runtime_run dnf5 --assumeyes --disablerepo='*' --enablerepo=native-relation-fs \
    history undo "$first_fs_history"
  test "$(inventory | sha256sum | awk '{print $1}')" = "$shared_baseline_hash"
  test "$(guest_path_snapshot "$shared_dir")" = "$pre_dir_stat"
  test "$(runtime_run sha256sum "$sentinel" | awk '{print $1}')" = "$pre_sentinel_sha"
  echo "PASS: shared directory ownership order=$order; both history undos restored RPM inventory and preserved sentinel/stat"
done

# An already-owned file collision must fail before changing the owner bytes or
# inventory. This exercises RPM's transaction conflict, not translator policy.
collision_dir=/data/data/com.termux/files/usr/share/dnf5-fs/collision
collision_file="$collision_dir/shared.payload"
runtime_run dnf5 --assumeyes --disablerepo='*' --enablerepo=native-relation-fs install fixture-collision-owner
collision_owner_history="$(latest_history_id)"
collision_before_hash="$(inventory | sha256sum | awk '{print $1}')"
collision_before_file_sha="$(runtime_run sha256sum "$collision_file" | awk '{print $1}')"
if runtime_run dnf5 --assumeyes --disablerepo='*' --enablerepo=native-relation-fs \
  install fixture-collision-takeover > "$work/file-collision.log" 2>&1; then
  echo 'Bionic RPM accepted a second package claiming an existing owned file' >&2
  exit 1
fi
grep -F "$collision_file" "$work/file-collision.log"
test "$(inventory | sha256sum | awk '{print $1}')" = "$collision_before_hash"
test "$(runtime_run sha256sum "$collision_file" | awk '{print $1}')" = "$collision_before_file_sha"
if runtime_run rpm -q fixture-collision-takeover >/dev/null 2>&1; then
  echo 'conflicting package was recorded as installed' >&2
  exit 1
fi
runtime_run dnf5 --assumeyes --disablerepo='*' --enablerepo=native-relation-fs \
  history undo "$collision_owner_history"
test "$(inventory | sha256sum | awk '{print $1}')" = "$baseline_hash"
echo 'expected rejection: second RPM could not replace an already-owned payload; owner bytes and inventory stayed unchanged'

# A package claiming a child of a symlink or regular-file parent should fail
# without following/replacing it. If RPM accepts either case, observe and
# safely undo that transaction in this disposable prefix, then keep the gate
# red so it cannot be mistaken for supported collision behavior.
probe_parent=/data/data/com.termux/files/usr/share/dnf5-fs/parent-probe
probe_target=/data/data/com.termux/files/usr/share/dnf5-fs/symlink-target
symlink_accepted=0
non_directory_accepted=0
runtime_run install -d -m 0755 "$probe_target"
runtime_run sh -c 'printf target-sentinel > "$1"' sh "$probe_target/sentinel"
runtime_run ln -s "$probe_target" "$probe_parent"
link_before="$(runtime_run readlink "$probe_parent")"
link_lstat_before="$(guest_path_snapshot "$probe_parent")"
link_sentinel_sha="$(runtime_run sha256sum "$probe_target/sentinel" | awk '{print $1}')"
link_inventory_hash="$(inventory | sha256sum | awk '{print $1}')"
if runtime_run dnf5 --assumeyes --disablerepo='*' --enablerepo=native-relation-fs \
  install fixture-parent-probe > "$work/symlink-parent-rejection.log" 2>&1; then
  symlink_accepted=1
  cat "$work/symlink-parent-rejection.log"
  runtime_run rpm -q fixture-parent-probe >/dev/null
  if runtime_run test -L "$probe_parent"; then
    test "$(runtime_run readlink "$probe_parent")" = "$link_before"
    if runtime_run test -f "$probe_target/payload"; then
      test "$(runtime_run cat "$probe_target/payload")" = should-not-appear
      echo 'unsafe observation: DNF accepted the package and wrote payload through the symlink parent'
    else
      echo 'unsafe observation: DNF accepted the package while symlink parent remained; payload was not at link target'
    fi
  else
    echo "unsafe observation: DNF accepted the package and changed parent type to $(runtime_run stat -c '%F' "$probe_parent")"
  fi
  symlink_history="$(latest_history_id)"
  runtime_run dnf5 --assumeyes --disablerepo='*' --enablerepo=native-relation-fs \
    history undo "$symlink_history"
  test "$(inventory | sha256sum | awk '{print $1}')" = "$link_inventory_hash"
  test "$(runtime_run sha256sum "$probe_target/sentinel" | awk '{print $1}')" = "$link_sentinel_sha"
  runtime_run test ! -e "$probe_target/payload"
  if runtime_run test -L "$probe_parent"; then
    test "$(runtime_run readlink "$probe_parent")" = "$link_before"
    test "$(guest_path_snapshot "$probe_parent")" = "$link_lstat_before"
    echo 'cleanup observation: history undo preserved the pre-existing symlink and target sentinel'
  elif runtime_run test ! -e "$probe_parent"; then
    echo 'unsafe observation: history undo removed the pre-existing symlink parent'
    # Recreate only this fixture-owned symlink in the disposable guest so the
    # following regular-file-parent case starts from an explicit clean state.
    runtime_run ln -s "$link_before" "$probe_parent"
  else
    echo 'unexpected observation: history undo changed the symlink path to another object type' >&2
    runtime_run stat -c '%F|%a|%u|%g|%i' "$probe_parent" >&2 || true
    exit 1
  fi
else
  cat "$work/symlink-parent-rejection.log"
  grep -F "$probe_parent" "$work/symlink-parent-rejection.log"
  test "$(inventory | sha256sum | awk '{print $1}')" = "$link_inventory_hash"
  runtime_run test ! -e "$probe_target/payload"
  runtime_run test -L "$probe_parent"
  test "$(runtime_run readlink "$probe_parent")" = "$link_before"
  test "$(runtime_run sha256sum "$probe_target/sentinel" | awk '{print $1}')" = "$link_sentinel_sha"
  echo 'expected rejection: symlink parent remained unchanged and target sentinel/payload inventory were unchanged'
fi

runtime_run rm "$probe_parent"
runtime_run sh -c 'printf non-directory-sentinel > "$1"' sh "$probe_parent"
file_before="$(guest_path_snapshot "$probe_parent")"
file_sentinel_sha="$(runtime_run sha256sum "$probe_parent" | awk '{print $1}')"
file_inventory_hash="$(inventory | sha256sum | awk '{print $1}')"
if runtime_run dnf5 --assumeyes --disablerepo='*' --enablerepo=native-relation-fs \
  install fixture-parent-probe > "$work/non-directory-parent-rejection.log" 2>&1; then
  non_directory_accepted=1
  cat "$work/non-directory-parent-rejection.log"
  runtime_run rpm -q fixture-parent-probe >/dev/null
  echo 'unsafe observation: DNF accepted a package with a pre-existing regular-file parent'
  if runtime_run test -d "$probe_parent"; then
    if runtime_run test -f "$probe_parent/payload"; then
      echo "unsafe observation: regular-file parent was replaced by a directory and payload was installed"
      runtime_run sha256sum "$probe_parent/payload"
    else
      echo 'unsafe observation: regular-file parent changed to a directory without the package payload'
    fi
  elif runtime_run test -f "$probe_parent"; then
    test "$(runtime_run sha256sum "$probe_parent" | awk '{print $1}')" = "$file_sentinel_sha"
    echo 'observation: RPM recorded the package but regular-file parent was still present before undo'
  else
    echo 'unsafe observation: regular-file parent disappeared during installation'
  fi
  non_directory_history="$(latest_history_id)"
  runtime_run dnf5 --assumeyes --disablerepo='*' --enablerepo=native-relation-fs \
    history undo "$non_directory_history"
  test "$(inventory | sha256sum | awk '{print $1}')" = "$file_inventory_hash"
  if runtime_run test -f "$probe_parent"; then
    if [ "$(guest_path_snapshot "$probe_parent")" = "$file_before" ] &&
       [ "$(runtime_run sha256sum "$probe_parent" | awk '{print $1}')" = "$file_sentinel_sha" ]; then
      echo 'cleanup observation: history undo preserved the regular-file parent sentinel exactly'
    else
      echo 'unsafe observation: history undo left a modified regular-file parent'
      runtime_run stat -c '%F|%a|%u|%g|%i' "$probe_parent"
      runtime_run sha256sum "$probe_parent"
    fi
  elif runtime_run test ! -e "$probe_parent"; then
    echo 'unsafe observation: history undo removed the pre-existing regular-file parent'
  else
    echo 'unexpected observation: history undo left a non-regular object at the parent path' >&2
    runtime_run stat -c '%F|%a|%u|%g|%i' "$probe_parent" >&2 || true
    exit 1
  fi
else
  cat "$work/non-directory-parent-rejection.log"
  grep -F "$probe_parent" "$work/non-directory-parent-rejection.log"
  test "$(guest_path_snapshot "$probe_parent")" = "$file_before"
  test "$(runtime_run sha256sum "$probe_parent" | awk '{print $1}')" = "$file_sentinel_sha"
  runtime_run test ! -e "$probe_parent/payload"
  test "$(inventory | sha256sum | awk '{print $1}')" = "$file_inventory_hash"
  echo 'expected rejection: non-directory parent remained byte/type/mode stable and RPM inventory was unchanged'
fi

empty_dir=/data/data/com.termux/files/usr/share/dnf5-fs/initially-absent
runtime_run test ! -e "$empty_dir"
runtime_run dnf5 --assumeyes --disablerepo='*' --enablerepo=native-relation-fs install fixture-shared-empty-owner
empty_owner_history="$(latest_history_id)"
runtime_run dnf5 --assumeyes --disablerepo='*' --enablerepo=native-relation-fs install fixture-shared-empty-peer
empty_peer_history="$(latest_history_id)"
runtime_run dnf5 --assumeyes --disablerepo='*' --enablerepo=native-relation-fs history undo "$empty_peer_history"
runtime_run dnf5 --assumeyes --disablerepo='*' --enablerepo=native-relation-fs history undo "$empty_owner_history"
test "$(inventory | sha256sum | awk '{print $1}')" = "$baseline_hash"
if runtime_run test -d "$empty_dir"; then
  test -z "$(runtime_run find "$empty_dir" -mindepth 1 -maxdepth 1 -print -quit)"
  echo 'observed filesystem residue: initially absent shared directory remains empty after RPM history undo'
else
  echo 'observed filesystem result: initially absent shared directory was removed by RPM history undo'
fi
set +x

python3 - "$PWD/scripts/termux-apt-to-rpm.py" <<'PY'
import importlib.util
import sys
spec = importlib.util.spec_from_file_location('apt_rpm', sys.argv[1])
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
try:
    module.rpm_control_relations({'Replaces': 'fixture-legacy-owner'}, 'aarch64')
except module.ConversionError as error:
    assert 'Replaces cannot be represented safely' in str(error)
    print('translator rejection: applicable Debian Replaces is not converted to RPM Obsoletes')
else:
    raise SystemExit('translator accepted applicable Debian Replaces')
try:
    module.rpm_control_relations({'Replaces': 'fixture-legacy-owner [arm64]'}, 'aarch64')
except module.ConversionError as error:
    assert 'Replaces cannot be represented safely' in str(error)
    print('translator rejection: applicable architecture-conditional Debian Replaces is not converted to RPM Obsoletes')
else:
    raise SystemExit('translator accepted applicable conditional Debian Replaces')
assert module.rpm_control_relations({'Replaces': 'fixture-legacy-owner [amd64]'}, 'aarch64') == []
print('translator result: non-applicable amd64 Replaces is omitted for aarch64')
PY

if [ "$symlink_accepted" -ne 0 ] || [ "$non_directory_accepted" -ne 0 ]; then
  echo "FAIL: RPM accepted invalid parent path type (symlink=$symlink_accepted non-directory=$non_directory_accepted)" >&2
  exit 1
fi

echo "native ARM64 Bionic DNF5 relation fixture passed (test key fingerprint $key_fpr)"

