# token-bar — cuota de OpenCode (Console/Go) y OpenAI

Cuota **restante** de OpenCode (cuenta Console o Go) y de OpenAI (Codex) en la
barra superior de GNOME, con el detalle de cada ventana en el menú:

```
 OpenCode H 46% · S 58% · M 79% │  OpenAI S 96%
```

Cada ventana lleva delante su etiqueta corta: **H** = últimas 5 horas, **S** =
semanal, **M** = mensual (OpenAI usa la etiqueta según la duración de su
ventana: H, D, S, M…). Los iconos son los logos oficiales de OpenCode y de
OpenAI en PNG blanco (`extension/icons/`); el texto y los valores usan la
fuente del panel.

![Vista previa de token-bar](docs/preview.png)

La barra de arriba es una captura real de la extensión en GNOME Shell 51 (shell
headless, 1920 px); el menú es una recreación con los mismos datos.

El indicador va en la **caja derecha** del panel, junto al reloj y antes de los
iconos del sistema: la caja izquierda ya la ocupa monitor-bar y en 1920 px ambos
juntos comprimen las etiquetas.

## Qué muestra

| Lugar | Dato |
| --- | --- |
| Barra | Cada ventana con su etiqueta corta y su porcentaje **restante**; una fuente sin datos queda en «—» |
| Color de cada valor | Normal (≥30%), aviso en amarillo (<30%) y peligro en rojo (<10%), ventana por ventana |
| Menú (un clic) | Por proveedor, su logo y cabecera; por cada ventana, una barra de progreso con el % restante coloreada (verde ≥30%, amarillo <30%, rojo <10%), la etiqueta, el % y una línea con el reinicio o el estado; en OpenAI también créditos, reinicios de cuota y si el límite está alcanzado |
| Menú, al pie | Hora de la última lectura, «Actualizar ahora» y «Configurar credenciales…» |

El menú enseña por proveedor su logo y, por cada ventana, una barra de progreso
con el % restante coloreada según el nivel (verde ≥30%, amarillo <30%, rojo
<10%), la etiqueta, el % y una línea con el reinicio o el estado; además, en
OpenAI, los créditos y reinicios de cuota, y al pie «Configurar credenciales…»
y «Actualizar ahora».

El porcentaje es siempre **lo que queda** (no lo consumido). En la barra,
OpenCode muestra sus tres ventanas —`H` (últimas 5 horas), `S` (semanal) y
`M` (mensual)— separadas por `·`; OpenAI muestra las ventanas que publique la
API con la etiqueta que corresponde a su duración (`H`, `D`, `S`, `M`, `2H`…).

## De dónde salen los datos

| Proveedor | Endpoint oficial | Credencial que usa el ayudante |
| --- | --- | --- |
| OpenCode (Console/Go) | `GET https://opencode.ai/inference/go/v1/usage` | Terminal `opencode-ai` 1.x verificado: solo la entrada guardada `opencode-go` de `auth.json`. Generación no verificable: esa clave Go si existe; si no, compatibilidad con `opencode.db`. Terminal `opencode-ai` 2.x verificado o compatibilidad con DB: fila seleccionada de Console (`opencode`) en `opencode.db` o, solo si no hay ninguna, fila Go (`opencode-go`) elegible, leída en modo solo lectura |
| OpenAI (Codex) | `GET https://chatgpt.com/backend-api/wham/usage` | `openai` (oauth) en `auth.json` de opencode o `tokens.access_token` / `tokens.account_id` de `~/.codex/auth.json` |

Sin daemon ni servicio: el shell ejecuta `extension/helper/quota_stats.py` cada
**5 minutos** (como opencode-monitor), en segundo plano y con un solo proceso a
la vez. Abrir el menú no consulta las APIs; «Actualizar ahora» fuerza una
lectura nueva. El ayudante usa solo la biblioteca estándar de Python.

Las credenciales se leen dentro del proceso del ayudante únicamente para armar
la cabecera `Authorization` (y `ChatGPT-Account-Id` en OpenAI) hacia el endpoint
oficial; **nunca se imprimen ni aparecen en errores o en el JSON**. Las
credenciales manuales de OpenAI solo se guardan en `credentials.json` con
permisos `0600`. Los errores de la API se reducen a `HTTP <código>` o mensajes
fijos, sin cuerpo ni cabeceras.

### Credenciales

**OpenCode** usa únicamente las credenciales nativas guardadas por opencode;
no usa la variable `TOKEN_BAR_OPENCODE_GO_KEY` ni la antigua clave manual
`opencodeGoKey` de `~/.config/token-bar/credentials.json` (si siguen guardadas,
se ignoran y no se borran). La ruta de datos por defecto es
`$XDG_DATA_HOME/opencode` (si `XDG_DATA_HOME` no está definida,
`~/.local/share/opencode`). Hay dos almacenes:

- **OpenCode terminal V1 (`opencode-ai` 1.x)**: si el ejecutable `opencode` que
  resuelve el `PATH` actual pertenece a un paquete `opencode-ai` 1.x verificable
  por el `package.json` de la raíz del paquete (metadatos leídos en modo solo
  lectura junto al lanzador resuelto, sin ejecutar `opencode`), se lee
  únicamente la entrada `opencode-go` de `auth.json`
  (`$XDG_DATA_HOME/opencode/auth.json`). No se consulta `opencode.db` aunque
  coexista (por ejemplo, de Rune/V2), ni se recurre a la entrada Zen
  (`opencode`) de `auth.json`, a la DB o a credenciales manuales si
  `opencode-go` falta o no es una clave API utilizable.
- **Generación no verificable**: si el manifiesto no existe, es inválido o el
  lanzador no es un paquete `opencode-ai` 1.x/2.x verificable, no se adivina el
  cliente. Si hay una clave `opencode-go` utilizable en `auth.json`, se conserva
  esa credencial terminal sin consultar `opencode.db`; si no la hay, solo se
  consultan filas `opencode-go` elegibles de `opencode.db`, nunca la cuenta
  Console (`opencode`).
- **Almacenamiento nativo moderno (`opencode.db`)**: se lee
  `$XDG_DATA_HOME/opencode/opencode.db` en modo solo lectura. Con un paquete
  terminal `opencode-ai` 2.x verificado la DB es autoritativa, prefiere la
  cuenta Console (`opencode`) y puede prevalecer sobre una clave Go guardada;
  con generación no verificable sin clave Go guardada solo se consultan filas
  `opencode-go` elegibles (nunca `opencode`):

1. Si `opencode.db` existe y tiene la tabla `credential`, esa base es la fuente
   autoritativa. Solo con terminal V2 verificado, si hay alguna fila elegible de
   la cuenta Console (`integration_id = 'opencode'`, `active = 1` o migrada con
   `active` nulo), se
   elige la de mayor prioridad con el orden nativo `active DESC`,
   `time_created DESC`, `id DESC`, y se usa solo si es una clave API (`type` `api` o
   `key`). Si la credencial seleccionada es OAuth, de otro tipo o no tiene una
   clave utilizable, la cuota queda sin resolver: no se elige otra fila, no se
   recurre a `opencode-go` ni a `auth.json`, y el menú muestra el motivo.
2. Solo si no existe ninguna fila Console elegible, se usa una fila elegible
   de `integration_id = 'opencode-go'` (`active = 1` o migrada con `active`
   nulo) con el mismo orden nativo. Si solo hay filas Go inactivas o no hay una
   credencial Go usable, no se recurre a `auth.json`.
3. Solo si `opencode.db` no existe o se comprobó que es una base anterior sin
   tabla `credential`, se usa la entrada `opencode-go` de `auth.json`
   (importación legada; la entrada `opencode` no se lee como respaldo).

Si no se puede leer `opencode.db` o SQLite falla, la credencial queda sin
resolver y no se usa `auth.json` como respaldo. La clave de OpenCode solo se
envía al endpoint oficial inicial y no se reenvía al seguir una redirección.

**OpenAI (Codex)** busca su credencial en este orden:

1. Variables de entorno: `TOKEN_BAR_OPENAI_ACCESS_TOKEN` y `TOKEN_BAR_OPENAI_ACCOUNT_ID`.
2. Credenciales manuales de OpenAI en `~/.config/token-bar/credentials.json`
   (permisos `0600`; ruta configurable con `TOKEN_BAR_CREDENTIALS`). Es un objeto
   JSON con los campos opcionales `openaiAccessToken` y `openaiAccountId`; un
   campo vacío o ausente se ignora.
3. Credenciales guardadas por opencode (`auth.json`) o Codex (`~/.codex/auth.json`).

Para OpenAI puedes pegar un token o iniciar sesión desde las preferencias;
OpenCode (Console o Go) requiere las credenciales guardadas por opencode.

### Configurar desde la extensión

En el menú de la barra, elige «Configurar credenciales…» (o ejecuta
`gnome-extensions prefs token-bar@hexarevenant.github.io`). OpenCode (Console
o Go) no tiene campo manual allí: usa las credenciales guardadas por opencode.
En la ventana de preferencias puedes:

- Pegar un token de acceso de OpenAI y, si hace falta, su ID de cuenta.
- Pulsar «Iniciar sesión en OpenAI (ChatGPT)…» para ejecutar `codex login`: abre
  la página de OpenAI en el navegador y guarda la sesión (requiere el CLI
  `codex` instalado).
- Guardar los cambios o borrar las credenciales manuales de OpenAI.

Tras guardar o completar el inicio de sesión, pulsa «Actualizar ahora» en el
menú de la barra para consultar la cuota con las credenciales nuevas.

### Cómo se calcula la cuota restante

- **OpenCode (Console/Go)**: la API devuelve `usage.rolling`, `usage.weekly` y
  `usage.monthly` con `percent` consumido, `status` y `resetsAt`. Restante =
  `100 − percent`, acotado a `0..100`. La barra muestra las tres ventanas:
  `H` (rolling), `S` (weekly) y `M` (monthly).
- **OpenAI (Codex)**: `rate_limit.primary_window` y `secondary_window` traen
  `used_percent`, `limit_window_seconds` y `reset_at` (segundos epoch). Restante
  = `100 − used_percent`. El nombre de la ventana sale de su duración: `5 h` →
  «Sesión (5 h)», `7 días` → «Semanal», `30 días` → «Mensual», etc.
- **Créditos y reinicios** (OpenAI): `credits.balance` / `credits.unlimited` y
  `rate_limit_reset_credits` (`available_count`, `applicable_available_count`).
- **Rutas**: respeta `XDG_DATA_HOME` (por defecto `~/.local/share`) para
  `opencode/auth.json` y `opencode/opencode.db`, `XDG_CONFIG_HOME` (por defecto
  `~/.config`) para `token-bar/credentials.json` y `CODEX_HOME` (por defecto
  `~/.codex`).

### Errores y límites

- Si la API rechaza la credencial (por ejemplo HTTP 401), no hay credencial,
  la credencial activa de OpenCode Console no es una clave API compatible o la
  respuesta no trae ventanas, ese proveedor queda en «—» en la barra y el menú
  muestra el motivo; el otro sigue funcionando. Un token OAuth de OpenCode
  Console no se envía a la API de cuota.
- La extensión no renueva tokens OAuth por sí sola: si un acceso vence o se
  revoca, el proveedor queda en «—» hasta que se actualice la credencial (un
  token manual nuevo de OpenAI o una sesión renovada de opencode o Codex).
- Los porcentajes se redondean al entero más cercano para mostrar.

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
habilita. El uuid conserva el nombre `token-bar` para no romper instalaciones
previas; la aplicación Extensiones la muestra como «Cuota de IA». GNOME lee ese
directorio al iniciar la sesión, así que la barra aparece al **cerrar y volver a
entrar**. En Wayland no se puede reiniciar el shell en caliente.

Para deshabilitarla: `gnome-extensions disable token-bar@hexarevenant.github.io`.
Requiere `python3` (presente en Ubuntu). Los iconos viajan dentro de la
extensión (`extension/icons/opencode.png` y `openai.png`).

## Uso manual del ayudante

```bash
python3 extension/helper/quota_stats.py --pretty
```

Imprime el mismo JSON que consume la extensión, sin credenciales. Sirve para ver
si las APIs responden y qué ventanas devuelven.

## Estructura

```
extension/
  metadata.json            uuid, nombre y versiones de GNOME (45 a 51)
  extension.js             activa el indicador, el temporizador y el ayudante
  prefs.js                 preferencias: credenciales manuales de OpenAI y login con Codex
  stylesheet.css           barra, niveles de color y menú
  helper/quota_stats.py    credenciales + APIs de uso -> JSON de cuota
  lib/format.js            formato de porcentajes, ventanas, reinicios y menú
  lib/indicator.js         botón de la barra y menú desplegable
  icons/                   logos oficiales en PNG blanco (opencode, openai)
install.sh                 enlace simbólico + habilitación
test/
  quota_stats_test.py      ayudante con fixtures y fetch inyectado (unittest)
  format.test.js           formato y menú (gjs -m)
  stylesheet.test.js       sintaxis del CSS y clases usadas (gjs -m)
  carga.sh                 prueba del primer clic en GNOME Shell aislado
  popup-probe.js           puntero virtual y comprobaciones del menú
  fixtures/quota.json      cuotas ficticias para la prueba de clic
docs/
  preview.png              vista previa: barra real + menú
  preview-bar.png          captura de la barra (1920 x 32)
```

## Tests

```bash
python3 test/quota_stats_test.py
gjs -m test/format.test.js
gjs -m test/stylesheet.test.js
./test/carga.sh          # GNOME Shell 51; no requiere instalar la extensión
```

`test/carga.sh` inicia GNOME Shell en una sesión aislada, con cuotas ficticias y
sin usar tus credenciales. Un puntero virtual hace clic en el indicador. La prueba
comprueba que el menú sea visible desde el primer clic, muestre los porcentajes,
las barras y las acciones, y vuelva a abrirse después de cerrarlo.

Para diagnosticar el contenido por separado, `TOKEN_BAR_TEST_MENU=1` registra
las filas de la barra y el menú (`token-bar-bar`, `token-bar-menu`). La prueba
de clic desactiva esta opción porque preparar el menú antes de pulsar el indicador
ocultaría los fallos de apertura.
