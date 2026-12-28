Warning: truncated output (original token count: 9029)
Total output lines: 713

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
#   --arch ARCH     arquitectura del target (default: aarch64)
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
  --arch ARCH     arquitectura del target (default: aarch64)
  --out DIR       dir de salida: zip del bootstrap (default: bootstrap-out/) o
                  .rpm + manifest.txt + pkg-table.txt (modo repo)
  --work DIR      dir de trabajo (default: ${TMPDIR:-$HOME/tmp}/bootstrap-work)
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
      --mode)        MODE="${2:?--mode necesita un valor}"; shift 2 ;;
      --no-project)  NO_PROJECT=1; shift ;;
      --help | -h)   usage; exit 0 ;;
      *) die "opción desconocida: $1 (usa --help)" ;;
    esac
  done
  [ "$MODE" = bootstrap ] || [ "$MODE" = repo ] \
    || die "modo inválido: '$MODE' (usa --mode bootstrap|repo)"
  [ "$ARCH" = "aarch64" ] || die "solo se soporta --arch aarch64 (se pidió '$ARCH')"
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
  log "  firmando …3029 tokens truncated… need; do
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
  count_stack="${#PROJECT_STACK[@]}"
  expected=$((count_manifest + count_stack))
  if [ "$count" -lt "$expected" ]; then
    die "coherencia rpmdb rota: $count instalados < $expected esperados ($count_manifest manifest + $count_stack stack + $npub gpg-pubkey)"
  fi
  log "  coherencia rpmdb: $count = $count_manifest manifest + $count_stack stack + $npub gpg-pubkey (+$((count - expected - npub)) extra)"
  # Desglose por nombre: huérfanos instalados (fuera de manifest+stack+gpg) y
  # paquetes del manifest que NO están instalados. Solo avisos: el assert ≥ ya
  # cubre lo crítico; esto deja evidencia en el log para el resumen.
  installed_n="$WORK/installed-names.txt"
  manifest_n="$WORK/manifest-names.txt"
  known_n="$WORK/known-names.txt"
  $SUDO rpm -qa --root "$ROOTFS" --dbpath "$DBREL" --qf '%{NAME}\n' 2>/dev/null | sort -u > "$installed_n"
  cut -d'|' -f1 "$WORK/manifest.txt" | sort -u > "$manifest_n"
  cat "$manifest_n" > "$known_n"
  printf '%s\n' "${PROJECT_STACK[@]}" >> "$known_n"
  sort -u -o "$known_n" "$known_n"
  orphans="$(comm -23 "$installed_n" "$known_n" | grep -v '^gpg-pubkey-' || true)"
  missing="$(comm -23 "$manifest_n" "$installed_n" || true)"
  if [ -n "$orphans" ]; then
    warn "  $(( $(printf '%s\n' "$orphans" | wc -l) )) paquetes instalados fuera de manifest+stack+gpg (huérfanos): $(printf '%s ' $orphans)"
  else
    log "  sin huérfanos: todo lo instalado está en manifest+stack+gpg-pubkey"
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
  APT_SEEDS="$SCRIPT_DIR/config/termux-apt-seeds.txt"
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
  download_project_rpms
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
