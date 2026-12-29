TERMUX_PKG_HOMEPAGE=https://github.com/rpm-software-management/dnf5
TERMUX_PKG_DESCRIPTION="DNF5 is the next-generation version of the DNF package manager"
TERMUX_PKG_LICENSE="LGPL-2.1-or-later"
TERMUX_PKG_MAINTAINER="@termux"
TERMUX_PKG_VERSION=5.4.2.1
TERMUX_PKG_SRCURL=https://github.com/rpm-software-management/dnf5/archive/refs/tags/${TERMUX_PKG_VERSION}.tar.gz
TERMUX_PKG_SHA256=6b3f23275a99c66c4b416d4d312f22da779e90f29c881be73eabfc459fca4fef
TERMUX_PKG_REVISION=2
TERMUX_PKG_DEPENDS="rpm, libsolv, librepo, libcomps, zchunk, libsqlite, json-c, fmt, glib, libxml2, zstd, liblzma, openssl, zlib, libsmartcols, libandroid-glob"
TERMUX_PKG_BUILD_DEPENDS="libcurl"
TERMUX_PKG_EXTRA_CONFIGURE_ARGS="
-DWITH_DNF5DAEMON_SERVER=OFF
-DWITH_DNF5DAEMON_CLIENT=OFF
-DWITH_ACL=OFF
-DWITH_MODULEMD=OFF
-DWITH_SYSTEMD=OFF
-DWITH_HTML=OFF
-DWITH_MAN=OFF
-DWITH_TRANSLATIONS=OFF
-DWITH_TESTS=OFF
-DWITH_DNF5DAEMON_TESTS=OFF
-DWITH_SANITIZERS=OFF
-DWITH_PERL5=OFF
-DWITH_PYTHON3=OFF
-DWITH_RUBY=OFF
-DWITH_GO=OFF
-DWITH_DNF5_OBSOLETES_DNF=OFF
-DWITH_PYTHON_PLUGINS_LOADER=OFF
-DWITH_PLUGIN_APPSTREAM=OFF
-DWITH_PLUGIN_EXPIRED_PGP_KEYS=OFF
-DWITH_PLUGIN_RHSM=OFF
-DWITH_PLUGIN_MANIFEST=OFF
-DWITH_COMPS=ON
"
TERMUX_PKG_CONFFILES="etc/dnf/dnf.conf etc/yum.repos.d/termux.repo"

# toml11 es header-only y no existe como paquete termux. dnf5 hace
# find_package(toml11 REQUIRED) y usa #include <toml.hpp> sin enlazar un
# target (en Fedora los headers viven en /usr/include, en la ruta por
# defecto del compilador). Lo descargamos a $TERMUX_PKG_TMPDIR y generamos
# un config minimal para config-mode, con include_directories() apuntando
# al include extraido (replica el comportamiento de Fedora).
# Tambien aplica el overlay 0002 (.diff): el parche 0002-termux-paths-
# config-main no aplica limpio contra 5.4.2.1, y como es preferente (rutas
# FHS -> $PREFIX) se aplica aqui con fallo no fatal (|| true).
termux_step_post_get_source() {
	local TOML11_VERSION=4.3.0
	local toml11_src="$TERMUX_PKG_TMPDIR/toml11-${TOML11_VERSION}"
	local toml11_cfg="$TERMUX_PKG_TMPDIR/toml11"

	# M1: verificacion de checksum antes de extraer (SHA256 fijado en code review T11)
	local toml11_file="$TERMUX_PKG_TMPDIR/toml11.tar.gz"
	curl -fL -o "$toml11_file" "https://github.com/ToruNiina/toml11/archive/refs/tags/v${TOML11_VERSION}.tar.gz"
	echo "af95dab1bbb9b05a597e73d529a7269e13f1869e9ca9bd4779906c5cd96e282b  $toml11_file" | sha256sum -c -
	tar -xzf "$toml11_file" -C "$TERMUX_PKG_TMPDIR"
	rm -f "$toml11_file"

	mkdir -p "$toml11_cfg"
	cat > "$toml11_cfg/toml11Config.cmake" <<-EOF
		add_library(toml11::toml11 INTERFACE IMPORTED)
		set_target_properties(toml11::toml11 PROPERTIES
			INTERFACE_INCLUDE_DIRECTORIES "${toml11_src}/include")
		include_directories("${toml11_src}/include")
	EOF
	cat > "$toml11_cfg/toml11ConfigVersion.cmake" <<-EOF
		set(PACKAGE_VERSION "${TOML11_VERSION}")
		if(PACKAGE_VERSION VERSION_LESS PACKAGE_FIND_VERSION)
			set(PACKAGE_VERSION_COMPATIBLE FALSE)
		else()
			set(PACKAGE_VERSION_COMPATIBLE TRUE)
			if(PACKAGE_FIND_VERSION STREQUAL PACKAGE_VERSION)
				set(PACKAGE_VERSION_EXACT TRUE)
			endif()
		endif()
	EOF

	patch --forward --batch -p1 < "$TERMUX_PKG_BUILDER_DIR/0002-termux-paths-config-main.diff" || true
	# M2: el 0002 debe haber aplicado (rutas Termux en config_main); si no, falla duro
	grep -q 'PREFIX_PATH("/etc/dnf/protected.d' libdnf5/conf/config_main.cpp || { echo "ERROR: 0002-termux-paths-config-main.diff no aplico"; exit 1; }
}

# toml11 es header-only y no existe como paquete termux; dnf5 hace
# find_package(toml11 REQUIRED) y usa #include <toml.hpp>. Se descarga a
# $TERMUX_PKG_TMPDIR y se genera un config minimal para config-mode con
# include_directories() apuntando al include extraido. En pre_configure
# todas las variables del framework ya estan definidas, asi que aqui se
# anade la ruta de toml11 y el resto de ajustes de enlazado.
termux_step_pre_configure() {
	# Qualification pin: compile against the exact Termux fmt 12.2.1 ABI whose
	# signed aarch64 package is recorded in the build workflow. fmt's inline
	# namespace is part of the C++ ABI; a matching libfmt.so SONAME is not enough.
	local fmt_header="$TERMUX_PREFIX/include/fmt/base.h"
	local fmt_library="$TERMUX_PREFIX/lib/libfmt.so"
	local fmt_version
	[ -f "$fmt_header" ] || { echo "ERROR: missing pinned fmt header: $fmt_header" >&2; exit 1; }
	[ -f "$fmt_library" ] || { echo "ERROR: missing pinned fmt library: $fmt_library" >&2; exit 1; }
	fmt_version="$(awk '$1 == "#define" && $2 == "FMT_VERSION" { print $3; exit }' "$fmt_header")"
	[ "$fmt_version" = "120201" ] || { echo "ERROR: expected fmt FMT_VERSION=120201, found ${fmt_version:-missing}" >&2; exit 1; }
	echo "69af049b3bdb13b1c233970398660a149f2792f17e3d436f36a5d1cc4315345b  $fmt_header" | sha256sum --check --status \
		|| { echo "ERROR: fmt header bytes differ from signed Termux fmt 1:12.2.1" >&2; exit 1; }
	local fmt_library_sha
	case "${TERMUX_ARCH:-}" in
		aarch64) fmt_library_sha="997f94d81413e5ec382902944f09661814a5d5b1d9b8a5549c06130ef5645c66" ;;
		x86_64) fmt_library_sha="ddb6530f20cc882253cff98fc1e240e8aecee68e5d2c81fc139db65abb36fe46" ;;
		*) echo "ERROR: no signed fmt 12.2.1 runtime pin for TERMUX_ARCH=${TERMUX_ARCH:-missing}" >&2; exit 1 ;;
	esac
	printf '%s  %s\\n' "$fmt_library_sha" "$fmt_library" | sha256sum --check --status \
		|| { echo "ERROR: fmt runtime library bytes differ from signed Termux fmt 1:12.2.1 for $TERMUX_ARCH" >&2; exit 1; }
	echo "Verified pinned Termux fmt 1:12.2.1 headers and runtime library before configuring dnf5"
	LDFLAGS+=" -landroid-glob"
	TERMUX_PKG_EXTRA_CONFIGURE_ARGS+=" -Dtoml11_DIR=${TERMUX_PKG_TMPDIR}/toml11"
	# libandroid-glob provee glob()/globfree() (ausentes en bionic). El framework
	# propaga $LDFLAGS a los enlaces de CMake via -DCMAKE_LINKER=... $LDFLAGS, asi
	# que basta con anadirlo a LDFLAGS (patron oficial, igual que polybar/putty).
	# NO pasar -DCMAKE_*_LINKER_FLAGS desde TERMUX_PKG_EXTRA_CONFIGURE_ARGS:
	# se expande con word-splitting y las comillas/espacios rompen el try-compile
	# de CMake (run 30657768918: Unterminated quoted string).
}

# Los confiles se escriben en el MASSAGEDIR (el framework empaqueta desde
# ahi via make install DESTDIR=$TERMUX_PKG_MASSAGEDIR); si se escribieran en
# $TERMUX_PREFIX directo no entrarian en el .deb.
termux_step_post_make_install() {
	mkdir -p "$TERMUX_PKG_MASSAGEDIR$TERMUX_PREFIX/etc/dnf" \
		"$TERMUX_PKG_MASSAGEDIR$TERMUX_PREFIX/etc/yum.repos.d"

	cat > "$TERMUX_PKG_MASSAGEDIR$TERMUX_PREFIX/etc/dnf/dnf.conf" <<-EOF
		# dnf.conf - Configuración de DNF para Termux
		[main]
		gpgcheck=True
		installonly_limit=3
		clean_requirements_on_remove=True
		best=False
		skip_if_unavailable=True

		# Termux-specific paths
		cachedir=$TERMUX_PREFIX/var/cache/dnf
		pluginconfpath=$TERMUX_PREFIX/etc/dnf/plugins
		persistdir=$TERMUX_PREFIX/var/lib/dnf
		system_state_dir=$TERMUX_PREFIX/var/lib/dnf
		transaction_lock=$TERMUX_PREFIX/var/lib/dnf/lock
		varsdir=$TERMUX_PREFIX/etc/dnf/vars

		# Repositories
		reposdir=$TERMUX_PREFIX/etc/yum.repos.d
		vendor_conf_dir=$TERMUX_PREFIX/etc/yum.repos.d
	EOF

	cat > "$TERMUX_PKG_MASSAGEDIR$TERMUX_PREFIX/etc/yum.repos.d/termux.repo" <<-EOF
		# termux.repo - Repositorio RPM de dnf-for-termux en GitHub Pages
		[termux]
		name=Termux RPM Repository (dnf-for-termux)
		baseurl=https://Leonisaurov.github.io/dnf-for-termux/rpm/
		enabled=1
		gpgcheck=1
		repo_gpgcheck=1
		gpgkey=https://Leonisaurov.github.io/dnf-for-termux/rpm/termux-rpm.gpg
		# Repo firmado GPG (clave dnf-for-termux). El auto-import de la gpgkey
		# lo maneja dnf5 mediante el patch 0015 (librepo: "Bad GPG signature").
	EOF
}
