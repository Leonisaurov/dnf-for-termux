# dnf-for-termux

Port del gestor de paquetes **DNF5** —y su ecosistema RPM: `rpm`, `libsolv`, `librepo`,
`libcomps`, `zchunk`, `createrepo-c`— a **Termux/Android** (aarch64), construido como un
**overlay sobre [`termux/termux-packages`](https://github.com/termux/termux-packages)**.

El proyecto **funciona de verdad en un dispositivo Android real**: `dnf5` instala RPMs
**firmados** desde un repositorio remoto con verificación GPG completa de paquetes y metadata
(`gpgcheck=1 repo_gpgcheck=1`), con historial de transacciones funcional y un
instalador/desinstalador simétricos.

## Estado

- **dnf5 5.4.2.1 operativo y validado en el dispositivo** (Fases 0–1.5 cerradas): instala y
  ejecuta RPMs reales, `dnf5 history list` sin SIGSEGV, firma GPG de paquetes y metadata
  operativa, deploy automatizado en CI.
- **Bootstrap del sistema (dnf5 como único gestor)**: generado y publicado como GitHub
  Release (`bootstrap-aarch64.zip`, ~73 MB, 95+ paquetes RPM).
- Fuente de verdad del detalle: [`PROGRESS.md`](PROGRESS.md) y [`REPORT.md`](REPORT.md).

## Desarrollo

El bootstrap y la sincronización RPM parten de paquetes binarios oficiales de Termux en APT
(`.deb`). `scripts/termux-apt-to-rpm.py` verifica la firma del `Release` y el hash del índice
`Packages.gz`; para el bootstrap resuelve el cierre definido en
[`config/termux-apt-seeds.txt`](config/termux-apt-seeds.txt), descarga los `.deb` y vuelve a
verificar cada SHA256 antes de convertirlos a RPM. La conversión traslada relaciones de
dependencia y restricciones de versión a EVR de RPM, además de conflictos, archivos de
configuración y scripts de mantenimiento que se puedan representar en RPM.

El workflow `repo-full.yml` está preparado para sincronizar semanalmente los nombres de paquete
del catálogo APT main firmado para `aarch64` y `all`. Compara SHA256 con el catálogo publicado y
convierte solo los paquetes nuevos o actualizados. Cuando un nombre coincide con el stack DNF5,
se conserva la versión propia del proyecto (actualmente `rpm` y `libpopt`); sus dependencias
compatibles se ajustan para esa versión. Cada RPM se firma y publica como asset de GitHub Release;
GitHub Pages sirve la metadata firmada y los nueve RPM propios de DNF5. Así el `baseurl` de DNF5 no
cambia y Pages no almacena el catálogo de varios gigabytes. Los assets se distribuyen en grupos de
hasta 900 por Release para respetar el límite de GitHub. El catálogo conserva los enlaces de los
RPM sin cambios y elimina assets antiguos cuando dejan de ser necesarios.

Los primeros tres runs completos (`47063305131`, `47070994427`, `47076932590`) fallaron durante
la conversión. El cuarto (`47084215536`) convirtió y firmó todos los RPM, pero GitHub rechazó la
creación de la Release porque `make_latest=false` se envió como booleano. El quinto
(`47089696246`) convirtió y firmó 3,040 paquetes; cargó 2,495 assets y después llegó al límite de
la API de Releases. No se publicó Pages, por lo que el catálogo todavía no incluye esos RPM.

Los assets de una Release son ahora el checkpoint duradero entre ejecuciones. Antes de convertir,
`repo-full.yml` busca assets con el mismo SHA256 del `.deb` y la misma revisión del conversor, y
comprueba el SHA256 que informa la API de GitHub. Si una ejecución vuelve a fallar durante la carga,
la siguiente reutiliza los RPM que alcanzó a publicar y continúa con los faltantes. Una comprobación
con el índice APT actual encontró 2,495 assets coincidentes; se espera convertir y publicar solo los
545 restantes después de excluir los dos nombres cubiertos por el stack propio. No se guarda el
catálogo completo en `actions/cache`: el lote parcial ya ocupa más de 11 GB en Releases.

Si la metadata anterior todavía no contiene un RPM, el workflow descarga ese asset de Releases y
verifica su SHA256 para poder generar `primary`, `filelists` y `other`. Una vez publicada la primera
metadata completa en Pages, los siguientes runs conservan sus registros y solo necesitan metadata
local para los paquetes nuevos o actualizados.

El catálogo cubre los nombres del repositorio oficial `main`; los repositorios opcionales `root`
y `x11` no están incluidos. El workflow `bootstrap.yml` mantiene el bootstrap compacto para
instalar DNF5.

## Instalación

Hay **dos modos** de usar dnf5 en Termux (guía detallada:
[`docs/INSTALLATION.md`](docs/INSTALLATION.md)):

| Modo | Rol de dnf5 | Comando rápido |
|---|---|---|
| **1. Alterno** | Convive con pacman/apt (no toca el sistema) | `bash scripts/install-dnf-termux.sh --assume-yes` |
| **2. Principal (bootstrap)** | Único gestor (reemplaza `usr/`) | Descargar `bootstrap-aarch64.zip` de las **Releases** y seguir la guía |

### Modo alterno (probarlo sin riesgos)

Requiere Termux con **termux-pacman** y `gh` (GitHub CLI) autenticado. Instala los 8 paquetes
del stack (`dnf5`, `rpm`, `libpopt`, `libsolv`, `librepo`, `libcomps`, `zchunk`,
`createrepo-c`) desde los artifacts del último build exitoso del CI:

```sh
bash scripts/install-dnf-termux.sh --assume-yes   # → dnf5 --version OK
dnf5 -y install dnf-hello && dnf-hello            # → "dnf5 funciona en Termux!"
```

Desinstalación: `bash scripts/uninstall-dnf-termux.sh` (`--purge` para borrar también clave de
firma y stagings — **cuidado**: `--purge` elimina `$HOME/dnf-gpg`, la clave de firma del repo).

### Modo principal (bootstrap, dnf5 como único gestor)

Descarga el asset **`bootstrap-aarch64.zip`** del release más reciente con tag
`bootstrap-...-rN+dnf5.android-7` en las **[Releases](https://github.com/Leonisaurov/dnf-for-termux/releases)**
(primer release: `bootstrap-2026.08.10-r1+dnf5.android-7`), verifica su sha256 y sigue los
pasos de instalación en sesión failsafe de [`docs/INSTALLATION.md`](docs/INSTALLATION.md)
(flujo "Switching package manager" de la wiki de Termux).

## Recursos

| Recurso | URL |
|---|---|
| Repo RPM (GitHub Pages) | https://leonisaurov.github.io/dnf-for-termux/rpm/ |
| Clave pública del repo | https://leonisaurov.github.io/dnf-for-termux/rpm/termux-rpm.gpg |
| Releases (bootstrap) | https://github.com/Leonisaurov/dnf-for-termux/releases |
| Workflow build (manual) | https://github.com/Leonisaurov/dnf-for-termux/actions/workflows/build.yml |
| Workflow repo-full (catálogo APT completo) | https://github.com/Leonisaurov/dnf-for-termux/actions/workflows/repo-full.yml |
| Workflow bootstrap | https://github.com/Leonisaurov/dnf-for-termux/actions/workflows/bootstrap.yml |
| Reporte formal | [`REPORT.md`](REPORT.md) |

## Documentación

- [`docs/INSTALLATION.md`](docs/INSTALLATION.md) — guía de instalación (modo alterno y bootstrap)
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — arquitectura
- [`docs/CI-PIPELINE.md`](docs/CI-PIPELINE.md) — pipeline de CI/CD
- [`docs/adding-a-package.md`](docs/adding-a-package.md) — cómo añadir un paquete al overlay
- [`BOOTSTRAP-DESIGN.md`](BOOTSTRAP-DESIGN.md) — spec del generador del bootstrap
- [`PROGRESS.md`](PROGRESS.md) — registro de progreso por sesiones
