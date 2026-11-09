"""Pruebas con SQLite real y serial/Firestore simulados, sin red ni claves."""
import importlib.util
import json
from pathlib import Path
import sqlite3
import struct
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
TARGET = Path(sys.argv.pop(1)) if len(sys.argv) > 1 else ROOT / "receptor_sqlite.py"
spec = importlib.util.spec_from_file_location("receptor", TARGET)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
m.log.disabled = True


class FakeCloud:
    def __init__(self, failure=None, on_commit=None):
        self.documents = {}
        self.sizes = []
        self.failure = failure
        self.on_commit = on_commit
        self.closed = False

    def collection(self, name):
        assert name == "lecturas_esp32"
        return SimpleNamespace(document=lambda identifier: identifier)

    def batch(self):
        owner = self

        class Batch:
            def __init__(self):
                self.rows = []

            def set(self, reference, document):
                self.rows.append((reference, dict(document)))

            def commit(self, retry, timeout):
                assert retry is None and timeout == m.TIMEOUT_FIRESTORE_S
                owner.sizes.append(len(self.rows))
                failure, owner.failure = owner.failure, None
                if failure == "before":
                    raise ConnectionError("offline")
                owner.documents.update(self.rows)
                if failure == "after":
                    raise TimeoutError("response lost after cloud commit")
                if owner.on_commit:
                    owner.on_commit()
                return [SimpleNamespace(update_time=None) for _ in self.rows]

        return Batch()

    def close(self):
        self.closed = True


def packet(sequence=1, temperature=25.5):
    return struct.pack(m.FORMATO_PAQUETE, bytes.fromhex("123456789ABC"), 3,
                       1234567, sequence, bytes([0x7E, 0x7F, 0x7D, 0]) * 8,
                       bytes([0x7E, 0x7F, 0x7D, 0]) * 8 + b'XY',
                       temperature, 50.25, 60.75)


def frame(payload):
    encoded = bytearray([m.PKT_START])
    for byte in payload:
        if byte in (m.PKT_START, m.PKT_END, m.PKT_ESC):
            encoded.extend((m.PKT_ESC, byte ^ m.PKT_XOR))
        else:
            encoded.append(byte)
    encoded.append(m.PKT_END)
    return encoded


class Tests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="qa-", dir=ROOT)
        directory = Path(self.temporary.name).resolve()
        # Verificar el destino antes de que TemporaryDirectory haga su limpieza.
        assert directory.is_relative_to(ROOT.resolve())
        self.addCleanup(self.temporary.cleanup)
        self.patchers = [
            patch.object(m, 'DATOS_DIR', directory),
            patch.object(m, 'DB_PATH', directory / 'lecturas.sqlite3'),
            patch.object(m, 'LOG_PATH', directory / 'serial_sqlite.log'),
            patch.object(m.shutil, 'disk_usage', return_value=SimpleNamespace(free=2**40)),
        ]
        for patcher in self.patchers:
            patcher.start()
            self.addCleanup(patcher.stop)
        m.parada.clear()
        m.fallo_hilo.clear()
        m.datos_nuevos.clear()
        self.addCleanup(m.parada.clear)
        self.addCleanup(m.fallo_hilo.clear)
        m.inicializar_base()
        self.base = m.abrir_base()
        self.addCleanup(lambda: self.base.close())

    def save(self, sequence=1, date=None, synced=False, extra=0):
        document = m.parse_packet(packet(sequence))
        if date:
            document['recibido_en'] = date
        if extra:
            document['extra_test'] = 'x' * extra
        self.assertTrue(m.guardar_lectura(self.base, document))
        if synced:
            m.marcar_sincronizadas(self.base, [{'id': document['id_lectura']}])
        return document

    def identifiers(self):
        return {row[0] for row in self.base.execute('SELECT id FROM lecturas')}

    def test_01_packet_and_all_sensor_fields(self):
        self.assertEqual(m.TAMANO_PAQUETE, 97)
        document = m.parse_packet(packet(7))
        self.assertEqual(document['mac'], '12:34:56:78:9A:BC')
        self.assertEqual(document['secuencia'], 7)
        self.assertEqual(document['temperatura'], 25.5)
        self.assertEqual(len(document['distancias']), 32)
        self.assertEqual(len(document['imu']), 34)

    def test_02_invalid_length_and_nonfinite_numbers(self):
        self.assertIsNone(m.parse_packet(packet()[:-1]))
        self.assertIsNone(m.parse_packet(packet(temperature=float('nan'))))
        self.assertIsNone(m.parse_packet(packet(temperature=float('inf'))))

    def test_03_framing_noise_escapes_and_multiple_packets(self):
        decoder = m.ReceptorTramas()
        stream = b'boot log\r\n' + frame(packet(1)) + frame(packet(2))
        results = []
        for byte in stream:
            payload = decoder.alimentar(byte)
            if payload is not None:
                results.append(payload)
        self.assertEqual(results, [packet(1), packet(2)])

    def test_04_bounded_payload_and_resynchronization(self):
        decoder = m.ReceptorTramas()
        for byte in bytes([m.PKT_START]) + b'x' * 10000:
            decoder.alimentar(byte)
        self.assertFalse(decoder.activa)
        self.assertLessEqual(len(decoder.payload), 97)
        result = None
        for byte in frame(packet()):
            result = decoder.alimentar(byte)
        self.assertEqual(result, packet())

    def test_05_dangling_escape_is_rejected(self):
        decoder = m.ReceptorTramas()
        for byte in [m.PKT_START, 1, m.PKT_ESC, m.PKT_END]:
            self.assertIsNone(decoder.alimentar(byte))
        self.assertFalse(decoder.activa)

    def test_06_incomplete_frame_timeout(self):
        decoder = m.ReceptorTramas()
        with patch.object(m.time, 'monotonic', return_value=10):
            decoder.alimentar(m.PKT_START)
        with patch.object(m.time, 'monotonic', return_value=14):
            decoder.expirar()
        self.assertFalse(decoder.activa)

    def test_07_pending_survives_connection_restart(self):
        document = self.save()
        self.base.close()
        self.base = m.abrir_base()
        rows = m.obtener_pendientes(self.base)
        self.assertEqual(len(rows), 1)
        self.assertEqual(json.loads(rows[0]['datos_json']), document)

    def test_08_batching_and_local_retention(self):
        for sequence in range(405):
            self.save(sequence)
        cloud = FakeCloud()
        sizes = []
        while m.obtener_pendientes(self.base):
            sizes.append(m.subir_lote(self.base, cloud, 'SERVER_TIMESTAMP'))
        self.assertEqual(sizes, [200, 200, 5])
        self.assertEqual(cloud.sizes, sizes)
        self.assertEqual(len(cloud.documents), 405)
        self.assertEqual(m.contar_lecturas(self.base), (405, 0))

    def test_09_offline_keeps_pending_until_recovery(self):
        document = self.save()
        cloud = FakeCloud(failure='before')
        with self.assertRaises(ConnectionError):
            m.subir_lote(self.base, cloud, 'SERVER_TIMESTAMP')
        self.assertEqual(m.contar_lecturas(self.base), (1, 1))
        self.assertFalse(cloud.documents)
        self.base.close()
        self.base = m.abrir_base()
        m.subir_lote(self.base, cloud, 'SERVER_TIMESTAMP')
        self.assertEqual(set(cloud.documents), {document['id_lectura']})
        self.assertEqual(m.contar_lecturas(self.base), (1, 0))

    def test_10_response_lost_does_not_duplicate_documents(self):
        document = self.save()
        cloud = FakeCloud(failure='after')
        with self.assertRaises(TimeoutError):
            m.subir_lote(self.base, cloud, 'SERVER_TIMESTAMP')
        self.assertEqual(m.contar_lecturas(self.base), (1, 1))
        self.base.close()
        self.base = m.abrir_base()
        m.subir_lote(self.base, cloud, 'SERVER_TIMESTAMP')
        self.assertEqual(cloud.sizes, [1, 1])
        self.assertEqual(set(cloud.documents), {document['id_lectura']})
        self.assertEqual(m.contar_lecturas(self.base), (1, 0))

    def test_11_cloud_success_then_local_confirmation_failure(self):
        self.save()
        cloud = FakeCloud()
        with patch.object(m, 'marcar_sincronizadas', side_effect=sqlite3.OperationalError('simulated')):
            with self.assertRaises(sqlite3.OperationalError):
                m.subir_lote(self.base, cloud, 'SERVER_TIMESTAMP')
        self.assertEqual(m.contar_lecturas(self.base), (1, 1))
        m.subir_lote(self.base, cloud, 'SERVER_TIMESTAMP')
        self.assertEqual(len(cloud.documents), 1)
        self.assertEqual(m.contar_lecturas(self.base), (1, 0))

    def test_12_reception_date_is_preserved(self):
        document = self.save(date='2020-01-01T12:00:00.000000+00:00')
        cloud = FakeCloud()
        m.subir_lote(self.base, cloud, 'SERVER_TIMESTAMP')
        sent = cloud.documents[document['id_lectura']]
        self.assertEqual(sent['recibido_en'].isoformat(), '2020-01-01T12:00:00+00:00')
        self.assertEqual(sent['timestamp'], 'SERVER_TIMESTAMP')
        stored = json.loads(self.base.execute('SELECT datos_json FROM lecturas').fetchone()[0])
        self.assertNotIn('timestamp', stored)

    def test_13_retention_deletes_only_old_confirmed(self):
        old_pending = self.save(1, date='2020-01-01T00:00:00.000000+00:00')
        old_synced = self.save(2, date='2020-01-02T00:00:00.000000+00:00', synced=True)
        recent_synced = self.save(3, synced=True)
        self.assertEqual(m.limpiar_almacenamiento(self.base), 1)
        self.assertEqual(self.identifiers(), {old_pending['id_lectura'], recent_synced['id_lectura']})
        self.assertNotIn(old_synced['id_lectura'], self.identifiers())

    def test_14_pressure_deletes_oldest_confirmed_first(self):
        old = self.save(1, date=m.ahora_utc(), synced=True)
        young = self.save(2, synced=True)
        pending = self.save(3)
        def size():
            return m.MAX_ALMACENAMIENTO_BYTES if old['id_lectura'] in self.identifiers() else 0
        with patch.object(m, 'espacio_utilizado', side_effect=size), patch.object(m, 'FILAS_POR_LIMPIEZA', 1):
            self.assertEqual(m.limpiar_almacenamiento(self.base, por_presion=True), 1)
        self.assertEqual(self.identifiers(), {young['id_lectura'], pending['id_lectura']})

    def test_15_full_budget_refuses_new_and_preserves_pending(self):
        pending = self.save()
        with patch.object(m, 'espacio_utilizado', return_value=m.MAX_ALMACENAMIENTO_BYTES):
            self.assertFalse(m.guardar_lectura(self.base, m.parse_packet(packet(2))))
        self.assertEqual(self.identifiers(), {pending['id_lectura']})
        self.assertEqual(m.contar_lecturas(self.base), (1, 1))

    def test_16_disk_reserve_preserves_pending(self):
        pending = self.save()
        self.save(2, synced=True)
        with patch.object(m.shutil, 'disk_usage', return_value=SimpleNamespace(free=100)):
            self.assertFalse(m.guardar_lectura(self.base, m.parse_packet(packet(3))))
        self.assertEqual(self.identifiers(), {pending['id_lectura']})

    def test_17_cleanup_reclaims_physical_database_space(self):
        for sequence in range(30):
            self.save(sequence, date='2020-01-01T00:00:00.000000+00:00', synced=True, extra=20000)
        self.base.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchall()
        before = m.DB_PATH.stat().st_size
        m.limpiar_almacenamiento(self.base)
        after = m.DB_PATH.stat().st_size
        self.assertLess(after, before)
        self.assertEqual(m.contar_lecturas(self.base), (0, 0))
        self.assertEqual(self.base.execute('PRAGMA auto_vacuum').fetchone()[0], 2)

    def test_18_serial_reconnects_and_persists(self):
        attempts = []
        stream = bytes(frame(packet(1)) + frame(packet(2)))
        class SerialError(Exception):
            pass
        class Port:
            def __init__(self):
                self.remaining = stream
            def __enter__(self):
                return self
            def __exit__(self, *_):
                pass
            @property
            def in_waiting(self):
                return len(self.remaining)
            def read(self, length):
                if not self.remaining:
                    m.parada.set()
                    raise SerialError('unplugged')
                result, self.remaining = self.remaining[:length], self.remaining[length:]
                return result
        def connect(*args, **kwargs):
            attempts.append(1)
            if len(attempts) == 1:
                raise SerialError('not connected yet')
            return Port()
        fake = SimpleNamespace(Serial=connect, SerialException=SerialError)
        with patch.dict(sys.modules, {'serial': fake}), patch.object(m, 'RECONEXION_SERIAL_S', 0):
            m.hilo_recepcion_serial()
        self.assertEqual(len(attempts), 2)
        self.assertEqual(m.contar_lecturas(self.base), (2, 2))

    def test_19_initialization_failure_retries_without_losing_data(self):
        self.save()
        cloud = FakeCloud(on_commit=m.parada.set)
        with patch.object(m, 'crear_cliente_firestore', side_effect=[RuntimeError('no credentials'), (cloud, 'TS')]) as init:
            with patch.object(m.parada, 'wait', return_value=False) as wait:
                m.hilo_subida_firebase()
        self.assertEqual(init.call_count, 2)
        self.assertTrue(wait.called)
        self.assertEqual(m.contar_lecturas(self.base), (1, 0))
        self.assertTrue(cloud.closed)

    def test_20_network_does_not_hold_sqlite_lock(self):
        self.save()
        results = []
        failures = []
        def write_during_commit():
            def writer():
                base = m.abrir_base()
                try:
                    results.append(m.guardar_lectura(base, m.parse_packet(packet(2))))
                except Exception as error:
                    failures.append(error)
                finally:
                    base.close()
            thread = threading.Thread(target=writer)
            thread.start()
            thread.join(timeout=3)
            self.assertFalse(thread.is_alive(), 'network operation held the SQLite lock')
        cloud = FakeCloud(on_commit=write_during_commit)
        m.subir_lote(self.base, cloud, 'TS')
        self.assertEqual(failures, [])
        self.assertEqual(results, [True])
        self.assertEqual(m.contar_lecturas(self.base), (2, 1))

    def test_21_accounting_includes_sidecars_and_rotated_logs(self):
        extra_paths = [Path(str(m.DB_PATH) + '-wal'), Path(str(m.DB_PATH) + '-shm'),
                       m.LOG_PATH, Path(str(m.LOG_PATH) + '.1'), Path(str(m.LOG_PATH) + '.2')]
        # No reemplazar archivos SQLite activos: sus tamanos existentes tambien cuentan.
        for path in extra_paths[2:]:
            path.write_bytes(b'x' * 100)
        expected = m.DB_PATH.stat().st_size + sum(path.stat().st_size for path in extra_paths if path.exists())
        self.assertEqual(m.espacio_utilizado(), expected)

    def test_22_complete_application_startup_capture_sync_shutdown(self):
        cloud = FakeCloud()
        cloud.on_commit = lambda: m.solicitar_parada() if len(cloud.documents) == 3 else None
        stream = bytes(frame(packet(1)) + frame(packet(2)) + frame(packet(3)))
        class Port:
            closed = False
            def __init__(self, *args, **kwargs):
                self.remaining = stream
            def __enter__(self):
                return self
            def __exit__(self, *_):
                Port.closed = True
            @property
            def in_waiting(self):
                return len(self.remaining)
            def read(self, length):
                if not self.remaining:
                    m.parada.wait(0.01)
                    return b''
                result, self.remaining = self.remaining[:length], self.remaining[length:]
                return result
        fake = SimpleNamespace(Serial=Port, SerialException=OSError)
        # El temporizador solo protege la prueba de un bloqueo accidental.
        timer = threading.Timer(5, m.solicitar_parada)
        timer.start()
        try:
            with patch.dict(sys.modules, {'serial': fake}), patch.object(m, 'configurar_logs'):
                with patch.object(m, 'crear_cliente_firestore', return_value=(cloud, 'TS')):
                    with patch.object(m.signal, 'signal'):
                        self.assertEqual(m.main(), 0)
        finally:
            timer.cancel()
            timer.join()
        self.assertEqual(m.contar_lecturas(self.base), (3, 0))
        self.assertEqual(len(cloud.documents), 3)
        self.assertTrue(cloud.closed and Port.closed)

    def test_23_unexpected_worker_failure_is_reported(self):
        def fail():
            raise RuntimeError('simulated fatal worker failure')
        m.ejecutar_hilo(fail)
        self.assertTrue(m.parada.is_set())
        self.assertTrue(m.fallo_hilo.is_set())


if __name__ == '__main__':
    unittest.main(verbosity=2)
