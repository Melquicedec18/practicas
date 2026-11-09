# Prácticas · Sensores ESP32 → Raspberry Pi → Firestore

Código de las prácticas: el ESP32 genera paquetes de sensores y los envía por
serial; la Raspberry Pi los recibe, los guarda en SQLite y los sincroniza con
Firestore.

## Contenido

| Carpeta | Qué contiene |
| --- | --- |
| `firmware-esp32-Serial1/` | Firmware ESP-IDF del ESP32 que envía los paquetes por serial (`main/main.c`) |
| `receptor-raspberry/` | `receptor_sqlite.py` (serial → SQLite → Firestore) y sus pruebas `test_receptor.py` |
| `documentacion/` | Guía del código serial y guía de personalización de la web (`.md` y `.docx`) |

El código de la página web no está incluido en este repositorio.

## Firmware (ESP32)

Requiere ESP-IDF. Desde `firmware-esp32-Serial1/`:

```
idf.py set-target esp32
idf.py build flash monitor
```

## Receptor (Raspberry Pi)

```
pip install pyserial firebase-admin
python receptor_sqlite.py
python -m unittest test_receptor.py
```

La clave de servicio de Firebase (`serial22.json`) va junto al script y **no**
se sube al repositorio.
