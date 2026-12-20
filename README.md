# token-bar

Tokens consumidos **hoy** por OpenCode y por OpenAI (Codex) en la barra superior
de GNOME, con el detalle en el menú:

```
 OpenCode 174K │  OpenAI 184K
```

Los iconos son de Nerd Fonts y se dibujan con **Symbols Nerd Font**; el texto y
los valores usan la fuente del panel.

![Vista previa de token-bar](docs/preview.png)

La barra de arriba es una captura real de la extensión en GNOME Shell 51 (shell
headless, 1920 px); el menú es una recreación con los mismos datos. Los números
corresponden al uso real del equipo el 17 de diciembre de 2026.

El indicador va en la **caja derecha** del panel, junto al reloj y antes de los
iconos del sistema: la caja izquierda ya la ocupa monitor-bar y en 1920 px ambos
juntos comprimen las etiquetas.

## Qué muestra

| Lugar | Dato |
| --- | --- |
| Barra | Total de tokens de hoy por herramienta; una fuente sin datos queda en «—» |
| Menú (un clic) | Hoy, total acumulado, desglose de hoy (entrada, salida, razonamiento, caché), sesiones y coste si la fuente lo informa |
| Menú, al pie | Hora de la última lectura y «Actualizar ahora» |

## De dónde salen los datos

| Fuente | Hoy | Total |
| --- | --- | --- |
| OpenCode | `session_v2` de `~/.local/share/opencode/opencode.db`: sesiones con `time_updated` desde la medianoche local | Todas las filas de `session_v2` |
| OpenAI (Codex) | Eventos `token_count` de hoy en `~/.codex/sessions/**/rollout-*.jsonl` (`last_token_usage`), solo sesiones con `model_provider = openai` | `SUM(tokens_used)` de `threads` en `state_*.sqlite`, con `model_provider = openai` |

Sin daemon ni servicio: el shell ejecuta `extension/helper/token_stats.py` cada
5 segundos, en segundo plano y con un solo proceso a la vez. El ayudante usa
solo la biblioteca estándar de Python (`sqlite3`, `json`) y abre las bases en
modo solo lectura (`?mode=ro`), así que lee también lo que OpenCode todavía no
volcó del WAL sin escribir en su base.

### Cómo se cuentan los tokens

- **OpenCode**: `total = entrada + salida + razonamiento + caché (lectura y
  escritura)`. El coste sale de la columna `cost` de `session_v2` (USD).
- **OpenAI (Codex)**: `total = total_tokens = entrada + salida`. La caché de
  entrada (`cached_input_tokens`) ya está dentro de la entrada y el razonamiento
  (`reasoning_output_tokens`) dentro de la salida; por eso el menú los muestra
  como «Caché (de entrada)» y «Razonamiento (de salida)» y no se suman dos
  veces. Codex no guarda coste local.
- **Sesiones**: en OpenCode son filas de `session_v2` activas hoy; en OpenAI son
  hilos de `threads` actualizados hoy.
- **Coste de hoy**: solo aparece si es mayor que cero; OpenCode redondea a dos
  decimales y muestra `US$ <0.01` para importes más chicos.

### Limitaciones conocidas

- OpenCode no guarda tokens por día por mensaje: el total de cada sesión se
  atribuye al día de su última actividad (`time_updated`). Una sesión que cruza
  la medianoche suma completa al día en que terminó.
- En Codex solo se recorren los rollouts cuyo `mtime` cambió desde la medianoche
  local; un archivo solo puede tener eventos de hoy si se escribió hoy. Después
  se filtra por la marca de tiempo de cada evento.
- El contador de OpenCode incluye todas las sesiones de OpenCode, sin importar
  el proveedor del modelo. El de OpenAI cuenta solo las sesiones de Codex con
  proveedor `openai`.
- Los caminos respetan `XDG_DATA_HOME` y `CODEX_HOME` si están definidos; si no,
  usan `~/.local/share/opencode` y `~/.codex`.

Si una fuente falla (no existe la base, cambió el esquema, falta el ayudante),
la otra sigue funcionando: la barra muestra «—» para la caída y el menú explica
el error.

## Por qué una extensión

La barra superior se dibuja dentro del proceso `gnome-shell`. No hay clave de
`gsettings` ni método de D-Bus para agregar un indicador: la única vía es código
cargado en el shell.

## Instalación

```bash
./install.sh
```

Deja la extensión enlazada en
`~/.local/share/gnome-shell/extensions/token-bar@hexarevenant.github.io` y la
habilita. GNOME lee ese directorio al iniciar la sesión, así que la barra
aparece al **cerrar y volver a entrar**. En Wayland no se puede reiniciar el
shell en caliente.

Para deshabilitarla: `gnome-extensions disable token-bar@hexarevenant.github.io`.
Requiere `python3` (presente en Ubuntu) y, para los iconos, «Symbols Nerd Font»
(instalada con Nerd Fonts).

## Uso manual del ayudante

```bash
python3 extension/helper/token_stats.py --pretty
python3 extension/helper/token_stats.py --pretty --now 1797769132123
```

`--now` fija el instante en milisegundos epoch, útil para comprobar cómo se
calcula «hoy» con datos de otro día.

## Estructura

```
extension/
  metadata.json          uuid, nombre y versiones de GNOME (45 a 51)
  extension.js           activa el indicador, el temporizador y el ayudante
  stylesheet.css         barra y menú
  helper/token_stats.py  lectura de OpenCode y de Codex -> JSON
  lib/format.js          formato de números, coste, hora y filas del menú
  lib/indicator.js       botón de la barra y menú desplegable
install.sh               enlace simbólico + habilitación
test/
  token_stats_test.py    ayudante con bases sintéticas (unittest)
  format.test.js         formato y menú (gjs -m)
  stylesheet.test.js     sintaxis del CSS y clases usadas (gjs -m)
  carga.sh               carga real en un gnome-shell --headless aparte
docs/
  preview.png            vista previa: barra real + menú
  preview-bar.png        captura de la barra (1920 x 32)
```

## Tests

```bash
python3 test/token_stats_test.py
gjs -m test/format.test.js
gjs -m test/stylesheet.test.js
./test/carga.sh          # requiere ./install.sh previo
```

`test/carga.sh` levanta un `gnome-shell --headless` en su propio bus D-Bus, sin
tocar la sesión abierta, habilita la extensión y revisa el log del shell en
busca de `JS ERROR`. `ACTIVE` es lo esperado. Además, con
`TOKEN_BAR_TEST_MENU=1`, la extensión dibuja la barra y el menú reales y deja en
el log las filas creadas (`token-bar-bar`, `token-bar-menu`), que el script
comprueba.
