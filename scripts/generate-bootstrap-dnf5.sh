#!/usr/bin/env bash
# ============================================================================
# generate-bootstrap-dnf5.sh — genera un bootstrap de Termux con dnf5 como
# gestor de paquetes nativo: un zip que la app Termux acepta como sistema base
# ($PREFIX = /data/data/com.termux/files/usr), con la rpmdb pre-poblada y todo
# el contenido instalado como RPMs.
#
# Flujo (14 pasos):
#   1.  Preparar dirs bajo $WORK y limpiar restos.
#   2.  Verificar el índice APT oficial de Termux y resolver el cierre
#       transitivo de los paquetes base y las dependencias de DNF5.
#   3.  Descargar los .deb oficiales, validar SHA256 y convertirlos a RPM,
#       conservando dependencias, conflictos, provides y conffiles.
#   4.  Firmar los RPM con la clave del repositorio.
#   5.  Verificar metadata/catalog firmado y descargar los 8 RPMs por SHA256.
#   6.  Poblar la rpmdb sqlite con rpm --root (cada comando con $SUDO).
#   7.  Verificar conffiles de dnf5 (termux.repo → gh-pages; dnf.conf) y
#       sobrescribir bin/pkg con el wrapper dnf5 (config/pkg.dnf5).
#   8.  Limpieza de la rpmdb (wal/shm) + PRAGMA integrity_check (M2).
#   9.  Auditoría estática DT_NEEDED con readelf (C6; no se ejecutan los ELF).
#   10. SYMLINKS.txt (formato target←path) y borrado de symlinks.
#   11. Auditoría no apt/pacman/dpkg/makepkg en bin/ (m1).
#   12. Empaquetado zip (entries relativos a $PREFIX; excluye el contenido de
#       var/cache y tmp, pero tmp/ y var/tmp/ quedan como dirs vacíos).
#   13. Verificaciones: unzip -l; rpm -qa en [90,200] + gpg-pubkey>=1;
#       coherencia rpmdb (instalados = manifest + stack + gpg-pubkey);
#       tamaño < 300MB; sha256.
#   14. Resumen final.
#
# Modo REPO (--mode repo): ejecuta solo los pasos 1-4 (preparar dirs, resolver
#   el cierre desde APT, descargar .deb, convertir+firmar) y sale ANTES
#   del paso 5. No toca rpmdb, ni conffiles, ni DT_NEEDED, ni SYMLINKS.txt, ni
#   zip, ni el paso 13. Copia los .rpm firmados + manifest.txt + pkg-table.txt
#   a OUT_DIR (para que el workflow repo-full.yml los consuma). Con
#   --no-project no descarga el stack de gh-pages (el workflow lo añade aparte).
#
# Uso:
#   scripts/generate-bootstrap-dnf5.sh [opciones]
#
# Opciones:
#   --mode MODE    bootstrap (default) | repo (ver arriba)
#   --no-project   en modo repo, NO descargar el stack de gh-pages (lo aporta
#                  el workflow repo-full.yml desde artifacts o gh-pages)
#   --arch ARCH     arquitectura del target (aarch64|x86_64; default: aarch64)
#   --out DIR       dir de salida: zip (bootstrap, default: bootstrap-out/) o
#                   .rpm+manifest+pkg-table (repo)
#   --work DIR      dir de trabajo (default: ${TMPDIR:-$HOME/tmp}/bootstrap-work)
#   --sign-key PATH ruta a la clave pública termux-rpm.gpg para importar en la
#                   rpmdb local ($HOME/rpmdb) y poder verificar rpm -K. Si se
#                   omite, se espera que la clave YA esté importada en $HOME/rpmdb.
#   --help          muestra esta ayuda
#
# Entorno (env):
#   SUDO            "" por defecto; en CI pasar "sudo" (passwordless en runners)
#   APT_BASE_URL    repositorio oficial APT main de Termux
#   PROJECT_RPM_URL repo RPM del proyecto (default https://leonisaurov.github.io/dnf-for-termux/rpm/)
#   TMPDIR          dir temporal (nunca /tmp en Termux; fallback en runners)
#
# Dependencias (runner Ubuntu 24.04 — rpm 4.18.2, esquema sqlite compatible con
# el rpm del dispositivo 4.18.1-4; M6):
#   python3 python3-rpm dpkg dpkg-deb curl zip unzip rpm rpmbuild sudo sqlite3
#   binutils(readelf) gpg file sha256sum gzip
#
# Estilo: $TMPDIR nunca /tmp en Termux; mensajes en español; set -euo pipefail.
# ============================================================================
set -euo pipefail

# --- config -----------------------------------------------------------------
ARCH="aarch64"
OUT_DIR="bootstrap-out"
WORK=""
SIGN_KEY=""
PROJECT_RPM_OVERRIDE=""
PROJECT_RPM_OVERRIDE_KEY=""
PROJECT_RPM_OVERRIDE_SHA256=""
APT_SEEDS_OVERRIDE=""
PROJECT_STACK_DIR=""
PROJECT_STACK_KEY=""
PROJECT_STACK_KEY_FINGERPRINT=""
# Modo de ejecución: bootstrap (flujo completo de 14 pasos) | repo (pasos 1-4
# + salida temprana con .rpm firmados + manifest + pkg-table para repo-full.yml).
MODE="bootstrap"
# En modo repo, saltar download_project_rpms (el stack lo añade el workflow).
NO_PROJECT=""

APT_BASE_URL="${APT_BASE_URL:-https://packages-cf.termux.dev/apt/termux-main}"
export APT_BASE_URL
PROJECT_RPM_URL="${PROJECT_RPM_URL:-https://leonisaurov.github.io/dnf-for-termux/rpm/}"
SUDO="${SUDO:-}"

# Clave pública del repo dnf-for-termux (fingerprint fijo, m5).
GPG_KEY_FINGERPRINT="E4AC7735BD60196E19123DB6247EEE5F6AA25EC9"
# Optional signing identity override for isolated qualification runs. The
# repository metadata trust key above remains pinned and is never overridden.
RPM_SIGNING_FINGERPRINT="${RPM_SIGNING_FINGERPRINT:-$GPG_KEY_FINGERPRINT}"

# Wrapper pkg → dnf5 (config/pkg.dnf5): termux-tools instala $PREFIX/bin/pkg que
# despacha a pacman (inexistente en el bootstrap) vía termux-setup-package-manager
# (valida solo apt|pacman). Se sobrescribe en el PASO 7. Ruta RELATIVA al
# checkout del repo; se resuelve contra $SCRIPT_DIR en main() (runner = checkout).
PKG_WRAPPER_SRC="config/pkg.dnf5"

# Las semillas y sus dependencias se resuelven desde el índice APT oficial
# firmado y los .deb se verifican con los hashes de ese índice.
APT_SEEDS=""
APT_CONVERTER=""

# Stack del proyecto (8): viene como .rpm YA firmados de gh-pages; es el stack
# compilado por el proyecto y no forma parte del cierre APT. dnf-hello se EXCLUYE.
PROJECT_STACK=(dnf5 rpm libpopt libsolv librepo libcomps zchunk createrepo-c)

# Librerías del sistema Android (bionic) + linkers que residen en el dispositivo y
# NO en $PREFIX/lib: un DT_NEEDED contra ellas es correcto (C6), no un MISS.
BIONIC_LIBS=(libc.so libdl.so libm.so liblog.so libandroid.so libjnigraphics.so linker64 ld-android.so)

# Ruta ABSOLUTA de la rpmdb DENTRO del rootfs: rpm >= 4.18 rechaza --dbpath
# relativo ("arguments to --dbpath must begin with '/'") y une el absoluto a
# --root, con lo que en disco queda $ROOTFS/data/data/... (idéntico al layout
# anterior relativo). El dispositivo la verá en $PREFIX/var/lib/rpm.
DBREL="/data/data/com.termux/files/usr/var/lib/rpm"

# --- helpers ----------------------------------------------------------------
log()  { printf '== %s\n' "$*" >&2; }
warn() { printf '!! AVISO: %s\n' "$*" >&2; }
die()  { printf 'error: %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<'EOF'
Uso: generate-bootstrap-dnf5.sh [opciones]

Genera un bootstrap de Termux con dnf5 como gestor nativo (zip + rpmdb pre-poblada).

Opciones:
  --mode MODE     bootstrap (default) | repo
                  repo: pasos 1-4 (resolver cierre, descargar, convertir+firmar)
                  y salida temprana con .rpm + manifest.txt + pkg-table.txt en
                  --out (sin rpmdb/zip; lo usa el workflow repo-full.yml)
  --no-project    en modo repo, NO descargar el stack de gh-pages (lo aporta
                  el workflow repo-full.yml aparte)
  --arch ARCH     arquitectura del target (aarch64|x86_64; default: aarch64)
  --out DIR       dir de salida: zip del bootstrap (default: bootstrap-out/) o
                  .rpm + manifest.txt + pkg-table.txt (modo repo)
  --work DIR      dir de trabajo (default: ${TMPDIR:-$HOME/tmp}/bootstrap-work)
  --apt-seeds FILE lista de semillas APT alternativa para cierres por arquitectura
  --project-stack-dir DIR stack RPM x86_64 staged (requiere key y fingerprint)
  --project-stack-key PATH clave pública del stack staged (solo x86_64)
  --project-stack-key-fingerprint FPR fingerprint fijado de esa clave
  --project-rpm-override RPM --project-rpm-override-key KEY
                  --project-rpm-override-sha256 SHA256
                  sustitución aarch64 para cualificación bootstrap; RPM, key y hash
                  se verifican, y el resolver firmado valida los demás paquetes
  --sign-key PATH ruta a la clave pública termux-rpm.gpg (importa en $HOME/rpmdb);
                  si se omite, se espera que ya esté importada en $HOME/rpmdb
  --help          muestra esta ayuda

Entorno:
  SUDO            en CI usar "sudo"; local sin root, vacío
  APT_BASE_URL    repositorio oficial Termux main (default packages-cf.termux.dev)
  PROJECT_RPM_URL repo RPM del proyecto (default .../dnf-for-termux/rpm/)

Ejemplos:
  # CI (runner con sudo; clave importada vía el secret RPM_SIGNING_KEY)
  SUDO=sudo ./scripts/generate-bootstrap-dnf5.sh --out bootstrap-out/
  # Modo repo para repo-full.yml (stack aparte, sin descargar gh-pages)
  ./scripts/generate-bootstrap-dnf5.sh --mode repo --no-project --out repo-out/
  # Local (Termux) con la clave pública exportada del repo
  ./scripts/generate-bootstrap-dnf5.sh --sign-key ~/termux-rpm.gpg
EOF
}

# require <cmd> [cmd...]: falla si falta alguna herramienta.
require() {
  local c
  for c in "$@"; do
    command -v "$c" >/dev/null 2>&1 \
      || die "falta la herramienta '$c'. Instálala antes de generar el bootstrap."
  done
}

# parse_args: flags y validación.
parse_args() {
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --arch)        ARCH="${2:?--arch necesita un valor}"; shift 2 ;;
      --out)         OUT_DIR="${2:?--out necesita un valor}"; shift 2 ;;
      --work)        WORK="${2:?--work necesita un valor}"; shift 2 ;;
      --sign-key)    SIGN_KEY="${2:?--sign-key necesita un valor}"; shift 2 ;;
      --project-rpm-override) PROJECT_RPM_OVERRIDE="${2:?--project-rpm-override necesita un valor}"; shift 2 ;;
      --project-rpm-override-key) PROJECT_RPM_OVERRIDE_KEY="${2:?--project-rpm-override-key necesita un valor}"; shift 2 ;;
      --project-rpm-override-sha256) PROJECT_RPM_OVERRIDE_SHA256="${2:?--project-rpm-override-sha256 necesita un valor}"; shift 2 ;;
      --apt-seeds) APT_SEEDS_OVERRIDE="${2:?--apt-seeds necesita un valor}"; shift 2 ;;
      --project-stack-dir) PROJECT_STACK_DIR="${2:?--project-stack-dir necesita un valor}"; shift 2 ;;
      --project-stack-key) PROJECT_STACK_KEY="${2:?--project-stack-key necesita un valor}"; shift 2 ;;
      --project-stack-key-fingerprint) PROJECT_STACK_KEY_FINGERPRINT="${2:?--project-stack-key-fingerprint necesita un valor}"; shift 2 ;;
      --mode)        MODE="${2:?--mode necesita un valor}"; shift 2 ;;
      --no-project)  NO_PROJECT=1; shift ;;
      --help | -h)   usage; exit 0 ;;
      *) die "opción desconocida: $1 (usa --help)" ;;
    esac
  done
  [ "$MODE" = bootstrap ] || [ "$MODE" = repo ] \
    || die "modo inválido: '$MODE' (usa --mode bootstrap|repo)"
  [ "$ARCH" = "aarch64" ] || [ "$ARCH" = "x86_64" ] \
    || die "solo se soporta --arch aarch64|x86_64 (se pidió '$ARCH')"
  if [ "$ARCH" = "x86_64" ]; then
    [ -n "$PROJECT_STACK_DIR" ] && [ -n "$PROJECT_STACK_KEY" ] \
      && [ -n "$PROJECT_STACK_KEY_FINGERPRINT" ] \
      || die "x86_64 requires an explicitly staged project RPM stack, public key, and fingerprint"
    [ "$MODE" = bootstrap ] || die "the staged x86_64 project stack is bootstrap-mode only"
  elif [ -n "$PROJECT_STACK_DIR" ] || [ -n "$PROJECT_STACK_KEY" ] || [ -n "$PROJECT_STACK_KEY_FINGERPRINT" ]; then
    die "the staged project stack input is reserved for x86_64 qualification"
  fi
  if [ -n "$APT_SEEDS_OVERRIDE" ]; then
    [ -f "$APT_SEEDS_OVERRIDE" ] || die "APT seed file not found: $APT_SEEDS_OVERRIDE"
  fi
  if [ -n "$PROJECT_RPM_OVERRIDE" ] || [ -n "$PROJECT_RPM_OVERRIDE_KEY" ] || [ -n "$PROJECT_RPM_OVERRIDE_SHA256" ]; then
    [ "$MODE" = bootstrap ] || die "project RPM overrides are only allowed in bootstrap mode"
    [ "$ARCH" = aarch64 ] || die "the staged single-RPM override is reserved for aarch64 qualification"
    [ -n "$PROJECT_RPM_OVERRIDE" ] && [ -n "$PROJECT_RPM_OVERRIDE_KEY" ] \
      && [ -n "$PROJECT_RPM_OVERRIDE_SHA256" ] \
      || die "project RPM override requires RPM path, public key, and expected SHA256"
    [ -f "$PROJECT_RPM_OVERRIDE" ] || die "project RPM override not found: $PROJECT_RPM_OVERRIDE"
    [ -f "$PROJECT_RPM_OVERRIDE_KEY" ] || die "project RPM override key not found: $PROJECT_RPM_OVERRIDE_KEY"
    [[ "$PROJECT_RPM_OVERRIDE_SHA256" =~ ^[0-9a-f]{64}$ ]] \
      || die "project RPM override SHA256 must be 64 lowercase hex characters"
  fi
  [ -n "$WORK" ] || WORK="${TMPDIR:-$HOME/tmp}/bootstrap-work"
  mkdir -p "$OUT_DIR"
  # Absolutizar tras mkdir (C6): con --out relativo, zipfile="$OUT_DIR/bootstrap-..."
  # se escribía DENTRO de $USR y unzip/stat fallaban después.
  OUT_DIR="$(cd "$OUT_DIR" && pwd)"
}

# in_bionic_libs <lib>: 0 si la librería es del sistema Android (bionic) y vive
# en el dispositivo, no en $PREFIX/lib (C6; DT_NEEDED contra ella es correcto).
in_bionic_libs() {
  local l
  for l in "${BIONIC_LIBS[@]}"; do
    [ "$l" = "$1" ] && return 0
  done
  return 1
}

# in_clang_runtime <lib>: 0 si la lib es un runtime de clang sanitizer
# (libclang_rt.*). NO viene en paquetes Termux: solo la referencian los binarios
# de prueba -fsanitize de termux-core/termux-exec (libexec/installed-tests), que
# nunca se ejecutan en el bootstrap. DT_NEEDED contra ella es aceptable (C6).
# Patrón en vez de lista exacta: cubre variantes de arch y sanitizer
# (asan/hwasan/ubsan/tsan, aarch64/android).
in_clang_runtime() {
  [[ "$1" == libclang_rt.* ]]
}

# --- PASO 1: preparar dirs ---------------------------------------------------
prepare_dirs() {
  log "PASO 1/14 — preparando directorios bajo $WORK"
  rm -rf "$WORK"
  mkdir -p \
    "$WORK"/debs "$WORK"/convert \
    "$WORK"/rpms "$WORK"/rpms-project \
    "$WORK"/rootfs/data/data/com.termux/files/usr \
    "$OUT_DIR"
  ROOTFS="$WORK/rootfs"
  USR="$ROOTFS/data/data/com.termux/files/usr"
  # dirs vacíos que dnf5 espera (la app ignora usr/tmp y usr/etc/termux/*.env*);
  # tmp/ y var/tmp/ deben quedar como entries de directorio en el bootstrap: la
  # app Termux y los scripts usan $PREFIX/tmp (validación de la app + $TMPDIR),
  # y var/tmp/ se añade por coherencia.
  mkdir -p "$USR"/var/lib/dnf "$USR"/var/cache/dnf "$USR"/var/lib/rpm \
           "$USR"/etc/dnf/vars "$USR"/tmp "$USR"/var/tmp
  log "  ROOTFS=$ROOTFS"
  log "  USR=$USR"
}

# --- PASO 2: set de paquetes + cierre APT transitivo -------------------------
resolve_package_set() {
  log "PASO 2/14 — verificando APT Release e índice, y resolviendo dependencias"
  python3 "$APT_CONVERTER" resolve \
    --arch "$ARCH" --seeds "$APT_SEEDS" \
    --keyring "$SCRIPT_DIR/config/termux-autobuilds.gpg" --work "$WORK" \
    || die "falló la verificación o resolución del índice APT oficial"
  log "  set oficial APT main: $(wc -l < "$WORK/manifest.txt") paquetes"
}

# --- PASO 3: descarga de .deb -------------------------------------------------
download_pkgs() {
  log "PASO 3/14 — descargando .deb y verificando sus SHA256"
  python3 "$APT_CONVERTER" download \
    --arch "$ARCH" --seeds "$APT_SEEDS" \
    --keyring "$SCRIPT_DIR/config/termux-autobuilds.gpg" --work "$WORK" \
    || die "falló la descarga o verificación de los .deb oficiales"
}

# --- firma (paso 4, C4/M9) ---------------------------------------------------
sign_rpms() {
  log "  firmando RPMs convertidos (siempre; no existe --no-sign — M9)"
  # 1. clave privada en ~/.gnupg con identidad fija, o la identidad efímera
  # explícita del workflow de qualification. La confianza del repo sigue fijada.
  if ! gpg --batch --list-secret-keys --with-colons "$RPM_SIGNING_FINGERPRINT" >/dev/null 2>&1; then
    die "falta la clave privada '$RPM_SIGNING_FINGERPRINT' en ~/.gnupg (impórtala: gpg --batch --import <clave.asc>)"
  fi
  # 2. macros de firma (patrón probado de deploy.yml, C4): %__gpg_sign_cmd en
  #    ~/.rpmmacros (escape %% en el printf para expansión DIFERIDA), gpg con
  #    ruta ABSOLUTA resuelta en runtime (rpm --addsign NO hereda el PATH del
  #    shell).
  local gpg_bin
  gpg_bin="$(command -v gpg)"
  printf '%%_gpg_name %s\n%%__gpg_sign_cmd %s --batch --no-tty --no-verbose --no-armor --output %%{__signature_filename} --detach-sign --local-user %%{_gpg_name} %%{__plaintext_filename}\n' "$RPM_SIGNING_FINGERPRINT" "$gpg_bin" > "$HOME/.rpmmacros"
  # 3. clave pública en la rpmdb LOCAL ($HOME/rpmdb) ANTES de rpm -K (C4):
  #    rpm -K valida contra su propio keyring, no contra ~/.gnupg.
  #    --sign-key acepta un .gpg (se importa) o el propio $HOME/rpmdb (en CI la
  #    clave ya se importó antes con: gpg --export | rpm --import).
  if [ -n "$SIGN_KEY" ]; then
    if [ -f "$SIGN_KEY" ]; then
      mkdir -p "$HOME/rpmdb"
      rpm --define "_dbpath $HOME/rpmdb" --import "$SIGN_KEY"
      log "  clave pública importada en $HOME/rpmdb desde $SIGN_KEY"
    elif [ -d "$SIGN_KEY" ]; then
      log "  clave pública ya presente en la rpmdb $SIGN_KEY"
    else
      die "--sign-key: no existe $SIGN_KEY"
    fi
  elif [ ! -d "$HOME/rpmdb" ]; then
    die "no hay clave pública en $HOME/rpmdb y no se pasó --sign-key (pasa --sign-key <termux-rpm.gpg>)"
  fi
  # 4. firmar todos los convertidos
  rpm --addsign "$WORK/rpms/"*.rpm
  # 5. verificar con rpm -K (usa la rpmdb local)
  local total ok
  total="$(ls "$WORK/rpms/"*.rpm | wc -l)"
  ok="$(rpm -K --define "_dbpath $HOME/rpmdb" "$WORK/rpms/"*.rpm | grep -c 'signatures OK' || true)"
  [ "$ok" -eq "$total" ] || die "solo $ok/$total RPMs convertidos con 'signatures OK'"
  log "  OK: $ok/$total RPMs convertidos firmados y verificados"
}

# --- PASO 4: conversión .deb → .rpm + firma ----------------------------------
convert_pkgs() {
  log "PASO 4/14 — convirtiendo los .deb oficiales a .rpm"
  python3 "$APT_CONVERTER" convert --arch "$ARCH" --work "$WORK" --out "$WORK/rpms" \
    || die "falló la conversión de los .deb oficiales a RPM"
  log "  conversión completa: $(find "$WORK/rpms" -maxdepth 1 -name '*.rpm' | wc -l) RPM"
  sign_rpms
}

# --- PASO 5: RPMs staged for x86_64 qualification -----------------------------
stage_qualified_project_stack() {
  local rpm_dir="$PROJECT_STACK_DIR/rpm" manifest="$PROJECT_STACK_DIR/rpm-sha256.txt"
  local verify_home="$WORK/staged-stack-gnupg" expected actual file digest recorded basename identity arch name
  [ -d "$rpm_dir" ] || die "staged x86_64 RPM directory missing: $rpm_dir"
  [ -s "$manifest" ] || die "staged x86_64 per-RPM SHA256 manifest missing: $manifest"
  [ -s "$PROJECT_STACK_KEY" ] || die "staged x86_64 public verification key missing"
  mkdir -m 700 "$verify_home"
  gpg --homedir "$verify_home" --batch --import "$PROJECT_STACK_KEY" \
    || die "could not import staged x86_64 public key"
  actual="$(gpg --homedir "$verify_home" --batch --with-colons --fingerprint \
    | awk -F: '$1 == "fpr" {print $10}')"
  [ "$actual" = "$PROJECT_STACK_KEY_FINGERPRINT" ] \
    || die "staged x86_64 key fingerprint mismatch: $actual"
  mapfile -t files < <(find "$rpm_dir" -maxdepth 1 -type f -name '*.x86_64.rpm' -printf '%f\n' | sort)
  [ "${#files[@]}" -eq 8 ] || die "expected exactly 8 staged x86_64 project RPMs, found ${#files[@]}"
  expected="$(awk 'NF == 2 {n=$2; sub(/^.*\//, "", n); print $1, n}' "$manifest" | sort)"
  [ "$(printf '%s\n' "$expected" | wc -l)" -eq 8 ] || die "staged x86_64 manifest must contain exactly 8 RPM hashes"
  actual="$(for file in "${files[@]}"; do sha256sum "$rpm_dir/$file"; done | awk '{print $1, $2}' | awk '{n=$2; sub(/^.*\//, "", n); print $1, n}' | sort)"
  [ "$actual" = "$expected" ] || die "staged x86_64 RPM files do not match their exact SHA256 manifest"
  rpm --define "_dbpath $HOME/rpmdb" --import "$PROJECT_STACK_KEY" \
    || die "could not import staged x86_64 verification key into RPM keyring"
  local names="$(for file in "${files[@]}"; do
    identity="$(rpm -qp --qf '%{NAME} %{ARCH}' "$rpm_dir/$file")"
    read -r name arch <<< "$identity"
    [ "$arch" = x86_64 ] || die "staged RPM architecture mismatch: $identity"
    printf '%s\n' "$name"
    [ "$(rpm -K --define "_dbpath $HOME/rpmdb" "$rpm_dir/$file" | grep -c 'signatures OK' || true)" -eq 1 ] \
      || die "staged x86_64 RPM signature verification failed: $file"
  done | sort)"
  [ "$names" = "$(printf '%s\n' createrepo-c dnf5 libcomps libpopt-static librepo libsolv rpm zchunk | sort)" ] \
    || die "staged x86_64 stack package roster differs from the pinned 8-package build"
  rm -f "$WORK/rpms-project/"*.rpm
  cp "${files[@]/#/$rpm_dir/}" "$WORK/rpms-project/"
  cp "$PROJECT_STACK_KEY" "$WORK/termux-rpm.gpg"
  create_x86_bionic_capability_rpm
  log "verified and staged 8 signed x86_64 project RPMs (key $PROJECT_STACK_KEY_FINGERPRINT)"
}

# RPM scriptlets use /system/bin/sh, which is supplied by Android rather than
# by a Termux DEB. Record those real Bionic system capabilities explicitly so
# the x86 dependency test can run without --nodeps. The ghost entries are not
# shipped files; runtime qualification separately verifies both paths exist.
create_x86_bionic_capability_rpm() {
  local top="$WORK/bionic-system-rpm" spec="$WORK/bionic-system-rpm/termux-bionic-system.spec"
  mkdir -p "$top/SOURCES" "$top/SPECS" "$top/BUILD" "$top/RPMS" "$top/SRPMS"
  cat > "$spec" <<'EOF'
Name: termux-bionic-system
Version: 1
Release: 1
Summary: Android Bionic system paths required by Termux RPM scriptlets
License: Public Domain
BuildArch: x86_64
Provides: /system/bin/sh
Provides: /system/bin/linker64

%description
Metadata record for Android-provided Bionic paths. These ghost paths are
checked in the actual Termux Runtime rootfs and are not packaged by this RPM.

%prep

%build

%install
mkdir -p %{buildroot}

%files
%ghost /system/bin/sh
%ghost /system/bin/linker64
EOF
  rpmbuild -bb --define "_topdir $top" "$spec" \
    || die "could not build explicit x86_64 Bionic system capability RPM"
  local capability_rpm="$top/RPMS/x86_64/termux-bionic-system-1-1.x86_64.rpm"
  [ -s "$capability_rpm" ] || die "Bionic system capability RPM is missing"
  rpm --addsign "$capability_rpm" \
    || die "could not sign x86_64 Bionic system capability RPM"
  [ "$(rpm -K --define "_dbpath $HOME/rpmdb" "$capability_rpm" | grep -c 'signatures OK' || true)" -eq 1 ] \
    || die "x86_64 Bionic system capability RPM signature failed verification"
  cp "$capability_rpm" "$WORK/rpms-project/"
  log "signed explicit /system/bin/sh and /system/bin/linker64 Bionic capability package"
}

download_project_rpms() {
  log "PASO 5/14 — descargando 8 .rpm del proyecto desde gh-pages"
  local repo_state="$WORK/project-repo"
  local repo_base="${PROJECT_RPM_URL%/}"
  mkdir -p "$repo_state"
  curl -fL "$repo_base/termux-rpm.gpg" -o "$repo_state/termux-rpm.gpg" \
    || die "no se pudo descargar termux-rpm.gpg desde $repo_base"
  [ -s "$repo_state/termux-rpm.gpg" ] || die "termux-rpm.gpg descargado pero vacío"
  local verify_home="$repo_state/gnupg"
  mkdir -m 700 "$verify_home"
  gpg --homedir "$verify_home" --batch --import "$repo_state/termux-rpm.gpg" \
    || die "no se pudo importar la clave pública del repositorio"
  python3 "$SCRIPT_DIR/scripts/verify-repo-keyring.py" \
    --homedir "$verify_home" --fingerprint "$GPG_KEY_FINGERPRINT" \
    || die "termux-rpm.gpg debe contener solo la clave fijada $GPG_KEY_FINGERPRINT"
  # rpm -K reads its own local keyring rather than the isolated GPG home. The
  # fingerprint was pinned above, so import the verified project repository
  # key here before checking the published stack RPM signatures.
  rpm --define "_dbpath $HOME/rpmdb" --import "$repo_state/termux-rpm.gpg" \
    || die "no se pudo importar la clave fijada del repositorio RPM en la keyring local"
  cp "$repo_state/termux-rpm.gpg" "$WORK/termux-rpm.gpg"
  # La verificación GPG usa una keyring aislada con el fingerprint fijado.
  GNUPGHOME="$verify_home" python3 "$SCRIPT_DIR/scripts/fetch-rpm-repo-state.py" \
    --baseurl "$repo_base" --output "$repo_state" \
    || die "no se pudo descargar y verificar la metadata firmada del repositorio"
  curl -fL "$repo_base/catalog.json" -o "$repo_state/catalog.json" \
    || die "no se pudo descargar catalog.json del repositorio"
  curl -fL "$repo_base/catalog.json.asc" -o "$repo_state/catalog.json.asc" \
    || die "no se pudo descargar la firma de catalog.json"
  gpg --homedir "$verify_home" --batch --verify "$repo_state/catalog.json.asc" "$repo_state/catalog.json" \
    || die "la firma de catalog.json no es válida"
  local -a resolve_stack=("${PROJECT_STACK[@]}") filtered_stack=()
  if [ -n "$PROJECT_RPM_OVERRIDE" ]; then
    local override_name found=0
    for override_name in "${PROJECT_STACK[@]}"; do
      if [ "$override_name" = dnf5 ]; then
        found=1
      else
        filtered_stack+=("$override_name")
      fi
    done
    [ "$found" -eq 1 ] || die "the staged RPM override must replace a package in the configured project stack"
    resolve_stack=("${filtered_stack[@]}")
    log "  dnf5 will be supplied by the separately hash-pinned and signed qualification RPM; all other project packages remain catalog-verified"
  fi
  python3 "$SCRIPT_DIR/scripts/resolve-project-stack.py" \
    --baseurl "$repo_base" --repodata-dir "$repo_state" \
    --catalog "$repo_state/catalog.json" --recipes "$SCRIPT_DIR/packages" \
    --output "$WORK/rpms-project" --arch "$ARCH" --stack "${resolve_stack[@]}" \
    --require-complete-catalog \
    || die "no se pudo resolver y verificar el stack RPM publicado"

  local total ok
  total="$(find "$WORK/rpms-project/" -maxdepth 1 -name '*.rpm' | wc -l)"
  ok="$(rpm -K --define "_dbpath $HOME/rpmdb" "$WORK/rpms-project/"*.rpm | grep -c 'signatures OK' || true)"
  [ "$ok" -eq "$total" ] || die "solo $ok/$total RPMs del proyecto tienen firmas válidas"

  local name n=0
  for name in "${resolve_stack[@]}"; do
    n=$((n+1))
    log "  [${n}] $name descargado y validado contra el catálogo firmado"
  done
  local nr
  nr="$(find "$WORK/rpms-project/" -maxdepth 1 -name '*.rpm' | wc -l)"
  [ "$nr" -eq "${#resolve_stack[@]}" ] || die "se esperaban ${#resolve_stack[@]} .rpm del proyecto, hay $nr"
  log "  OK: $nr .rpm del proyecto descargados y verificados contra metadata firmada"
}

# Replace exactly one project RPM only after both the signed repository stack
# and the qualification-built replacement have independently passed checks.
apply_project_rpm_override() {
  [ -n "$PROJECT_RPM_OVERRIDE" ] || return 0
  local actual_sha identity sig_ok
  actual_sha="$(sha256sum "$PROJECT_RPM_OVERRIDE" | awk '{print $1}')"
  [ "$actual_sha" = "$PROJECT_RPM_OVERRIDE_SHA256" ] \
    || die "project RPM override SHA256 mismatch: $actual_sha"
  identity="$(rpm -qp --qf '%{NAME}-%{VERSION}-%{RELEASE}.%{ARCH}' "$PROJECT_RPM_OVERRIDE")"
  [[ "$identity" == dnf5-*.$ARCH ]] \
    || die "project RPM override architecture does not match $ARCH; got $identity"
  rpm --define "_dbpath $HOME/rpmdb" --import "$PROJECT_RPM_OVERRIDE_KEY" \
    || die "could not import qualification public key for local RPM signature check"
  sig_ok="$(rpm -K --define "_dbpath $HOME/rpmdb" "$PROJECT_RPM_OVERRIDE" | grep -c 'signatures OK' || true)"
  [ "$sig_ok" -eq 1 ] || die "project RPM override does not have a valid signature in the local RPM keyring"
  rm -f "$WORK/rpms-project/dnf5-"*.rpm
  cp "$PROJECT_RPM_OVERRIDE" "$WORK/rpms-project/"
  log "  dnf5 project RPM replaced by signed, hash-pinned qualification build: $identity"
}

# --- PASO 6: población de la rpmdb ---------------------------------------------
populate_rpmdb() {
  log "PASO 6/14 — poblando la rpmdb sqlite con rpm --root ($SUDO)"
  # dbpath RELATIVO al root (rpm >= 4.16 lo une a --root; M1: verificación final
  # también con --root).
  $SUDO rpm --initdb --root "$ROOTFS" --dbpath "$DBREL" \
    || die "rpm --initdb falló"
  python3 "$SCRIPT_DIR/scripts/check-rpm-file-conflicts.py" \
        "$WORK/rpms/"*.rpm "$WORK/rpms-project/"*.rpm \
    || die "el preflight detectó colisiones RPM no permitidas"
  if [ "$ARCH" = "x86_64" ]; then
    # Verify the complete signed Termux closure and project stack with RPM's
    # dependency resolver before the existing metadata-only assembly operation
    # below. This test does not write the target RPMDB or run package scripts.
    $SUDO rpm -Uvh --test --root "$ROOTFS" --dbpath "$DBREL" --noscripts --replacefiles \
      "$WORK/rpms/"*.rpm "$WORK/rpms-project/"*.rpm \
      || die "x86_64 RPM package dependency closure failed the non-mutating transaction test"
    log "  x86_64 dependency closure passed rpm --test without --nodeps"
  fi
  $SUDO rpm -ivh --root "$ROOTFS" --dbpath "$DBREL" \
        --ignorearch --nodeps --noscripts --replacefiles \
        "$WORK/rpms/"*.rpm "$WORK/rpms-project/"*.rpm \
    || die "rpm -ivh (población) falló"
  # Importar en la rpmdb del rootfs los mismos bytes cuya huella se fijó antes
  # de verificar repomd/catalog (gpgcheck sin prompt en el dispositivo).
  [ -s "$WORK/termux-rpm.gpg" ] \
    || die "falta la clave pública fijada y verificada en $WORK/termux-rpm.gpg"
  $SUDO rpm --root "$ROOTFS" --dbpath "$DBREL" --import "$WORK/termux-rpm.gpg" \
    || die "importación de la clave pública fijada en la rpmdb falló"
  if [ -n "$PROJECT_RPM_OVERRIDE" ]; then
    $SUDO rpm --root "$ROOTFS" --dbpath "$DBREL" --import "$PROJECT_RPM_OVERRIDE_KEY" \
      || die "importación de la clave pública efímera del dnf5 override en la rpmdb falló"
  fi
  # El rootfs queda con ficheros propiedad de root; se normaliza al usuario del
  # runner para poder leer/zipear (la propiedad no importa en el dispositivo).
  $SUDO chown -R "$(id -u):$(id -g)" "$ROOTFS"
  log "  rpmdb poblada"
}

# --- PASO 7: conffiles de dnf5 (verificar, no reescribir) -----------------------
# verify_termux_repo <path>: greps de verificación comunes (conffile o fallback).
verify_termux_repo() {
  local repo="$1"
  grep -q "Leonisaurov.github.io/dnf-for-termux/rpm/" "$repo" \
    || die "termux.repo no apunta a gh-pages (Leonisaurov.github.io/dnf-for-termux/rpm/)"
  grep -q 'gpgcheck=1' "$repo" || die "termux.repo sin gpgcheck=1"
  grep -q 'repo_gpgcheck=1' "$repo" || die "termux.repo sin repo_gpgcheck=1"
  grep -q 'termux-rpm.gpg' "$repo" || die "termux.repo sin gpgkey termux-rpm.gpg"
}

configure_dnf5() {
  log "PASO 7/14 — verificando conffiles de dnf5"
  local repo="$USR/etc/yum.repos.d/termux.repo"
  local conf="$USR/etc/dnf/dnf.conf"
  local pkg_src="$SCRIPT_DIR/$PKG_WRAPPER_SRC"

  # termux.repo lo instala el .rpm de dnf5: SOLO se verifica que exista y apunte
  # a gh-pages con gpgcheck=1 repo_gpgcheck=1 y la gpgkey de termux-rpm.gpg.
  if [ -f "$repo" ]; then
    verify_termux_repo "$repo"
    log "  $repo OK (gh-pages, gpgcheck=1 repo_gpgcheck=1, gpgkey termux-rpm.gpg)"
  else
    warn "  $repo NO existe (el .rpm de dnf5 debería haberlo instalado) — generando termux.repo correcto"
    mkdir -p "$USR/etc/yum.repos.d"
    # Red de seguridad SOLO: el .rpm de dnf5 YA instala un termux.repo correcto
    # (gh-pages, gpgcheck=1 repo_gpgcheck=1, gpgkey termux-rpm.gpg); este fallback
    # escribe el mismo contenido por si el conffile no llegara al rootfs.
    printf '# termux.repo - repositorio dnf-for-termux (gh-pages)\n[termux]\nname=Termux RPM Repository\nbaseurl=https://Leonisaurov.github.io/dnf-for-termux/rpm/\nenabled=1\ngpgcheck=1\nrepo_gpgcheck=1\ngpgkey=https://Leonisaurov.github.io/dnf-for-termux/rpm/termux-rpm.gpg\n' > "$repo"
    # re-ejecutar las mismas verificaciones tras escribirlo
    verify_termux_repo "$repo"
    log "  $repo generado OK (gh-pages, gpgcheck=1 repo_gpgcheck=1, gpgkey termux-rpm.gpg)"
  fi

  if [ -f "$conf" ]; then
    log "  $conf OK"
  else
    warn "  $conf NO existe — copiando de config/ con @PREFIX@"
    mkdir -p "$USR/etc/dnf"
    sed "s#@PREFIX@#/data/data/com.termux/files/usr#g" \
      "$SCRIPT_DIR/config/dnf/dnf.conf" > "$conf"
  fi

  # bin/pkg → wrapper dnf5 (m1): el bin/pkg de termux-tools despacha a pacman
  # (inexistente aquí) vía termux-setup-package-manager (que valida solo
  # apt|pacman y hace exit 1 con cualquier otro valor). Se sobrescribe con el
  # wrapper self-contained config/pkg.dnf5 ANTES del empaquetado (PASO 12).
  # NOTA (comportamiento conocido): sobrescribir bin/pkg deja la rpmdb con el
  # hash del pkg ORIGINAL de termux-tools → `rpm -V`/`verify` reportará bin/pkg
  # como modificado; además, un reinstall de termux-tools (`pkg install -r`)
  # devolvería el pkg-pacman roto.
  [ -f "$pkg_src" ] || die "no existe el wrapper de pkg: $pkg_src"
  rm -f "$USR/bin/pkg"
  cp "$pkg_src" "$USR/bin/pkg"
  chmod 0755 "$USR/bin/pkg"
  grep -q '^#!/usr/bin/env bash' "$USR/bin/pkg" \
    || die "bin/pkg instalado no es el wrapper esperado (config/pkg.dnf5)"
  log "  bin/pkg sobrescrito: wrapper dnf5 ($pkg_src)"
}

# --- PASO 8: limpieza de la rpmdb (M2) -----------------------------------------
cleanup_rpmdb() {
  log "PASO 8/14 — checkpoint e integridad de la rpmdb sqlite"
  local dbdir="$USR/var/lib/rpm"
  local db="$dbdir/rpmdb.sqlite" checkpoint busy out
  # RPM 4.18.2 (runner) and 4.18.1-4 (Termux target) use rpmdb.sqlite.
  # Never unlink a WAL: checkpoint it after all RPM processes have exited, then
  # let SQLite close normally so it removes its own empty sidecars.
  [ -s "$db" ] || die "rpmdb sqlite real ausente o vacía: $db"
  checkpoint="$(sqlite3 "$db" "PRAGMA wal_checkpoint(TRUNCATE);" 2>&1)" \
    || die "no se pudo checkpointar rpmdb.sqlite: $checkpoint"
  busy="${checkpoint%%|*}"
  [ "$busy" = "0" ] || die "wal_checkpoint(TRUNCATE) ocupado: $checkpoint"
  out="$(sqlite3 "$db" "PRAGMA integrity_check;" 2>&1)" \
    || die "no se pudo comprobar rpmdb.sqlite: $out"
  [ "$out" = "ok" ] || die "PRAGMA integrity_check falló en rpmdb.sqlite: $out"
  log "  rpmdb.sqlite: checkpoint limpio; integrity_check=ok"
}

# --- PASO 9: auditoría DT_NEEDED estática (C6) ----------------------------------
dt_needed_audit() {
  log "PASO 9/14 — auditoría DT_NEEDED con readelf (estático; no se ejecuta ningún ELF)"
  : > "$WORK/dt-needed-audit.txt"
  local libdir="$USR/lib" libexecdir="$USR/libexec"
  local -A have=()
  local f elf need fail=0 nelf=0 nneed=0
  # sonames disponibles en lib/ y libexec/: los paquetes Termux instalan la lib
  # real con sufijo de versión (libz.so.1.3.2) MÁS un symlink soname
  # (libz.so.1), y los DT_NEEDED apuntan al SONAME (el symlink). Con -type f
  # solo, el symlink quedaba fuera del mapa → ~250 falsos MISS. Se incluyen los
  # symlinks (sin -L: el basename de la ruta del symlink ES el SONAME buscado).
  while IFS= read -r f; do
    [ -n "$f" ] || continue
    have[$(basename "$f")]=1
  done < <(find "$libdir" "$libexecdir" -maxdepth 1 \( -type f -o -type l \) -name '*.so*' 2>/dev/null)

  # ELF en bin/, lib/, libexec/ (file los identifica aunque sean aarch64)
  while IFS= read -r elf; do
    [ -n "$elf" ] || continue
    nelf=$((nelf+1))
    while IFS= read -r need; do
      [ -n "$need" ] || continue
      nneed=$((nneed+1))
      if [ -n "${have[$need]:-}" ]; then
        printf 'OK   %s -> %s\n' "${elf#$USR/}" "$need" >> "$WORK/dt-needed-audit.txt"
      elif in_bionic_libs "$need"; then
        printf 'SYS  %s -> %s (bionic del dispositivo)\n' "${elf#$USR/}" "$need" >> "$WORK/dt-needed-audit.txt"
      elif in_clang_runtime "$need"; then
        printf 'SYS  %s -> %s (runtime clang sanitizer, no empaquetado)\n' "${elf#$USR/}" "$need" >> "$WORK/dt-needed-audit.txt"
      else
        printf 'MISS %s -> %s\n' "${elf#$USR/}" "$need" >> "$WORK/dt-needed-audit.txt"
        warn "DT_NEEDED sin resolver: $need (en ${elf#$USR/})"
        fail=1
      fi
    done < <(readelf -d "$elf" 2>/dev/null | sed -n 's/.*NEEDED.*\[\(.*\)\]/\1/p')
  done < <(find "$USR/bin" "$libdir" "$libexecdir" -type f -print0 2>/dev/null \
           | xargs -0 file 2>/dev/null | grep -i 'ELF' | cut -d: -f1 | sort -u)

  if [ "$fail" -ne 0 ]; then
    die "hay DT_NEEDED sin resolver (ver $WORK/dt-needed-audit.txt)"
  fi
  log "  OK: $nelf ELF auditados, $nneed NEEDED resueltos (log: $WORK/dt-needed-audit.txt)"
}

# --- PASO 10: SYMLINKS.txt (formato target←path) --------------------------------
generate_symlinks() {
  log "PASO 10/14 — SYMLINKS.txt (formato target←path) y borrado de symlinks"
  (
    cd "$USR"
    while read -r -d '' link; do
      echo "$(readlink "$link")←${link#./}" >> SYMLINKS.txt
      rm -f "$link"
    done < <(find . -type l -print0)
  )
  local n
  n="$(wc -l < "$USR/SYMLINKS.txt")"
  log "  SYMLINKS.txt: $n entradas (paths relativos a \$PREFIX, sin prefijo data/)"
  [ "$n" -gt 0 ] || warn "  no se encontraron symlinks en el árbol"
}

# --- PASO 11: auditoría bin/ sin gestores de paquetes ajenos (m1) ---------------
audit_no_pkg_managers() {
  log "PASO 11/14 — auditoría bin/: sin apt/pacman/dpkg/makepkg (m1)"
  local bad
  bad="$(find "$USR/bin" -maxdepth 1 \( -type f -o -type l \) -printf '%f\n' 2>/dev/null \
         | grep -Ex 'apt|apt-get|apt-cache|dpkg|pacman|makepkg|repo-add' || true)"
  if [ -n "$bad" ]; then
    die "bin/ contiene gestores de paquetes no deseados: $(printf '%s ' $bad)"
  fi
  log "  OK: bin/ sin apt/pacman/dpkg/makepkg/repo-add"
}

# --- PASO 12: empaquetado zip ----------------------------------------------------
package_zip() {
  log "PASO 12/14 — empaquetando zip (entries relativos a \$PREFIX)"
  local zipfile="$OUT_DIR/bootstrap-$ARCH.zip"
  rm -f "$zipfile"
  ( cd "$USR" && zip -9r "$zipfile" . -x 'var/cache/*' 'tmp/*' 'var/tmp/*' \
      && zip -q "$zipfile" tmp/ var/tmp/ )
  # entries sin prefijo data/ ni ./; SYMLINKS.txt presente
  if unzip -l "$zipfile" | grep -qE '(^| )data/'; then
    die "el zip contiene entries con prefijo data/ — revisar el empaquetado"
  fi
  if ! unzip -l "$zipfile" | grep -q 'SYMLINKS.txt'; then
    die "SYMLINKS.txt ausente en el zip"
  fi
  local first
  first="$(unzip -l "$zipfile" | awk 'NR>=4 {print $4; exit}')"
  case "$first" in
    bin/*|etc/*|lib/*|libexec/*|share/*|var/*|SYMLINKS.txt) : ;;
    *) die "primer entry inesperado en el zip: $first" ;;
  esac
  log "  zip creado: $zipfile"
}

# --- PASO 13: verificaciones finales ---------------------------------------------
verify_outputs() {
  log "PASO 13/14 — verificaciones finales"
  local zipfile="$OUT_DIR/bootstrap-$ARCH.zip" count size npub archive_root archive_prefix archive_count
  local root_inventory archive_inventory
  unzip -l "$zipfile" | tail -1
  # M1: rpm -qa con --root (sudo cuando aplica); rango [90,200] (m3) y clave
  # pública importada (gpg-pubkey >= 1): cota inferior alta para detectar un
  # cierre roto (el cierre APT debe dar >=90 + el stack del proyecto).
  count="$($SUDO rpm -qa --root "$ROOTFS" --dbpath "$DBREL" 2>/dev/null | wc -l)"
  if [ "$count" -lt 90 ] || [ "$count" -gt 200 ]; then
    die "rpm -qa count fuera de [90,200]: $count (m3)"
  fi
  npub="$($SUDO rpm -qa --root "$ROOTFS" --dbpath "$DBREL" 2>/dev/null | grep -c '^gpg-pubkey-' || true)"
  [ "$npub" -ge 1 ] || die "rpmdb del rootfs sin gpg-pubkey (se importó termux-rpm.gpg?)"
  log "  rpm -qa (rootfs): $count paquetes — rango [90,200] OK (m3); gpg-pubkey: $npub"
  # Verify the actual database as it will be laid out after ZIP extraction.
  # rpm -qa must reopen the extracted DB and agree with its SQLite Packages
  # table; this catches an empty decoy DB and missing package rows in the ZIP.
  archive_root="$WORK/archive-verify-root"
  archive_prefix="$archive_root/data/data/com.termux/files/usr"
  rm -rf "$archive_root"
  mkdir -p "$archive_prefix"
  unzip -q "$zipfile" -d "$archive_prefix" \
    || die "no se pudo extraer el ZIP para verificar su rpmdb"
  python3 "$SCRIPT_DIR/scripts/verify-bootstrap-elf-abi.py" "$archive_prefix" \
    || die "the extracted bootstrap has unresolved fmt ABI imports"
  # Inspect the extracted database before invoking RPM: its read-only query can
  # create transient WAL/SHM files, which are not evidence about the archive.
  python3 "$SCRIPT_DIR/scripts/verify-bootstrap-rpmdb.py" \
    "$archive_prefix/var/lib/rpm/rpmdb.sqlite" --rpm-count "$count" \
    || die "la rpmdb extraída del ZIP no está completa o íntegra"
  archive_count="$($SUDO rpm -qa --root "$archive_root" --dbpath "$DBREL" 2>/dev/null | wc -l)"
  [ "$archive_count" -eq "$count" ] \
    || die "rpm -qa del ZIP extraído ($archive_count) difiere del rootfs ($count)"
  root_inventory="$WORK/rpm-inventory-rootfs.txt"
  archive_inventory="$WORK/rpm-inventory-archive.txt"
  $SUDO rpm -qa --root "$ROOTFS" --dbpath "$DBREL" \
    --qf '%{NAME}-%{VERSION}-%{RELEASE}.%{ARCH}\n' | sort > "$root_inventory"
  $SUDO rpm -qa --root "$archive_root" --dbpath "$DBREL" \
    --qf '%{NAME}-%{VERSION}-%{RELEASE}.%{ARCH}\n' | sort > "$archive_inventory"
  cmp -s "$root_inventory" "$archive_inventory" \
    || die "el inventario NEVRA de la rpmdb extraída difiere del rootfs"
  # Coherencia rpmdb (CA): TODO lo que el bootstrap instala debe estar en la
  # rpmdb. instalados = manifest (cierre APT) + stack (gh-pages) + las
  # gpg-pubkey importadas. Assert ≥ manifest+stack: tolera claves gpg extra no
  # deterministas; el desglose exacto y los huérfanos salen después como avisos.
  local count_manifest count_stack expected
  local installed_n manifest_n known_n orphans missing
  count_manifest="$(wc -l < "$WORK/manifest.txt")"
  count_stack="$(find "$WORK/rpms-project" -maxdepth 1 -type f -name '*.rpm' | wc -l)"
  expected=$((count_manifest + count_stack))
  if [ "$count" -lt "$expected" ]; then
    die "coherencia rpmdb rota: $count instalados < $expected esperados ($count_manifest manifest + $count_stack stack + $npub gpg-pubkey)"
  fi
  log "  coherencia rpmdb: $count = $count_manifest manifest + $count_stack stack + $npub gpg-pubkey (+$((count - expected - npub)) extra)"
  # Desglose por nombre: la base esperada incluye el manifest APT, todos
  # los RPM realmente staged (incluida la capability Bionic x86_64) y la clave
  # gpg-pubkey. No inferir nombres desde PROJECT_STACK: no contiene la RPM
  # metadata-only ni necesariamente paquetes auxiliares como libpopt-static.
  installed_n="$WORK/installed-names.txt"
  manifest_n="$WORK/manifest-names.txt"
  known_n="$WORK/known-names.txt"
  $SUDO rpm -qa --root "$ROOTFS" --dbpath "$DBREL" --qf '%{NAME}\n' 2>/dev/null | sort -u > "$installed_n"
  cut -d'|' -f1 "$WORK/manifest.txt" | sort -u > "$manifest_n"
  cat "$manifest_n" > "$known_n"
  while IFS= read -r stack_rpm; do
    [ -n "$stack_rpm" ] || continue
    $SUDO rpm -qp --qf '%{NAME}\n' "$stack_rpm" >> "$known_n" \
      || die "could not query staged project RPM name: $stack_rpm"
  done < <(find "$WORK/rpms-project" -maxdepth 1 -type f -name '*.rpm' -print | sort)
  sort -u -o "$known_n" "$known_n"
  orphans="$(comm -23 "$installed_n" "$known_n" | grep -vx 'gpg-pubkey' || true)"
  missing="$(comm -23 "$manifest_n" "$installed_n" || true)"
  if [ -n "$orphans" ]; then
    warn "  $(( $(printf '%s\n' "$orphans" | wc -l) )) paquetes instalados fuera del manifest APT, RPM staged o gpg-pubkey: $(printf '%s ' $orphans)"
  else
    log "  sin paquetes desconocidos: todo está en el manifest APT, RPM staged o gpg-pubkey"
  fi
  if [ -n "$missing" ]; then
    warn "  $(( $(printf '%s\n' "$missing" | wc -l) )) paquetes del manifest NO instalados: $(printf '%s ' $missing)"
  fi
  # tamaño < 300MB (m2; warning)
  size="$(stat -c %s "$zipfile")"
  if [ "$size" -gt $((300*1024*1024)) ]; then
    warn "  tamaño del zip: $((size/1024/1024)) MB ≥ 300 MB (m2)"
  else
    log "  tamaño del zip: $((size/1024/1024)) MB (< 300 MB OK, m2)"
  fi
  # sha256 (m4) para las release notes
  sha256sum "$zipfile" | awk '{print $1}' > "$WORK/bootstrap-$ARCH.sha256"
  # manifest viaja con el artifact (CA-9: reproducibilidad)
  cp "$WORK/manifest.txt" "$OUT_DIR/manifest.txt"
  log "  sha256 escrito en $WORK/bootstrap-$ARCH.sha256"
  log "  manifest copiado a $OUT_DIR/manifest.txt"
}

# --- PASO 14: resumen --------------------------------------------------------------
summary() {
  log "PASO 14/14 — resumen"
  local zipfile="$OUT_DIR/bootstrap-$ARCH.zip" npkgs size gpg_count
  npkgs="$(wc -l < "$WORK/manifest.txt")"
  size="$(stat -c %s "$zipfile")"
  gpg_count="$($SUDO rpm -qa --root "$ROOTFS" --dbpath "$DBREL" 2>/dev/null | grep -c '^gpg-pubkey-' || true)"
  log "  paquetes oficiales APT (manifest): $npkgs"
  log "  stack del proyecto (gh-pages):     ${#PROJECT_STACK[@]}"
  log "  total rpm -qa (rootfs):            $($SUDO rpm -qa --root "$ROOTFS" --dbpath "$DBREL" 2>/dev/null | wc -l)"
  log "  claves gpg (gpg-pubkey):           $gpg_count"
  log "  tamaño del zip:                     $((size/1024/1024)) MB"
  log "  sha256:                             $(cat "$WORK/bootstrap-$ARCH.sha256")"
  log "  salidas:"
  log "    zip:    $zipfile"
  log "    sha256: $WORK/bootstrap-$ARCH.sha256"
  log "    work:   $WORK (debs/, rpms/, rpms-project/, rootfs/, manifest.txt)"
}

# --- main -------------------------------------------------------------------------
main() {
  parse_args "$@"
  SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
  APT_SEEDS="${APT_SEEDS_OVERRIDE:-$SCRIPT_DIR/config/termux-apt-seeds.txt}"
  APT_CONVERTER="$SCRIPT_DIR/scripts/termux-apt-to-rpm.py"
  [ -f "$APT_SEEDS" ] || die "no existe la lista de semillas APT: $APT_SEEDS"
  [ -f "$SCRIPT_DIR/config/termux-autobuilds.gpg" ] || die "falta la clave oficial de Termux APT"
  require python3 dpkg dpkg-deb curl zip unzip rpm rpmbuild sqlite3 readelf nm c++filt gpg file sha256sum gunzip
  python3 -c 'import rpm' >/dev/null 2>&1 \
    || die "falta python3-rpm para el preflight de conflictos RPM"
  [ -n "$SUDO" ] && require sudo

  prepare_dirs
  resolve_package_set
  download_pkgs
  convert_pkgs
  if [ "$MODE" = repo ]; then
    # Modo repo (repo-full.yml): salida temprana tras el paso 4. Sin rpmdb,
    # conffiles, DT_NEEDED, SYMLINKS.txt, zip ni verificaciones del paso 13.
    # Limpiar OUT_DIR entre runs: evita que .rpm obsoletos (o manifest/pkg-table
    # de un run anterior con distinto conjunto) se cuelen en el repo ensamblado.
    rm -f "$OUT_DIR"/*.rpm "$OUT_DIR"/manifest.txt "$OUT_DIR"/pkg-table.txt
    #   - stack del proyecto: opcional. Con --no-project NO se descarga (el
    #     workflow repo-full.yml lo añade aparte — 9 .rpm incl. dnf-hello —
    #     desde gh-pages o artifacts de build.yml). Sin --no-project se bajan
    #     los 8 de PROJECT_STACK (patrón probado del paso 5).
    #   - dnf-hello: no está en el cierre APT ni en PROJECT_STACK, así que el cierre
    #     nunca lo incluye; el workflow lo añade explícitamente al stack.
    [ -n "$NO_PROJECT" ] || download_project_rpms
    cp "$WORK"/rpms/*.rpm "$OUT_DIR"/
    [ -n "$NO_PROJECT" ] || cp "$WORK"/rpms-project/*.rpm "$OUT_DIR"/
    # manifest.txt (auditoría, 1 línea por paquete) y pkg-table.txt (lo
    # DESCARGABLE, nombre|filename|sha): el assert del workflow usa pkg-table.
    cp "$WORK/manifest.txt" "$OUT_DIR/manifest.txt"
    cp "$WORK/pkg-table.txt" "$OUT_DIR/pkg-table.txt"
    log "modo repo: $(ls "$OUT_DIR"/*.rpm | wc -l) .rpm + manifest.txt + pkg-table.txt en $OUT_DIR"
    exit 0
  fi
  if [ "$ARCH" = "x86_64" ]; then
    stage_qualified_project_stack
  else
    download_project_rpms
    apply_project_rpm_override
  fi
  populate_rpmdb
  configure_dnf5
  cleanup_rpmdb
  dt_needed_audit
  generate_symlinks
  audit_no_pkg_managers
  package_zip
  verify_outputs
  summary
}

main "$@"
