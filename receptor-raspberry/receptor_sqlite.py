"""Receptor ESP32 para Raspberry Pi: SQLite local y sincronizacion a Firestore.

MAPA DEL ARCHIVO
  1. Configuracion: rutas, puerto, lotes y limites de almacenamiento.
  2. Logs limitados y coordinacion de los hilos.
  3. SQLite: crear, guardar, consultar y confirmar lecturas.
  4. Limpieza: retencion y recuperacion de espacio.
  5. Protocolo: desempaquetado y reconstruccion de tramas.
  6. Recepcion serial con reconexion automatica.
  7. Firestore: sincronizacion por lotes y reintentos.
  8. Arranque, mantenimiento y cierre ordenado.

Dependencias externas: pyserial y firebase-admin.
Mantener serial22.json junto a este script. Se crea la carpeta datos/.
La limpieza solo elimina lecturas cuya subida a Firestore fue confirmada.
"""

import json
import logging
from logging.handlers import RotatingFileHandler
import math
from pathlib import Path
import random
import shutil
import signal
import sqlite3
import struct
import threading
import time
from datetime import datetime, timedelta, timezone
from uuid import uuid4


# ============================================================================
# BLOQUE 1. CONFIGURACION GENERAL: MODIFICAR LOS AJUSTES EN ESTE BLOQUE
# ============================================================================
SCRIPT_DIR = Path(__file__).resolve().parent
DATOS_DIR = SCRIPT_DIR / "datos"
DB_PATH = DATOS_DIR / "lecturas.sqlite3"
LOG_PATH = DATOS_DIR / "serial_sqlite.log"
CRED_PATH = SCRIPT_DIR / "serial22.json"
COLECCION_FIRESTORE = "lecturas_esp32"

PUERTO = "/dev/ttyUSB0"
BAUD_RATE = 115200
TIMEOUT_SERIAL_S = 1
RECONEXION_SERIAL_S = 3
TIMEOUT_TRAMA_S = 3

TAMANO_LOTE = 200                    # Documentos separados en cada envio.
TIMEOUT_FIRESTORE_S = 20
REINTENTO_INICIAL_S = 2
REINTENTO_MAXIMO_S = 60
ESPERA_SIN_PENDIENTES_S = 2

MIB = 1024 * 1024
DIAS_RETENCION = 7                   # Solo para lecturas ya sincronizadas.
MAX_ALMACENAMIENTO_BYTES = 100 * MIB  # Base, auxiliares y logs del programa.
MIN_ESPACIO_LIBRE_BYTES = 500 * MIB    # Reserva para el sistema operativo.
MARGEN_ESCRITURA_BYTES = 1 * MIB
INTERVALO_LIMPIEZA_S = 60 * 60
INTERVALO_ESTADO_S = 60
FILAS_POR_LIMPIEZA = 500
LOG_MAX_BYTES = 512 * 1024
LOG_COPIAS = 2

PKT_START = 0x7E
PKT_END = 0x7F
PKT_ESC = 0x7D
PKT_XOR = 0x20
FORMATO_PAQUETE = "<6sBQI32s34sfff"
TAMANO_PAQUETE = struct.calcsize(FORMATO_PAQUETE)  # 97 bytes sin escapes.


# ============================================================================
# BLOQUE 2. LOGS LIMITADOS Y COORDINACION DE LOS HILOS
# ============================================================================
log = logging.getLogger("serial_sqlite")
parada = threading.Event()
datos_nuevos = threading.Event()
fallo_hilo = threading.Event()
bloqueo_db = threading.RLock()


def configurar_logs():
    """2.1. Mostrar actividad y conservar logs con rotacion por tamano."""
    DATOS_DIR.mkdir(parents=True, exist_ok=True)
    log.setLevel(logging.INFO)
    formato = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    consola = logging.StreamHandler()
    archivo = RotatingFileHandler(
        LOG_PATH, maxBytes=LOG_MAX_BYTES, backupCount=LOG_COPIAS, encoding="utf-8"
    )
    for handler in (consola, archivo):
        handler.setFormatter(formato)
        log.addHandler(handler)


def ahora_utc():
    """2.2. Obtener la fecha UTC de recepcion o confirmacion local."""
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def solicitar_parada(*_):
    """2.3. Avisar a los hilos al cerrar con Ctrl+C o recibir SIGTERM."""
    parada.set()
    datos_nuevos.set()


# ============================================================================
# BLOQUE 3. SQLITE: ALMACENAMIENTO DURADERO Y ESTADO DE SINCRONIZACION
# ============================================================================
def abrir_base():
    """3.1. Abrir una conexion propia para el hilo que llama a esta funcion."""
    conexion = sqlite3.connect(str(DB_PATH), timeout=5)
    conexion.row_factory = sqlite3.Row
    conexion.execute("PRAGMA busy_timeout=5000")
    conexion.execute("PRAGMA synchronous=FULL")
    conexion.execute("PRAGMA wal_autocheckpoint=64")
    conexion.execute("PRAGMA journal_size_limit=1048576")
    return conexion


def inicializar_base():
    """3.2. Crear tablas e indices sin depender de Firebase o de internet."""
    DATOS_DIR.mkdir(parents=True, exist_ok=True)
    conexion = abrir_base()
    try:
        # En bases nuevas se configura antes de crear las tablas.
        conexion.execute("PRAGMA auto_vacuum=INCREMENTAL")
        conexion.execute("PRAGMA journal_mode=WAL").fetchall()
        with conexion:
            conexion.execute("""
                CREATE TABLE IF NOT EXISTS lecturas (
                    id TEXT PRIMARY KEY,
                    recibido_en TEXT NOT NULL,
                    datos_json TEXT NOT NULL,
                    sincronizado INTEGER NOT NULL DEFAULT 0
                        CHECK (sincronizado IN (0, 1)),
                    sincronizado_en TEXT
                )
            """)
            conexion.execute("""
                CREATE INDEX IF NOT EXISTS idx_lecturas_estado_fecha
                ON lecturas (sincronizado, recibido_en, id)
            """)
        if conexion.execute("PRAGMA auto_vacuum").fetchone()[0] != 2:
            log.warning("La base existente no permite compactacion incremental.")
    finally:
        conexion.close()


def guardar_lectura(conexion, documento):
    """3.3. Confirmar cada lectura en disco antes de permitir su subida."""
    with bloqueo_db:
        if not hay_espacio_para_guardar():
            limpiar_almacenamiento(conexion, por_presion=True)
        if not hay_espacio_para_guardar():
            return False
        # El UUID nace al recibir el paquete y queda persistido junto a el.
        with conexion:
            conexion.execute(
                "INSERT OR IGNORE INTO lecturas (id, recibido_en, datos_json) "
                "VALUES (?, ?, ?)",
                (documento["id_lectura"], documento["recibido_en"],
                 json.dumps(documento, separators=(",", ":"), allow_nan=False)),
            )
    datos_nuevos.set()
    return True


def obtener_pendientes(conexion):
    """3.4. Recuperar un lote desde disco, incluso despues de un reinicio."""
    with bloqueo_db:
        return conexion.execute(
            "SELECT id, recibido_en, datos_json FROM lecturas "
            "WHERE sincronizado=0 ORDER BY recibido_en, id LIMIT ?",
            (TAMANO_LOTE,),
        ).fetchall()


def marcar_sincronizadas(conexion, filas):
    """3.5. Cambiar el estado local SOLO despues del exito de Firestore."""
    fecha = ahora_utc()
    with bloqueo_db, conexion:
        conexion.executemany(
            "UPDATE lecturas SET sincronizado=1, sincronizado_en=? WHERE id=?",
            [(fecha, fila["id"]) for fila in filas],
        )


def contar_lecturas(conexion):
    """3.6. Consultar cantidades sin cargar el historico en memoria."""
    with bloqueo_db:
        fila = conexion.execute(
            "SELECT COUNT(*) AS total, "
            "COALESCE(SUM(sincronizado=0), 0) AS pendientes FROM lecturas"
        ).fetchone()
    return fila["total"], fila["pendientes"]


# ============================================================================
# BLOQUE 4. LIMPIEZA Y CONTROL DE ESPACIO PARA UNA RASPBERRY DE 4 GB
# ============================================================================
def espacio_utilizado():
    """4.1. Contar la base, WAL, SHM y logs rotados de este programa."""
    rutas = [DB_PATH, Path(str(DB_PATH) + "-wal"), Path(str(DB_PATH) + "-shm"),
             LOG_PATH]
    rutas.extend(Path(str(LOG_PATH) + "." + str(i)) for i in range(1, LOG_COPIAS + 1))
    total = 0
    for ruta in rutas:
        try:
            total += ruta.stat().st_size
        except FileNotFoundError:
            pass  # El checkpoint o la rotacion pueden retirar el archivo.
    return total


def hay_espacio_para_guardar():
    """4.2. Proteger el presupuesto del programa y la reserva del sistema."""
    return (
        espacio_utilizado() + MARGEN_ESCRITURA_BYTES <= MAX_ALMACENAMIENTO_BYTES
        and shutil.disk_usage(DATOS_DIR).free
        >= MIN_ESPACIO_LIBRE_BYTES + MARGEN_ESCRITURA_BYTES
    )


def recuperar_espacio(conexion):
    """4.3. Recuperar paginas y reducir WAL sin reconstruir toda la base."""
    # VACUUM completo necesita espacio temporal; aqui se libera por bloques.
    while not parada.is_set():
        antes = conexion.execute("PRAGMA freelist_count").fetchone()[0]
        if antes == 0:
            break
        conexion.execute("PRAGMA incremental_vacuum(256)").fetchall()
        conexion.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
        despues = conexion.execute("PRAGMA freelist_count").fetchone()[0]
        if despues >= antes:
            break  # No repetir indefinidamente si la base no admite este modo.
    conexion.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()


def borrar_sincronizadas(conexion, anteriores_a=None):
    """4.4. Borrar un bloque de lecturas confirmadas, de antiguas a nuevas."""
    condicion = "sincronizado=1"
    parametros = []
    if anteriores_a is not None:
        condicion += " AND recibido_en < ?"
        parametros.append(anteriores_a)
    parametros.append(FILAS_POR_LIMPIEZA)
    with conexion:
        cursor = conexion.execute(
            "DELETE FROM lecturas WHERE id IN (SELECT id FROM lecturas WHERE "
            + condicion + " ORDER BY recibido_en, id LIMIT ?)", parametros,
        )
    return cursor.rowcount


def limpiar_almacenamiento(conexion, por_presion=False):
    """4.5. Aplicar retencion de 7 dias; limpiar antes si falta espacio.

    Nunca borra pendientes. Si solo quedan pendientes y falta capacidad,
    guardar_lectura devuelve False y el receptor informa las nuevas perdidas.
    """
    limite = (datetime.now(timezone.utc) - timedelta(days=DIAS_RETENCION)).isoformat(
        timespec="microseconds"
    )
    eliminadas = 0
    with bloqueo_db:
        while not parada.is_set():
            cantidad = borrar_sincronizadas(conexion, limite)
            eliminadas += cantidad
            if cantidad < FILAS_POR_LIMPIEZA:
                break
        recuperar_espacio(conexion)
        presion = por_presion or not hay_espacio_para_guardar()
        # Bajo presion se deja margen para no limpiar con cada nueva lectura.
        while presion and not parada.is_set():
            if (espacio_utilizado() <= MAX_ALMACENAMIENTO_BYTES * 0.90
                    and shutil.disk_usage(DATOS_DIR).free
                    >= MIN_ESPACIO_LIBRE_BYTES + 5 * MIB):
                break
            cantidad = borrar_sincronizadas(conexion)
            eliminadas += cantidad
            recuperar_espacio(conexion)
            if cantidad == 0:
                break
    if eliminadas:
        log.info("[LIMPIEZA] Eliminadas %s lecturas ya sincronizadas.", eliminadas)
    return eliminadas


# ============================================================================
# BLOQUE 5. PROTOCOLO ESP32: VALIDAR DATOS Y RECONSTRUIR TRAMAS
# ============================================================================
def parse_packet(payload):
    """5.1. Decodificar los 97 bytes y conservar tambien distancias e IMU.

    Se validan longitud y floats finitos. El protocolo actual no tiene CRC;
    agregarlo requiere cambiar tambien el firmware del ESP32.
    """
    if len(payload) != TAMANO_PAQUETE:
        log.warning("[SERIAL] Trama rechazada: %s bytes, esperados %s.",
                    len(payload), TAMANO_PAQUETE)
        return None
    datos = struct.unpack(FORMATO_PAQUETE, payload)
    if not all(math.isfinite(valor) for valor in datos[6:9]) or datos[2] > 2**63 - 1:
        log.warning("[SERIAL] Trama rechazada por valores numericos invalidos.")
        return None
    return {
        "id_lectura": uuid4().hex,
        "recibido_en": ahora_utc(),
        "mac": ":".join(f"{byte:02X}" for byte in datos[0]),
        "nivel": datos[1],
        "tiempo_us": datos[2],
        "secuencia": datos[3],
        "distancias": list(datos[4]),
        "imu": list(datos[5]),
        "temperatura": round(datos[6], 2),
        "humedad_ambiente": round(datos[7], 2),
        "humedad_suelo": round(datos[8], 2),
    }


class ReceptorTramas:
    """5.2. Reconstruir tramas con escapes, limite de longitud y timeout."""

    def __init__(self):
        """Crear un receptor sin ninguna trama activa."""
        self.reiniciar()

    def reiniciar(self):
        """Descartar el estado al acabar, fallar o reconectar."""
        self.activa = False
        self.escape = False
        self.payload = bytearray()
        self.inicio = 0

    def expirar(self):
        """Abandonar una trama incompleta aunque no lleguen mas bytes."""
        if self.activa and time.monotonic() - self.inicio > TIMEOUT_TRAMA_S:
            log.warning("[SERIAL] Trama incompleta descartada por timeout.")
            self.reiniciar()

    def alimentar(self, byte):
        """Consumir un byte y devolver el payload al completar una trama."""
        self.expirar()
        if byte == PKT_START:
            self.reiniciar()
            self.activa = True
            self.inicio = time.monotonic()
            return None
        if not self.activa:
            return None
        if self.escape:
            if byte not in (PKT_START ^ PKT_XOR, PKT_END ^ PKT_XOR, PKT_ESC ^ PKT_XOR):
                log.warning("[SERIAL] Secuencia de escape invalida.")
                self.reiniciar()
                return None
            self.payload.append(byte ^ PKT_XOR)
            self.escape = False
        elif byte == PKT_ESC:
            self.escape = True
        elif byte == PKT_END:
            payload = bytes(self.payload)
            self.reiniciar()
            return payload
        else:
            self.payload.append(byte)
        if len(self.payload) > TAMANO_PAQUETE:
            log.warning("[SERIAL] Trama descartada por exceso de longitud.")
            self.reiniciar()
        return None


# ============================================================================
# BLOQUE 6. RECEPCION SERIAL: GUARDAR PRIMERO EN SQLITE Y RECONECTAR
# ============================================================================
def hilo_recepcion_serial():
    """6.1. Escuchar el ESP32 y persistir sin esperar a la nube."""
    import serial  # Solo este hilo utiliza el puerto fisico.

    base = abrir_base()
    descartadas = 0
    ultimo_aviso = float("-inf")
    try:
        while not parada.is_set():
            try:
                with serial.Serial(PUERTO, BAUD_RATE, timeout=TIMEOUT_SERIAL_S) as conexion:
                    log.info("[SERIAL] Conectado a %s a %s baudios.", PUERTO, BAUD_RATE)
                    receptor = ReceptorTramas()
                    while not parada.is_set():
                        bloque = conexion.read(min(max(conexion.in_waiting, 1), 256))
                        receptor.expirar()
                        for byte in bloque:
                            if parada.is_set():
                                break
                            payload = receptor.alimentar(byte)
                            if payload is None:
                                continue
                            documento = parse_packet(payload)
                            if documento is None:
                                continue
                            if guardar_lectura(base, documento):
                                if descartadas:
                                    log.warning("[ESPACIO] Guardado recuperado; %s lecturas "
                                                "no pudieron guardarse.", descartadas)
                                    descartadas = 0
                                log.info("[SQLITE] Guardada secuencia %s de %s.",
                                         documento["secuencia"], documento["mac"])
                            else:
                                descartadas += 1
                                if time.monotonic() - ultimo_aviso >= 60:
                                    log.error("[ESPACIO] Guardado detenido por limite/reserva. "
                                              "Lecturas nuevas perdidas: %s. "
                                              "Las pendientes existentes se conservan.", descartadas)
                                    ultimo_aviso = time.monotonic()
            except (serial.SerialException, OSError) as error:
                log.warning("[SERIAL] %s. Reconectando en %ss.", error, RECONEXION_SERIAL_S)
                parada.wait(RECONEXION_SERIAL_S)
    finally:
        if descartadas:
            log.error("[ESPACIO] Se cierra con %s lecturas nuevas sin guardar.", descartadas)
        base.close()


# ============================================================================
# BLOQUE 7. FIRESTORE: LOTES, REINTENTOS Y PREVENCION DE DUPLICADOS
# ============================================================================
def crear_cliente_firestore():
    """7.1. Inicializar Firebase sin impedir la captura si hay un error."""
    import firebase_admin
    from firebase_admin import credentials, firestore

    try:
        app = firebase_admin.get_app()
    except ValueError:
        cred = credentials.Certificate(str(CRED_PATH))
        app = firebase_admin.initialize_app(cred)
    return firestore.client(app=app), firestore.SERVER_TIMESTAMP


def subir_lote(conexion, cliente, timestamp_servidor):
    """7.2. Subir un lote con UUID persistentes, sin duplicar documentos.

    No se mantiene una transaccion SQLite abierta durante la llamada de red.
    Si se pierde la respuesta despues de guardar en la nube, set() reescribe
    los mismos documentos al reintentar. SQLite conserva el lote pendiente.
    """
    filas = obtener_pendientes(conexion)
    if not filas:
        return 0
    lote = cliente.batch()
    coleccion = cliente.collection(COLECCION_FIRESTORE)
    for fila in filas:
        documento = json.loads(fila["datos_json"])
        documento["recibido_en"] = datetime.fromisoformat(documento["recibido_en"])
        # timestamp conserva su significado original: fecha de escritura cloud.
        # Para historicos usar recibido_en: no cambia al subir datos atrasados.
        documento["timestamp"] = timestamp_servidor
        lote.set(coleccion.document(fila["id"]), documento)
    # La pausa y los reintentos los controla el hilo, no el SDK.
    lote.commit(retry=None, timeout=TIMEOUT_FIRESTORE_S)
    marcar_sincronizadas(conexion, filas)
    log.info("[FIRESTORE] Lote confirmado: %s lecturas.", len(filas))
    return len(filas)


def hilo_subida_firebase():
    """7.3. Vaciar pendientes de disco; los fallos no detienen el serial."""
    base = abrir_base()
    cliente = None
    espera = REINTENTO_INICIAL_S
    try:
        while not parada.is_set():
            datos_nuevos.clear()
            if not obtener_pendientes(base):
                datos_nuevos.wait(ESPERA_SIN_PENDIENTES_S)
                continue
            try:
                if cliente is None:
                    cliente, timestamp_servidor = crear_cliente_firestore()
                    log.info("[FIRESTORE] Cliente inicializado.")
                subir_lote(base, cliente, timestamp_servidor)
                espera = REINTENTO_INICIAL_S
                # No esperar entre lotes: recuperar el atraso mientras haya red.
            except Exception as error:
                demora = min(REINTENTO_MAXIMO_S, espera + random.uniform(0, espera * 0.2))
                log.warning("[FIRESTORE] %s. Pendientes en SQLite; reintento en %.1fs.",
                            error, demora)
                parada.wait(demora)
                espera = min(espera * 2, REINTENTO_MAXIMO_S)
    finally:
        base.close()
        if cliente is not None:
            cliente.close()


# ============================================================================
# BLOQUE 8. ARRANQUE, MANTENIMIENTO PERIODICO Y CIERRE ORDENADO
# ============================================================================
def ejecutar_hilo(funcion):
    """8.1. Solicitar cierre si un hilo sufre un fallo inesperado."""
    try:
        funcion()
    except Exception:
        log.exception("[SISTEMA] Fallo inesperado en %s; se solicita cierre.", funcion.__name__)
        fallo_hilo.set()
        solicitar_parada()


def mostrar_estado(conexion):
    """8.2. Mostrar cantidades y espacio; los logs tienen rotacion."""
    total, pendientes = contar_lecturas(conexion)
    log.info("[ESTADO] Locales=%s | Pendientes=%s | Programa=%.2f MiB | Libre=%.2f MiB",
             total, pendientes, espacio_utilizado() / MIB,
             shutil.disk_usage(DATOS_DIR).free / MIB)


def main():
    """8.3. Crear SQLite, lanzar hilos y mantener el historico hasta el cierre."""
    configurar_logs()
    inicializar_base()
    base = abrir_base()
    hilos = []
    signal.signal(signal.SIGTERM, solicitar_parada)
    try:
        limpiar_almacenamiento(base)
        log.info("[SISTEMA] SQLite=%s | Retencion=%s dias | Lote=%s",
                 DB_PATH, DIAS_RETENCION, TAMANO_LOTE)
        mostrar_estado(base)
        if not hay_espacio_para_guardar():
            log.error("[ESPACIO] Sin capacidad para nuevas lecturas. "
                      "Se intentara subir pendientes y liberar datos confirmados.")
        for funcion in (hilo_recepcion_serial, hilo_subida_firebase):
            hilo = threading.Thread(target=ejecutar_hilo, args=(funcion,),
                                     name=funcion.__name__, daemon=True)
            hilos.append(hilo)
            hilo.start()
        ultima_limpieza = time.monotonic()
        ultimo_estado = time.monotonic()
        while not parada.wait(1):
            ahora = time.monotonic()
            if ahora - ultima_limpieza >= INTERVALO_LIMPIEZA_S:
                limpiar_almacenamiento(base)
                ultima_limpieza = ahora
            if ahora - ultimo_estado >= INTERVALO_ESTADO_S:
                mostrar_estado(base)
                ultimo_estado = ahora
    except KeyboardInterrupt:
        log.info("[SISTEMA] Cierre solicitado por el usuario.")
    finally:
        solicitar_parada()
        for hilo in hilos:
            hilo.join(timeout=TIMEOUT_FIRESTORE_S + 5)
        with bloqueo_db:
            base.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
        base.close()
        log.info("[SISTEMA] Cierre terminado; las pendientes permanecen en SQLite.")
    return 1 if fallo_hilo.is_set() else 0


if __name__ == "__main__":
    raise SystemExit(main())
