# CI y publicación del repositorio

GitHub Actions mantiene el repositorio RPM público en sincronía con el índice firmado de
Termux APT `main` para `aarch64` y `all`.

El primer run completo (`47063305131`) falló durante la conversión antes de publicar Releases o
Pages. Se añadieron traducciones para los casos detectados; falta ejecutar la versión corregida.
Hasta entonces, Pages conserva el repositorio RPM anterior.

## Flujos

| Workflow | Frecuencia | Función |
|----------|------------|---------|
| `build.yml` | Manual | Compila el stack propio de DNF5 en formato de paquete Termux. |
| `bootstrap.yml` | Semanal o manual | Genera y publica el bootstrap compacto para instalar DNF5. |
| `repo-full.yml` | Semanal o manual | Sincroniza el catálogo APT `main`, convierte cambios a RPM y publica el repositorio. |

## Sincronización completa

`repo-full.yml` verifica la firma del `Release` de Termux y el SHA256 del índice `Packages.gz`.
Compara cada paquete con el catálogo firmado que dejó la sincronización anterior. Convierte solo
paquetes nuevos o cuyo `.deb` cambió, firma los RPM y conserva los enlaces de los que no cambiaron.
Cuando cambia el conversor, vuelve a convertir el catálogo completo. Si un nombre APT choca con
un paquete propio del stack, se publica el RPM del stack para ese nombre; hoy ocurre con `rpm` y
`libpopt`. La dependencia exacta de `libpopt-static` se adapta a la revisión parcheada del stack.

Los RPM se publican como assets de GitHub Releases, en tandas de hasta 900 archivos. Los tags de
sincronización no sustituyen el release más reciente del bootstrap. La metadata `repodata/`, su
firma GPG, el manifiesto de sincronización y los nueve RPM propios del stack se publican en
GitHub Pages. El `baseurl` que usa DNF5 permanece estable:

```text
https://leonisaurov.github.io/dnf-for-termux/rpm/
```

La metadata firmada apunta directamente a cada asset RPM. Los assets que dejan de estar
referenciados se conservan durante 14 días y luego se eliminan. El catálogo cubre `termux-main`;
los repositorios opcionales `root` y `x11` están fuera de alcance.

## Firma y permisos

El workflow necesita el secret `RPM_SIGNING_KEY` y permisos `contents: write` para subir assets y
actualizar `gh-pages`. Cada RPM nuevo se firma y verifica; también se firman y verifican
`repomd.xml` y `catalog.json`. Los clientes siguen usando `gpgcheck=1` y `repo_gpgcheck=1`.

Para preparar un run sin crear Releases ni publicar Pages, ejecuta `repo-full.yml` con
`dry-run=true`. Para renovar a la vez el stack propio, selecciona `update-stack=true`; eso toma
los artifacts del último run exitoso de `build.yml`.
