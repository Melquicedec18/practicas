---
title: "Guía de personalización · Web Monitor de sensores"
subtitle: "4 de noviembre de 2026"
lang: es-MX
---

## Resumen

La web está publicada en [esp32-sensores-498ad.web.app](https://esp32-sensores-498ad.web.app). Lee en tiempo real las lecturas que la Raspberry Pi sube a Cloud Firestore y nunca escribe ni borra datos.

- **Código fuente:** `C:\Users\Melqu\Codex\Multi-ia\proyectos\sensores-dashboard` (copia en `Practicas\web-sensores-dashboard`)
- **Tecnología:** React 19 + Vite 8; Firebase Hosting para publicar.
- **Regla de oro:** todo cambio sigue tres pasos: editar el archivo → `npm run build` → `firebase deploy --only hosting`. Si no se publica, el cambio solo se ve en la vista local (`npm run dev`, http://127.0.0.1:5173).

Esta guía cubre solo lo que el cliente puede querer cambiar. Cada sección indica el archivo exacto y qué línea tocar.

## Logo de la marca y logos institucionales

El logo de ARTS ocupa el lugar del texto «nodo.» arriba del menú lateral. Se cambia en un solo archivo, `src/config/laboratorio.js`; las imágenes van en `public/logos/`.

| Campo en `laboratorio.js` | Qué controla | Valor actual |
| --- | --- | --- |
| `logoMarca.archivo` | Imagen arriba del menú lateral. Con `''` vuelve el texto «nodo.» | `/logos/arts.png` |
| `logoMarca.nombre` | Texto alternativo del logo | `ARTS` |
| `logoMarca.alto` | Altura del logo en píxeles (útil hasta ~70) | `58` |
| `mostrarFranja` | Franja azul con logos al final de cada página | `false` (apagada) |
| `titulo` / `subtitulo` | Textos de la franja | Grupo de Investigación Avanzada… / Laboratorio ARTS · CICESE |
| `colorFranja` | Color de fondo de la franja (#hex) | `#1f4f8c` |
| `logos` | Logos de la franja, de izquierda a derecha | CICESE, Grupo ARTS |

**Cambiar el logo de la marca:** copiar la imagen nueva a `public/logos/` y escribir su ruta en `logoMarca.archivo`, por ejemplo `'/logos/nuevo.png'`. Formato recomendado: PNG con fondo transparente y logo claro, porque el menú es verde oscuro.

**Activar la franja institucional:** poner `mostrarFranja: true`. Ya está preparada con CICESE y ARTS. Cada logo de la lista lleva `archivo`, `nombre`, `alto` (en móvil se reduce al 62 %) y `enlace` (`''` = no clicable). Para agregar uno: copiar la imagen a `public/logos/` y añadir una línea como `{ archivo: '/logos/uabc.png', nombre: 'UABC', alto: 60, enlace: '' },`. Para quitarlo: borrar su línea.

## Nombre, colores y textos de la interfaz

El nombre de la pestaña, los colores y los textos visibles están en cuatro archivos. Para un texto que no aparece en la tabla, se busca la frase exacta en `src/App.jsx` (Ctrl+F) y se cambia solo lo que está entre comillas o entre etiquetas.

| Qué cambiar | Archivo | Dónde |
| --- | --- | --- |
| Título de la pestaña del navegador | `index.html` | `<title>Nodo · Monitor de sensores</title>` |
| Descripción para buscadores | `index.html` | `<meta name="description" content="…">` |
| Color de la barra del navegador en móvil | `index.html` | `<meta name="theme-color" content="#153c35">` |
| Ícono de la pestaña | `public/favicon.svg` | Reemplazar el archivo (mismo nombre) |
| Logo de arriba del menú (hoy ARTS) | `src/config/laboratorio.js` | Campo `logoMarca` (ver sección anterior) |
| «Estación de sensores» y «ESP32 · Raspberry Pi» | `src/App.jsx` | Función `Sidebar`, bloque `workspace` |
| Títulos de cada página («Todo empieza con una lectura», etc.) | `src/App.jsx` | Funciones `Dashboard`, `History`, `Graphs`, `Settings`, dentro de `<h1>` |
| Texto del pie de página | `src/App.jsx` | Etiqueta `<footer className="main-footer">` |
| Nombres de los sensores en tarjetas y gráficas | `src/lib/data.js` | Objeto `METRICS`, campos `label` y `short` |
| Color de cada sensor en gráficas | `src/lib/data.js` | Objeto `METRICS`, campo `color` |
| Colores generales del tema | `src/styles.css` | Primera regla `:root{…}` |
| Tipografías | `src/styles.css` | Línea 1 (`@import` de Google Fonts) y `font-family` |

Variables de color principales en `:root` de `styles.css`:

- `--sidebar`: fondo del menú lateral (`#183a31`).
- `--green`: color de acento de botones y estados (`#25816b`).
- `--background`: fondo de la página (`#f5f7f5`).
- `--panel`: fondo de las tarjetas (`#fff`).
- `--text` y `--heading`: color del texto normal y de los títulos.

El tema oscuro tiene sus propios valores en el mismo archivo, en las reglas que empiezan con `[data-theme=dark]`. Si se cambia un color del tema claro, conviene revisar también su equivalente oscuro.

## Conexión a Firebase (apuntar a otro proyecto)

Para que la web lea los datos del cliente hay que cambiar dos archivos: `src/lib/firebase.js` (de dónde lee) y `.firebaserc` (a dónde se publica).

**1. `src/lib/firebase.js`.** Reemplazar el objeto `firebaseConfig` completo por el del proyecto del cliente. Se obtiene en Firebase Console → ⚙ Configuración del proyecto → General → *Tus apps* → app web → *Configuración del SDK* (opción «Config»).

| Dato | Valor actual |
| --- | --- |
| `projectId` | `esp32-sensores-498ad` |
| `authDomain` | `esp32-sensores-498ad.firebaseapp.com` |
| Colección (`COLLECTION`) | `lecturas_esp32` |

La constante `COLLECTION`, al final del mismo archivo, debe coincidir exactamente con `COLECCION_FIRESTORE` del receptor de la Raspberry (`receptor_sqlite.py`). Si no coinciden, la web se conecta pero muestra «Todavía no hay lecturas».

La `apiKey` de la configuración web es pública por diseño; quien protege los datos son las reglas de Firestore. **Nunca** se pone en la web el archivo de cuenta de servicio (`serial22.json`); ese solo vive en la Raspberry.

**2. `.firebaserc`.** Cambiar `esp32-sensores-498ad` por el ID del proyecto del cliente. Ese es el destino de `firebase deploy`, y la dirección pública pasa a ser `https://<id-del-proyecto>.web.app`.

**3. Reglas de Firestore del proyecto nuevo.** La web solo necesita permiso de lectura sobre la colección. Ejemplo mínimo (Firestore → Reglas):

```
rules_version = '2';
service cloud.firestore {
  match /databases/{database}/documents {
    match /lecturas_esp32/{doc} {
      allow read: if true;
      allow write: if false;
    }
  }
}
```

`allow read: if true` deja las lecturas visibles para cualquiera que tenga el link. Si los datos son privados, hay que agregar inicio de sesión a la web; eso no está incluido actualmente.

## Valores predeterminados y ajustes

Los valores de fábrica están en `src/lib/data.js`, en el objeto `DEFAULT_PREFERENCES`. Cada visitante puede cambiarlos desde la página **Ajustes**, pero esos cambios se guardan solo en su navegador. Para cambiarlos para todos, se edita este objeto.

| Campo | Qué controla | Valor actual |
| --- | --- | --- |
| `temperatureUnit` | Unidad de temperatura (`'C'` o `'F'`) | `'C'` |
| `timeZone` | Zona horaria de fechas y horas | `'America/Tijuana'` |
| `theme` | Tema inicial (`'light'` o `'dark'`) | `'light'` |
| `realtime` | Recibir lecturas nuevas automáticamente | `true` |
| `staleMinutes` | Minutos que una lectura cuenta como «reciente» | `2` |
| `pageSize` | Registros por página del historial (25, 50 o 100) | `50` |
| `temperatureMin` / `temperatureMax` | Rango normal de temperatura, °C | `15` / `35` |
| `ambientMin` / `ambientMax` | Rango normal de humedad ambiental, % | `25` / `80` |
| `soilMin` | Humedad del suelo mínima, % | `30` |
| `aliases` | Nombres amigables por MAC, por ejemplo `{ '12:34:56:78:9A:BC': 'Invernadero 1' }` | `{}` |

- **`staleMinutes`** debe ser mayor que el intervalo de envío del ESP32 (hoy 1 s). Si el cliente envía cada 10 min, conviene subirlo a 15 o más; si no, la estación aparecerá como «Sin actividad reciente» entre lecturas.
- **Zonas horarias del selector:** la lista (Tijuana, Ciudad de México, Hermosillo, UTC) está en `src/App.jsx`, función `Settings`, en las etiquetas `<option value="America/…">`. Se agrega una con el nombre IANA, por ejemplo `America/Bogota`.
- **Límites de consulta:** el tablero trae las últimas 250 lecturas por consulta (`limit(250)` en `src/hooks/useReadings.js`), y las gráficas comparan hasta 4 nodos (`slice(0, 4)` en `src/components/Chart.jsx`). Subir esos números hace la carga más lenta y aumenta las lecturas facturadas por Firestore.

**Promedio en las tarjetas.** Debajo del valor de temperatura y de cada humedad aparece en pequeño el promedio, por ejemplo «Promedio 28.2 °C · 250 lecturas». Se calcula con las lecturas del nodo mostrado en la vista actual, así que cambia con «Últimas / 24 h / 7 días» y con el selector de nodo. El cálculo está en `averageMetric` (`src/lib/data.js`); el texto y su formato, en la función `MetricCard` de `src/App.jsx` (línea `metric-average`); el tamaño y color de la letra, en la regla `.metric-average` al final de `src/styles.css`.

## Datos que la web espera en Firestore

Cada documento de la colección `lecturas_esp32` es una lectura. La web reconoce estos campos (los escribe `receptor_sqlite.py`); si falta uno, muestra «—» en su lugar sin fallar.

| Campo | Tipo | Se muestra como |
| --- | --- | --- |
| `mac` | texto `AA:BB:CC:DD:EE:FF` | Identificador del nodo; agrupa las lecturas por estación |
| `temperatura` | número, °C | Tarjeta y gráfica de temperatura |
| `humedad_ambiente` | número, % | Tarjeta y gráfica de humedad ambiental |
| `humedad_suelo` | número, % | Tarjeta y gráfica de humedad del suelo |
| `secuencia` | número | Columna «Secuencia» |
| `nivel` | número | Detalle de la lectura |
| `tiempo_us` | número, µs desde el arranque | Detalle (se muestra en segundos) |
| `recibido_en` | fecha | Fecha de recepción en la Raspberry (fecha principal) |
| `timestamp` | fecha del servidor | Fecha de subida a Firestore (respaldo para registros antiguos) |
| `distancias`, `imu` | lista de bytes | Detalle, como bytes crudos sin unidades |

**Si el cliente cambia un sensor** (por ejemplo, presión en lugar de humedad del suelo), hay que tocar tres lugares:

1. Firmware y receptor: el nuevo campo debe llegar a Firestore con un nombre fijo (ver la guía del código serial).
2. `src/lib/data.js`: en `METRICS`, renombrar la clave y cambiar `label`, `short`, `color` y `unit`; en `normalizeReading`, leer el campo nuevo (`presion: number(raw.presion)`); en `readingAlerts`, ajustar o quitar su umbral.
3. `src/App.jsx`: en `MetricCard`, el objeto `icons` asigna un ícono por clave; en `ReadingsTable`, las columnas de la tabla se escriben a mano.

Agregar un cuarto sensor sigue los mismos pasos; la cuadrícula de tarjetas se adapta sola, pero la tabla y la exportación CSV (`toCsv` en `data.js`) necesitan su columna.

## Cómo publicar los cambios

La configuración de Hosting ya está en el proyecto (`firebase.json` publica la carpeta `dist`; `.firebaserc` apunta a `esp32-sensores-498ad`). En una terminal (PowerShell) dentro de la carpeta del proyecto:

**Solo la primera vez en esa computadora** (requiere Node.js 20 o más reciente):

```
npm install -g firebase-tools
firebase login
npm install
```

**Cada vez que se cambie algo:**

1. `npm run dev` → revisar el cambio en http://127.0.0.1:5173 (opcional; Ctrl+C para cerrar).
2. `npm test` → deben pasar todas las pruebas (hoy 23).
3. `npm run build` → genera la carpeta `dist`.
4. `firebase deploy --only hosting` → al terminar muestra `Hosting URL: https://esp32-sensores-498ad.web.app`.
5. Abrir la dirección y recargar con Ctrl+F5 para no ver la versión guardada en caché.

Si algo sale mal, Firebase Console → Hosting muestra el historial de versiones y permite volver a la anterior con «Revertir».

## Qué no tocar

Estos archivos hacen funcionar la web y no tienen nada que personalizar. Cambiarlos sin conocer el código suele romper la carga de datos.

- `src/hooks/useReadings.js`: consultas a Firestore, tiempo real y paginación del historial (salvo el `limit(250)` ya mencionado).
- `src/main.jsx`, `vite.config.js`, `package.json`, `package-lock.json`: arranque y compilación.
- Funciones de `src/lib/data.js` fuera de `DEFAULT_PREFERENCES` y `METRICS` (`asDate`, `mergeReadings`, `dayBoundary`, etc.): fechas, unión de consultas y filtros.
- `test/data.test.js`: pruebas automáticas. Si se cambia un sensor, puede ser necesario ajustarlas.
- Las carpetas `dist/`, `node_modules/` y `.local/`: se generan solas; nunca se editan a mano.
