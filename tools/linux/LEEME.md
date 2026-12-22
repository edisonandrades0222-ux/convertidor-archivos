LibreDWG 0.14 (dwg2dxf y dxf2dwg) compilado para Linux x86-64, enlazado estáticamente.

- Licencia: GPLv3 o posterior (ver COPYING).
- Código fuente: https://github.com/LibreDWG/libredwg/releases/tag/0.14
- Cambios aplicados: `cambios_libredwg.patch` (un bloque ilegible ya no descarta el resto del plano).
- Compilación: `./configure --disable-bindings --disable-python --disable-shared --enable-release && make LDFLAGS=-all-static`
