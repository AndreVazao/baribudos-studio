from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import psutil

from studio_core.services import local_audio_engine_manager_service as audio
from studio_core.services import local_engine_manager_service as manager


class AudioEngineLifecycleTests(unittest.TestCase):
    def _spawn_managed_process(self, root: Path):
        entrypoint = root / 'audio_engine_fixture.py'
        entrypoint.write_text('import time\ntime.sleep(120)\n', encoding='utf-8')
        process = subprocess.Popen([sys.executable, str(entrypoint)])
        deadline = time.time() + 5
        while time.time() < deadline:
            try:
                proc = psutil.Process(process.pid)
                if proc.is_running() and proc.create_time():
                    break
            except psutil.NoSuchProcess:
                time.sleep(0.02)
        return process, entrypoint, manager._process_create_time(process.pid)

    def test_audio_orphan_is_reconciled_and_unregistered(self):
        with tempfile.TemporaryDirectory() as temporary:
            process, entrypoint, created = self._spawn_managed_process(Path(temporary))
            state = {'coqui_tts': {
                'pid': process.pid, 'process_create_time': created,
                'script_path': str(entrypoint.resolve()), 'entrypoint': str(entrypoint.resolve()),
                'running': True,
            }}
            tokens = dict(audio._ENGINE_TOKENS)
            audio._ENGINE_TOKENS['coqui_tts'] = 'stale-audio-token'
            try:
                with patch.object(audio, '_load_state', side_effect=lambda: dict(state)), patch.object(
                    audio, '_save_state', side_effect=lambda value: (state.clear(), state.update(value))
                ):
                    result = audio.reconcile_audio_engines_after_restart()
                self.assertTrue(result['coqui_tts']['stopped'])
                self.assertFalse(psutil.pid_exists(process.pid))
                self.assertIsNone(state['coqui_tts']['pid'])
                self.assertFalse(state['coqui_tts']['running'])
                self.assertNotIn('coqui_tts', audio._ENGINE_TOKENS)
            finally:
                audio._ENGINE_TOKENS.clear()
                audio._ENGINE_TOKENS.update(tokens)
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=5)

    def test_reused_audio_pid_identity_mismatch_never_kills_innocent_process(self):
        with tempfile.TemporaryDirectory() as temporary:
            process, entrypoint, created = self._spawn_managed_process(Path(temporary))
            state = {'xtts': {
                'pid': process.pid, 'process_create_time': created + 120.0,
                'script_path': str(entrypoint.resolve()), 'entrypoint': str(entrypoint.resolve()),
                'running': True,
            }}
            try:
                with patch.object(audio, '_load_state', side_effect=lambda: dict(state)), patch.object(
                    audio, '_save_state', side_effect=lambda value: (state.clear(), state.update(value))
                ):
                    result = audio.stop_audio_provider('xtts')
                self.assertFalse(result['ok'])
                self.assertEqual(result['reason'], 'managed_process_identity_mismatch')
                self.assertTrue(psutil.pid_exists(process.pid), 'PID-reused innocent process was killed')
                self.assertTrue(state['xtts']['orphaned'])
            finally:
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=5)

    def test_audio_shutdown_terminates_verified_process(self):
        with tempfile.TemporaryDirectory() as temporary:
            process, entrypoint, created = self._spawn_managed_process(Path(temporary))
            state = {'coqui_tts': {
                'pid': process.pid, 'process_create_time': created,
                'script_path': str(entrypoint.resolve()), 'entrypoint': str(entrypoint.resolve()),
                'running': True,
            }}
            try:
                with patch.object(audio, '_load_state', side_effect=lambda: dict(state)), patch.object(
                    audio, '_save_state', side_effect=lambda value: (state.clear(), state.update(value))
                ):
                    result = audio.shutdown_audio_engines()
                self.assertTrue(result['coqui_tts']['stopped'])
                self.assertFalse(psutil.pid_exists(process.pid))
                self.assertIsNone(state['coqui_tts']['pid'])
            finally:
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=5)


if __name__ == '__main__':
    unittest.main()
