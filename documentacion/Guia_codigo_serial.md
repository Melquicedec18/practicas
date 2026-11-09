---
title: "Guía del código serial · ESP32 y Raspberry Pi"
subtitle: "4 de noviembre de 2026"
lang: es-MX
---

## Resumen

El sistema son dos programas. El ESP32 empaqueta las lecturas y las envía por cable USB; la Raspberry Pi las recibe, las guarda en SQLite y las sube a Firestore, de donde las lee la web.

1. **ESP32** — `C:\Users\Melqu\Serial1\main\main.c` (ESP-IDF, placa `esp32`; copia en `Practicas\firmware-esp32-Serial1`). Arma un paquete de 97 bytes cada segundo y lo envía por UART0 a 115200 baudios. **Hoy los valores son simulados** (números aleatorios).
2. **Raspberry Pi** — `receptor_sqlite.py` (copia en `Practicas\receptor-raspberry`). Lee el puerto serie, valida cada trama, la guarda primero en SQLite y luego la sube por lotes a la colección `lecturas_esp32` de Firestore. Si no hay internet, conserva las lecturas pendientes y reintenta.
3. **Web** — lee esa colección (ver la *Guía de personalización · Web Monitor de sensores*).

Para conectar un sistema real, lo mínimo es cambiar las lecturas simuladas del ESP32 por las de sus sensores y configurar, en la Raspberry, el puerto serie y la credencial de Firebase.

## Conectar el sistema del cliente (pasos obligatorios)

Estos son los pasos mínimos para que el sistema lea los sensores reales del cliente, en orden. Cada uno se detalla en su sección.

**En el ESP32 (`main/main.c`):**

- [ ] Reemplazar los valores simulados de `temperatura`, `hum_ambiental`, `hum_suelo` y `nivel` por la lectura de sus sensores, dentro de `tx_uart_task`.
- [ ] Reemplazar la MAC fija `12:34:56:78:9A:BC` por la MAC real del chip, para distinguir varias estaciones.
- [ ] Ajustar el intervalo de envío (`vTaskDelay(pdMS_TO_TICKS(1000))`) a lo que necesite el cliente.
- [ ] Cambiar el puerto COM de grabación en `.vscode/settings.json` (`"idf.port": "COM13"`) y grabar el firmware (Build → Flash).

**En la Raspberry Pi (`receptor_sqlite.py`, bloque 1):**

- [ ] Poner en `PUERTO` el puerto donde aparece el ESP32 (hoy `/dev/ttyUSB0`).
- [ ] Descargar la clave de cuenta de servicio del proyecto Firebase del cliente y guardarla junto al script como `serial22.json` (o cambiar `CRED_PATH`).
- [ ] Confirmar que `COLECCION_FIRESTORE` es la misma colección que lee la web.
- [ ] Instalar dependencias y dejar el receptor corriendo como servicio.

**En la web:** apuntar `src/lib/firebase.js` y `.firebaserc` al proyecto del cliente y volver a publicar.

## Valores que deben coincidir

Si uno de estos valores cambia en un lado y no en el otro, los datos dejan de llegar sin un error evidente. Siempre se cambian en pareja.

| Valor | ESP32 (`main.c`) | Raspberry (`receptor_sqlite.py`) | Web | Valor actual |
| --- | --- | --- | --- | --- |
| Velocidad serial | `UART_BAUD_RATE` | `BAUD_RATE` | — | 115200 |
| Byte de inicio de trama | `PKT_START_BYTE` | `PKT_START` | — | 0x7E |
| Byte de fin de trama | `PKT_END_BYTE` | `PKT_END` | — | 0x7F |
| Byte de escape | `PKT_ESC_BYTE` | `PKT_ESC` | — | 0x7D |
| Máscara XOR del escape | `PKT_XOR_BYTE` | `PKT_XOR` | — | 0x20 |
| Estructura del paquete | `PaqueteSensores_t` | `FORMATO_PAQUETE` | — | 97 bytes, `<6sBQI32s34sfff` |
| Colección de Firestore | — | `COLECCION_FIRESTORE` | `COLLECTION` en `src/lib/firebase.js` | `lecturas_esp32` |
| Proyecto de Firebase | — | El de la clave `serial22.json` | `projectId` en `src/lib/firebase.js` | `esp32-sensores-498ad` |
| Nombres de campos | — | Claves del diccionario en `parse_packet` | `normalizeReading` en `src/lib/data.js` | `temperatura`, `humedad_ambiente`, `humedad_suelo`, … |

## Firmware del ESP32 (`main/main.c`)

Todo lo que el cliente debe adaptar está en la función `tx_uart_task` y en las constantes del inicio del archivo. El resto (codificación de tramas, configuración del UART) puede quedarse igual.

### 1. Lecturas reales de los sensores (obligatorio)

Dentro del `while (1)` de `tx_uart_task`, estas líneas generan números aleatorios y se reemplazan por la lectura del sensor del cliente:

```c
// HOY (simulado):
paquete.nivel         = (esp_random() % 5) + 1;
paquete.temperatura   = float_rand_rango(20.0f, 35.0f);
paquete.hum_ambiental = float_rand_rango(30.0f, 65.0f);
paquete.hum_suelo     = float_rand_rango(40.0f, 85.0f);

// CLIENTE (ejemplo con funciones propias de sus sensores):
paquete.nivel         = leer_nivel();          // 0–255
paquete.temperatura   = leer_temperatura_c();  // float, °C
paquete.hum_ambiental = leer_humedad_aire();   // float, %
paquete.hum_suelo     = leer_humedad_suelo();  // float, %
```

- Las unidades deben ser **°C y %**: la web las muestra así y la conversión a °F la hace ella.
- La Raspberry descarta el paquete completo si algún `float` es `NaN` o infinito. Si un sensor falla, conviene enviar el último valor válido o no enviar ese ciclo.
- `distancias` (32 bytes) e `imu` (34 bytes) hoy se llenan con `0xAA` y `0xBB` de relleno (`memset`). Si el cliente no los usa, puede dejarlos en cero; la web los muestra como bytes crudos.
- La inicialización de cada sensor (I²C, ADC, etc.) va en `app_main`, antes de `xTaskCreate`.

### 2. Identificador del nodo (MAC)

Hoy todas las placas envían la misma MAC fija. Para que la web distinga varias estaciones, se reemplaza por la MAC real del chip:

```c
#include "esp_mac.h"   // al inicio del archivo

// en tx_uart_task, en lugar de: uint8_t mac[6] = {0x12, 0x34, ...};
uint8_t mac[6];
esp_read_mac(mac, ESP_MAC_WIFI_STA);
```

### 3. Constantes que se pueden cambiar

| Qué | Dónde | Valor actual | Nota |
| --- | --- | --- | --- |
| Intervalo de envío | `vTaskDelay(pdMS_TO_TICKS(1000))` | 1000 ms | En la web, `staleMinutes` debe ser mayor que este intervalo |
| Puerto UART | `UART_PORT_NUM` | `UART_NUM_0` (el del USB) | Cambiar implica cambiar también los pines |
| Velocidad | `UART_BAUD_RATE` | 115200 | Igual que `BAUD_RATE` en la Raspberry |
| Pines TX/RX | `uart_set_pin(...)` en `app_main` | Por defecto (TX=GPIO1, RX=GPIO3) | Solo si se usa UART1/UART2 con cable a los pines GPIO de la Raspberry |
| Pila de la tarea | `xTaskCreate(..., 4096, ...)` | 4096 bytes | Subirla si la lectura de sensores usa librerías pesadas |
| Puerto COM para grabar | `.vscode/settings.json` → `idf.port` | `COM13` | El de la computadora donde se graba |
| Chip | `sdkconfig` → `CONFIG_IDF_TARGET` | `esp32` | Otro modelo (ESP32-S3, C3) requiere `idf.py set-target` |

**UART0 y mensajes de arranque:** UART0 también transporta los mensajes de texto de ESP-IDF. El receptor ignora todo lo que está fuera de una trama, así que funciona; para una instalación final conviene apagarlos en `idf.py menuconfig` → Component config → Log output → Default log verbosity → *No output*.

## Formato del paquete

Cada lectura viaja como un paquete fijo de 97 bytes (little-endian, sin relleno gracias a `#pragma pack(1)`), envuelto en una trama `0x7E … 0x7F`. Cuando un byte del paquete vale 0x7E, 0x7F o 0x7D, se envía como `0x7D` seguido del byte XOR 0x20.

| Byte | Campo en C (`PaqueteSensores_t`) | Tipo | Formato Python | Campo en Firestore |
| --- | --- | --- | --- | --- |
| 0–5 | `direccion_nodo` | `uint8_t[6]` | `6s` | `mac` (texto `AA:BB:…`) |
| 6 | `nivel` | `uint8_t` | `B` | `nivel` |
| 7–14 | `etiqueta_tiempo` | `uint64_t`, µs desde el arranque | `Q` | `tiempo_us` |
| 15–18 | `num_secuencia` | `uint32_t` | `I` | `secuencia` |
| 19–50 | `distancias` | `uint8_t[32]` | `32s` | `distancias` (lista) |
| 51–84 | `imu` | `uint8_t[34]` | `34s` | `imu` (lista) |
| 85–88 | `temperatura` | `float` | `f` | `temperatura` |
| 89–92 | `hum_ambiental` | `float` | `f` | `humedad_ambiente` |
| 93–96 | `hum_suelo` | `float` | `f` | `humedad_suelo` |

La Raspberry agrega por su cuenta `id_lectura`, `recibido_en` (hora de recepción, UTC) y `timestamp` (hora del servidor de Firestore).

**Agregar, quitar o cambiar un campo** requiere tocar cuatro lugares a la vez:

1. **ESP32:** el `struct PaqueteSensores_t` y la asignación en `tx_uart_task`.
2. **Raspberry:** `FORMATO_PAQUETE` con la letra correspondiente, en el mismo orden (`B`=uint8, `H`=uint16, `I`=uint32, `Q`=uint64, `f`=float, `Ns`=N bytes). `TAMANO_PAQUETE` se recalcula solo.
3. **Raspberry:** en `parse_packet`, los índices `datos[...]` y el diccionario que se devuelve. Ojo: la validación `datos[6:9]` revisa que los tres `float` sean finitos; si cambian de posición, hay que mover ese rango.
4. **Web:** `normalizeReading` y `METRICS` en `src/lib/data.js` (ver la guía de la web).

El búfer de envío del ESP32 (`tx_buffer[256]`) alcanza para paquetes de hasta 127 bytes en el peor caso de escapes (2 × tamaño + 2). Si el paquete crece más, hay que agrandarlo. El protocolo no lleva CRC: agregar uno exige cambiar el firmware y `parse_packet` al mismo tiempo.

## Receptor de la Raspberry (`receptor_sqlite.py`)

Todo lo configurable está en el **Bloque 1** del archivo (líneas 34–72), marcado *MODIFICAR LOS AJUSTES EN ESTE BLOQUE*. Los bloques 2 a 8 no necesitan cambios para conectar un sistema nuevo.

### Lo que el cliente debe cambiar

| Constante | Qué es | Valor actual | Qué poner |
| --- | --- | --- | --- |
| `PUERTO` | Puerto serie del ESP32 | `/dev/ttyUSB0` | El que muestre `ls /dev/ttyUSB* /dev/ttyACM*`. Para que no cambie al reiniciar, mejor la ruta fija de `ls /dev/serial/by-id/` |
| `CRED_PATH` | Clave de cuenta de servicio de Firebase | `serial22.json` junto al script | La del proyecto del cliente: Firebase Console → ⚙ Configuración → Cuentas de servicio → *Generar nueva clave privada* |
| `COLECCION_FIRESTORE` | Colección destino | `lecturas_esp32` | La misma que `COLLECTION` en la web |
| `BAUD_RATE` | Velocidad serial | `115200` | La misma que `UART_BAUD_RATE` del ESP32 |

El archivo de clave da acceso de escritura a todo el proyecto Firebase: no se sube a la web, a GitHub ni se comparte por correo. Solo debe existir en la Raspberry.

### Ajustes opcionales

| Constante | Qué controla | Valor actual |
| --- | --- | --- |
| `TAMANO_LOTE` | Lecturas por envío a Firestore | 200 |
| `DIAS_RETENCION` | Días que se guardan en SQLite las lecturas ya subidas | 7 |
| `MAX_ALMACENAMIENTO_BYTES` | Espacio máximo para base de datos y logs | 100 MiB |
| `MIN_ESPACIO_LIBRE_BYTES` | Espacio que siempre se deja libre al sistema | 500 MiB |
| `RECONEXION_SERIAL_S` | Espera antes de reintentar si se desconecta el ESP32 | 3 s |
| `TIMEOUT_TRAMA_S` | Tiempo máximo para completar una trama | 3 s |
| `REINTENTO_INICIAL_S` / `REINTENTO_MAXIMO_S` | Espera entre reintentos sin internet (crece al doble) | 2 s / 60 s |
| `INTERVALO_LIMPIEZA_S` | Cada cuánto se borran lecturas viejas ya subidas | 1 h |
| `INTERVALO_ESTADO_S` | Cada cuánto se escribe el resumen en el log | 60 s |
| `DATOS_DIR`, `DB_PATH`, `LOG_PATH` | Dónde se guardan base y logs | carpeta `datos/` junto al script |

Las lecturas que todavía no se suben **nunca** se borran: si la Raspberry pasa días sin internet, las sube al volver la conexión. Si se llena el espacio con pendientes, deja de guardar lecturas nuevas y lo avisa en el log con `[ESPACIO]`.

## Instalar y comprobar en la Raspberry

Los ejemplos usan la carpeta `/home/pi/receptor` y el usuario `pi`; se cambian por los reales del cliente.

**1. Copiar** `receptor_sqlite.py` y la clave (`serial22.json`) a `/home/pi/receptor/`.

**2. Instalar dependencias** (una sola vez):

```
sudo apt install -y python3-venv
python3 -m venv /home/pi/receptor/venv
/home/pi/receptor/venv/bin/pip install pyserial firebase-admin
sudo usermod -aG dialout pi    # permiso para el puerto serie; cerrar sesión y volver a entrar
```

**3. Probar a mano** con el ESP32 conectado:

```
cd /home/pi/receptor
./venv/bin/python receptor_sqlite.py
```

Si todo está bien, en pocos segundos aparecen estas tres líneas (Ctrl+C para detener):

- `[SERIAL] Conectado a /dev/ttyUSB0 a 115200 baudios.` → el puerto es correcto.
- `[SQLITE] Guardada secuencia N de AA:BB:CC:DD:EE:FF.` → las tramas del ESP32 llegan y son válidas.
- `[FIRESTORE] Lote confirmado: N lecturas.` → la clave y la colección son correctas.

Luego, en la web, la tarjeta superior debe mostrar el nodo con «Lectura reciente».

**4. Dejarlo corriendo siempre** (arranca solo al encender). Crear `/etc/systemd/system/receptor-esp32.service`:

```
[Unit]
Description=Receptor ESP32 -> SQLite -> Firestore
After=network-online.target

[Service]
User=pi
WorkingDirectory=/home/pi/receptor
ExecStart=/home/pi/receptor/venv/bin/python /home/pi/receptor/receptor_sqlite.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

Y activarlo con `sudo systemctl daemon-reload && sudo systemctl enable --now receptor-esp32`. El estado se ve con `systemctl status receptor-esp32` y el log en `datos/serial_sqlite.log`.

## Qué no tocar y problemas comunes

Estas partes garantizan que no se pierdan ni se dupliquen lecturas; cambiarlas no hace falta para conectar un sistema nuevo.

- **ESP32:** `uart_frame_encode` (codificación y escapes de la trama) y la configuración de `uart_config_t`.
- **Raspberry:** la clase `ReceptorTramas` (bloque 5), las funciones de SQLite y limpieza (bloques 3 y 4) y `subir_lote` / `marcar_sincronizadas` (bloque 7). Una lectura solo se marca como subida después de que Firestore confirma el lote.

| Síntoma | Causa probable | Solución |
| --- | --- | --- |
| Log: `[SERIAL] … Reconectando en 3s` | Puerto equivocado, cable desconectado o sin permiso | Revisar `PUERTO`; agregar el usuario al grupo `dialout` |
| Conectado, pero nunca aparece `[SQLITE] Guardada` | Velocidad distinta o ESP32 sin grabar | Igualar `BAUD_RATE` y `UART_BAUD_RATE`; volver a grabar |
| Log: `Trama rechazada: N bytes, esperados 97` | La estructura del ESP32 y `FORMATO_PAQUETE` no coinciden | Revisar la sección *Formato del paquete* |
| Log: `Trama rechazada por valores numericos invalidos` | Un sensor devolvió `NaN` o infinito | Validar la lectura en el ESP32 antes de enviarla |
| Log: `[FIRESTORE] … reintento en Ns` | Sin internet, clave inválida o de otro proyecto | Revisar la red y `serial22.json`; las lecturas esperan en SQLite |
| Web: «Todavía no hay lecturas» con el log OK | La web lee otro proyecto u otra colección | Igualar `COLECCION_FIRESTORE` / `COLLECTION` y `projectId` |
| Web: «Sin actividad reciente» aunque llegan datos | Envío más lento que `staleMinutes` | Subir `staleMinutes` en la web |
| Web: «Revisar reloj» | El reloj de la Raspberry está adelantado | Activar la hora por red: `sudo timedatectl set-ntp true` |
