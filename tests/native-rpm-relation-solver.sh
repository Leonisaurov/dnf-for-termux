#!/usr/bin/env bash
set -euo pipefail

for tool in dnf5 rpm rpmbuild rpmsign createrepo_c gpg python3; do
  command -v "$tool" >/dev/null || { echo "missing native solver tool: $tool" >&2; exit 2; }
done

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
top="$work/rpmbuild"
mkdir -p "$top"/{BUILD,BUILDROOT,RPMS,SOURCES,SPECS,SRPMS} "$work/repos" "$work/keys"
export GNUPGHOME="$work/gnupg"
install -d -m 0700 "$GNUPGHOME"
gpg --batch --pinentry-mode loopback --passphrase '' \
  --quick-generate-key 'DNF native relation fixture <fixture@invalid>' rsa2048 sign 1d
key_fpr="$(gpg --batch --with-colons --list-secret-keys | awk -F: '$1=="fpr" {print $10; exit}')"
test -n "$key_fpr"
public_key="$work/public.asc"
gpg --batch --armor --export "$key_fpr" > "$public_key"
printf '%%_openpgp_sign_id %s\n%%_openpgp_sign gpg\n' "$key_fpr" > "$HOME/.rpmmacros"
hostdb="$work/host-rpmdb"
mkdir -p "$hostdb"
rpm --dbpath "$hostdb" --initdb
rpm --dbpath "$hostdb" --import "$public_key"

make_rpm() {
  local name="$1" version="$2" release="$3" requires="$4" provides="$5"
  local obsoletes="$6" spec="$top/SPECS/$name-$version.spec"
  cat > "$spec" <<EOF
Name: $name
Version: $version
Release: $release
Summary: Disposable native relation solver fixture
License: MIT
BuildArch: noarch
${requires:+Requires: $requires}
${provides:+Provides: $provides}
${obsoletes:+Obsoletes: $obsoletes}
%description
Synthetic package for isolated DNF5 relation qualification.
%install
install -D -m 0644 /dev/null %{buildroot}%{_datadir}/doc/$name/payload
%files
%{_datadir}/doc/$name/payload
EOF
  rpmbuild --define "_topdir $top" --define '_buildhost native-qualification' -bb "$spec" >/dev/null
  local rpm_file
  rpm_file="$(find "$top/RPMS" -type f -name "$name-$version-$release.noarch.rpm" -print -quit)"
  test -n "$rpm_file"
  cp "$rpm_file" "$work/"
  rpmsign --addsign --key-id "$key_fpr" "$work/$(basename "$rpm_file")"
  rpm --dbpath "$hostdb" -K "$work/$(basename "$rpm_file")" \
    | tee -a "$work/signature-checks.log" | grep -Eq 'digests signatures OK'
}

make_repo() {
  local repo="$1"; shift
  rm -rf "$repo"
  mkdir -p "$repo"
  cp "$@" "$repo/"
  createrepo_c "$repo" >/dev/null
  gpg --batch --yes --armor --detach-sign --output "$repo/repodata/repomd.xml.asc" \
    "$repo/repodata/repomd.xml"
}

new_root() {
  local root="$1"
  mkdir -p "$root"
  rpm --root "$root" --initdb
  rpm --root "$root" --import "$public_key"
  mkdir -p "$root/etc/dnf" "$root/etc/yum.repos.d"
  cat > "$root/etc/dnf/dnf.conf" <<EOF
[main]
gpgcheck=1
install_weak_deps=False
reposdir=/etc/yum.repos.d
cachedir=/var/cache/dnf
logdir=/var/log/dnf5
EOF
}

run_install() {
  local root="$1" repo="$2" package="$3"
  rm -rf "$root/var/cache/dnf" "$root/var/log/dnf5"
  mkdir -p "$root/etc/yum.repos.d"
  cat > "$root/etc/yum.repos.d/fixture.repo" <<EOF
[fixture]
name=Disposable signed relation fixture
baseurl=file://$repo
enabled=1
gpgcheck=1
repo_gpgcheck=1
gpgkey=file://$public_key
metadata_expire=never
EOF
  dnf5 --installroot "$root" --releasever=1 --assumeyes install "$package"
}

make_rpm fixture-exact-api 2.0 1 '' '' ''
make_rpm fixture-exact-api 1.0 1 '' '' ''
make_rpm fixture-virtual-high 1 1 '' 'virtual-api = 2:1.0-1' ''
make_rpm fixture-virtual-low 1 1 '' 'virtual-api = 2:1.0~rc1-1' ''
make_rpm fixture-consumer-exact 1 1 'fixture-exact-api >= 2.0-1' '' ''
make_rpm fixture-consumer-alt 1 1 '(fixture-exact-api >= 2.0-1 or virtual-api >= 2:1.0~rc1-1)' '' ''
make_rpm fixture-consumer-wrong-version 1 1 'virtual-api >= 2:1.0-1' '' ''
make_rpm fixture-legacy-owner 1 1 '' '' ''
make_rpm fixture-safe-consumer 1 1 '' '' ''

repo_exact="$work/repo-exact"
make_repo "$repo_exact" "$work/fixture-exact-api-2.0-1.noarch.rpm" \
  "$work/fixture-consumer-exact-1-1.noarch.rpm"
root_exact="$work/root-exact"
new_root "$root_exact"
run_install "$root_exact" "$repo_exact" fixture-consumer-exact
rpm --root "$root_exact" -q --qf '%{NAME}\n' fixture-exact-api | grep -Fx fixture-exact-api

repo_tampered="$work/repo-tampered"
cp -a "$repo_exact" "$repo_tampered"
printf ' ' >> "$repo_tampered/repodata/repomd.xml"
root_tampered="$work/root-tampered"
new_root "$root_tampered"
if run_install "$root_tampered" "$repo_tampered" fixture-consumer-exact >"$work/tampered-metadata.log" 2>&1; then
  echo 'DNF5 accepted tampered repomd.xml with repo_gpgcheck enabled' >&2
  exit 1
fi
grep -Eqi 'signature|gpg|repomd|metadata' "$work/tampered-metadata.log"
echo 'expected rejection: tampered repomd.xml failed repo_gpgcheck'

repo_alt="$work/repo-alt"
make_repo "$repo_alt" "$work/fixture-exact-api-1.0-1.noarch.rpm" \
  "$work/fixture-virtual-high-1-1.noarch.rpm" "$work/fixture-consumer-alt-1-1.noarch.rpm"
root_alt="$work/root-alt"
new_root "$root_alt"
run_install "$root_alt" "$repo_alt" fixture-consumer-alt
rpm --root "$root_alt" -q --qf '%{NAME}\n' fixture-virtual-high | grep -Fx fixture-virtual-high
if rpm --root "$root_alt" -q fixture-exact-api >/dev/null 2>&1; then
  echo 'solver selected an unsatisfying exact-name package' >&2
  exit 1
fi

repo_wrong="$work/repo-wrong"
make_repo "$repo_wrong" "$work/fixture-virtual-low-1-1.noarch.rpm" \
  "$work/fixture-consumer-wrong-version-1-1.noarch.rpm"
root_wrong="$work/root-wrong"
new_root "$root_wrong"
if run_install "$root_wrong" "$repo_wrong" fixture-consumer-wrong-version >"$work/wrong-version.log" 2>&1; then
  echo 'solver accepted a provider below the required tilde/epoch EVR' >&2
  exit 1
fi
grep -Eqi 'nothing provides|cannot install|no provider|requires.*virtual-api' "$work/wrong-version.log"
echo 'expected rejection: virtual-api 2:1.0~rc1-1 does not satisfy >= 2:1.0-1'

repo_keep="$work/repo-keep"
make_repo "$repo_keep" "$work/fixture-legacy-owner-1-1.noarch.rpm" \
  "$work/fixture-safe-consumer-1-1.noarch.rpm"
root_keep="$work/root-keep"
new_root "$root_keep"
run_install "$root_keep" "$repo_keep" fixture-legacy-owner
run_install "$root_keep" "$repo_keep" fixture-safe-consumer
rpm --root "$root_keep" -q --qf '%{NAME}\n' fixture-legacy-owner | grep -Fx fixture-legacy-owner
test -z "$(rpm --dbpath "$hostdb" -qp --obsoletes "$work/fixture-safe-consumer-1-1.noarch.rpm")"

python3 - "$PWD/scripts/termux-apt-to-rpm.py" <<'PY'
import importlib.util
import sys
spec = importlib.util.spec_from_file_location('apt_rpm', sys.argv[1])
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
try:
    module.rpm_control_relations({'Replaces': 'fixture-legacy-owner'}, 'x86_64')
except module.ConversionError as error:
    assert 'Replaces cannot be represented safely' in str(error)
    print('translator rejection: applicable Debian Replaces is not converted to RPM Obsoletes')
else:
    raise SystemExit('translator accepted applicable Debian Replaces')
PY

echo "native RPM/DNF5 synthetic relation solver passed (key fingerprint $key_fpr)"

