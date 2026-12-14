from __future__ import annotations

import json
import shutil
import subprocess
import urllib.request
import wave
from pathlib import Path
from urllib.parse import urlsplit
from typing import Any, Dict, List, Tuple
from uuid import uuid4

from studio_core.core.config import APP_CONFIG, resolve_storage_path
from studio_core.core.storage import read_json
from studio_core.services.local_audio_engine_manager_service import ensure_audio_provider_running, move_engine_output_to_studio, prepare_engine_speaker_wav
from studio_core.services.local_engine_auth import bearer_auth_headers
from studio_core.services.voice_library_service import get_voice_sample

LOCAL_AUDIO_STATUS_FILE = "data/local_audio_status.json"


def _safe_dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _safe_list(value: Any) -> List[Any]:
    return value if isinstance(value, list) else []


def _safe_text(value: Any) -> str:
    return str(value or "").strip()


def _safe_name(value: str) -> str:
    return "".join(ch.lower() if ch.isalnum() else "_" for ch in str(value or "")).strip("_") or "audio"


def _load_local_audio_status() -> Dict[str, Any]:
    return _safe_dict(read_json(LOCAL_AUDIO_STATUS_FILE, {}))


def _resolve_default_provider(requested_provider: str = "") -> str:
    if _safe_text(requested_provider):
        return _safe_text(requested_provider)

    status = _load_local_audio_status()
    provider = _safe_text(status.get("default_provider", "system_tts"))
    return provider or "system_tts"


def _provider_api_url(provider: str) -> str:
    expected_port = {"coqui_tts": 8020, "xtts": 8030}.get(provider)
    if expected_port is None:
        return ""
    status = _load_local_audio_status()
    providers = _safe_dict(status.get("providers", {}))
    raw_url = _safe_text(_safe_dict(providers.get(provider, {})).get("api_url", ""))
    try:
        parsed = urlsplit(raw_url)
        if (
            parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost"}
            or parsed.port != expected_port or parsed.username is not None
            or parsed.password is not None or parsed.path not in {"", "/"}
            or parsed.query or parsed.fragment
        ):
            return ""
    except ValueError:
        return ""
    return raw_url


def _espeak_voice_for_language(language: str) -> str:
    lang = _safe_text(language).lower()
    mapping = {
        "pt": "pt",
        "pt-pt": "pt",
        "pt-br": "pt-br",
        "en": "en",
        "en-us": "en-us",
        "en-gb": "en-gb",
        "es": "es",
        "fr": "fr",
        "de": "de",
        "it": "it",
        "nl": "nl",
    }
    return mapping.get(lang, "en")


def _espeak_command() -> str:
    if shutil.which("espeak"):
        return "espeak"
    if shutil.which("espeak-ng"):
        return "espeak-ng"
    return ""


def _validate_system_tts_runtime() -> str:
    if str(APP_CONFIG.environment or "development").strip().lower() not in {"development", "dev", "test", "testing"}:
        raise RuntimeError("system_tts_development_fallback_only: espeak/espeak-ng nunca é voz final de produção")
    command = _espeak_command()
    if not command:
        raise RuntimeError("tts_runtime_dependency_missing: instalar espeak-ng (fallback de desenvolvimento)")
    return command


def _synthesize_system_tts(text: str, output_path: Path, language: str) -> Dict[str, Any]:
    text = _safe_text(text)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    command = _validate_system_tts_runtime()

    try:
        subprocess.run(
            [
                command,
                "-v",
                _espeak_voice_for_language(language),
                "-w",
                str(output_path),
                text or "Texto vazio.",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception as exc:
        raise RuntimeError("O motor TTS local falhou ao sintetizar o segmento.") from exc

    return {
        "ok": True,
        "provider": "system_tts",
        "file_path": str(output_path),
    }


def _http_post_json(url: str, payload: Dict[str, Any], timeout: int = 600, headers: Dict[str, str] | None = None) -> Dict[str, Any]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json", **(headers or {})},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as res:
        raw = res.read().decode("utf-8")
        return json.loads(raw) if raw else {}


def _synthesize_http_provider(
    provider: str,
    text: str,
    output_path: Path,
    language: str,
    speaker_wav: str = "",
) -> Dict[str, Any]:
    api_url = _provider_api_url(provider)
    if not api_url:
        raise RuntimeError(f"API URL não configurada para {provider}.")

    payload = {
        "text": _safe_text(text),
        "language": _safe_text(language) or "en",
    }

    if provider == "xtts" and _safe_text(speaker_wav):
        payload["speaker_wav"] = prepare_engine_speaker_wav(_safe_text(speaker_wav))

    result = _http_post_json(f"{api_url.rstrip('/')}/synthesize", payload, headers=bearer_auth_headers(provider))
    if not bool(result.get("ok", False)):
        raise RuntimeError(f"Falha no provider {provider}.")
    engine_output = _safe_text(result.get("file_path"))
    if not engine_output:
        raise RuntimeError(f"Provider {provider} não devolveu um caminho de saída.")
    studio_output = move_engine_output_to_studio(engine_output, output_path)

    return {
        "ok": True,
        "provider": provider,
        "file_path": studio_output,
    }


def _wav_has_signal(frames: bytes, sample_width: int) -> bool:
    if not frames:
        return False

    # 8-bit PCM is unsigned and uses 128 as its silence midpoint.
    if sample_width == 1:
        return any(sample != 128 for sample in frames)

    if sample_width not in {2, 3, 4}:
        return False

    return any(
        int.from_bytes(
            frames[offset : offset + sample_width],
            byteorder="little",
            signed=True,
        ) != 0
        for offset in range(0, len(frames), sample_width)
    )


def _read_wav_segment(wav_path: Path) -> Tuple[Any, bytes]:
    try:
        with wave.open(str(wav_path), "rb") as wav_file:
            params = wav_file.getparams()
            if (
                params.nchannels < 1
                or params.sampwidth not in {1, 2, 3, 4}
                or params.framerate < 1
                or params.nframes < 1
                or params.comptype != "NONE"
            ):
                raise RuntimeError(f"Formato WAV não suportado: {wav_path.name}.")

            frames = wav_file.readframes(params.nframes)
    except (EOFError, OSError, wave.Error) as exc:
        raise RuntimeError(f"Ficheiro WAV inválido: {wav_path.name}.") from exc

    expected_bytes = params.nframes * params.nchannels * params.sampwidth
    if len(frames) != expected_bytes:
        raise RuntimeError(f"Segmento WAV incompleto: {wav_path.name}.")

    if not _wav_has_signal(frames, params.sampwidth):
        raise RuntimeError(f"Segmento WAV silencioso: {wav_path.name}.")

    return params, frames


def _merge_wavs(inputs: List[Path], output_path: Path) -> None:
    if not inputs:
        raise ValueError("Não existem segmentos de áudio para combinar.")

    output_path.parent.mkdir(parents=True, exist_ok=True)

    first_params = None
    expected_format = None
    data_chunks = []

    for wav_path in inputs:
        params, frames = _read_wav_segment(wav_path)
        current_format = (
            params.nchannels,
            params.sampwidth,
            params.framerate,
            params.comptype,
        )

        if expected_format is None:
            first_params = params
            expected_format = current_format
        elif current_format != expected_format:
            raise RuntimeError(
                "Os segmentos do audiobook usam formatos WAV incompatíveis."
            )

        data_chunks.append(frames)

    temporary_path = output_path.with_name(
        f".{output_path.name}.{uuid4().hex}.tmp"
    )
    try:
        with wave.open(str(temporary_path), "wb") as out:
            out.setparams(first_params)
            for chunk in data_chunks:
                out.writeframes(chunk)
        temporary_path.replace(output_path)
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise


def _page_text(page: Dict[str, Any]) -> str:
    return _safe_text(page.get("text", ""))


def _story_pages(story: Dict[str, Any]) -> List[Dict[str, Any]]:
    pages = _safe_list(story.get("pages", []))
    if pages:
        return [_safe_dict(page) for page in pages if isinstance(page, dict)]

    raw_text = _safe_text(story.get("raw_text", ""))
    if not raw_text:
        return []

    chunks = [part.strip() for part in raw_text.split("\n") if part.strip()]
    return [
        {
            "pageNumber": index,
            "title": f"Página {index}",
            "text": chunk,
        }
        for index, chunk in enumerate(chunks, start=1)
    ]


def _build_voice_map(audio_cast: Dict[str, Any]) -> Dict[str, str]:
    voice_map: Dict[str, str] = {}

    narrator = _safe_dict(audio_cast.get("narrator", {}))
    narrator_voice_id = _safe_text(narrator.get("voice_sample_id"))
    if narrator_voice_id:
        voice_map["__narrator__"] = narrator_voice_id

    for item in _safe_list(audio_cast.get("characters", [])):
        row = _safe_dict(item)
        name = _safe_text(row.get("name"))
        voice_id = _safe_text(row.get("voice_sample_id"))
        if name and voice_id:
            voice_map[name.lower()] = voice_id

    return voice_map


def _resolve_speaker_wav(voice_sample_id: str) -> str:
    if not voice_sample_id:
        return ""
    voice = get_voice_sample(voice_sample_id)
    if not voice:
        return ""
    return _safe_text(voice.get("file_path"))


def _split_segments(text: str) -> List[Tuple[str, str]]:
    text = _safe_text(text)
    if not text:
        return []

    segments: List[Tuple[str, str]] = []

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        if ":" in line:
            left, right = line.split(":", 1)
            speaker = _safe_text(left)
            speech = _safe_text(right)
            if speaker and speech and len(speaker) <= 40:
                segments.append((speaker, speech))
                continue

        segments.append(("Narrador", line))

    return segments


def build_audiobook(
    story_variants: Dict[str, Dict[str, Any]],
    payload: Dict[str, Any],
) -> Dict[str, Any]:
    project_id = _safe_text(payload.get("project_id", ""))
    project_title = _safe_text(payload.get("project_title", "Projeto")) or "Projeto"
    requested_provider = _safe_text(payload.get("provider", ""))
    speaker_wav = _safe_text(payload.get("speaker_wav", ""))
    audio_cast = _safe_dict(payload.get("audio_cast", {}))

    outputs: Dict[str, Any] = {}
    voice_map = _build_voice_map(audio_cast)

    for language, raw_story in story_variants.items():
        story = _safe_dict(raw_story)
        provider = _resolve_default_provider(requested_provider)
        if provider == "system_tts":
            _validate_system_tts_runtime()

        if provider in {"coqui_tts", "xtts"}:
            ensure_audio_provider_running(provider)

        output_dir = resolve_storage_path("exports", project_id, "audiobooks")
        output_dir.mkdir(parents=True, exist_ok=True)
        language_safe = _safe_name(language)
        base_name = f"{_safe_name(project_title)}_{language_safe}"

        part_paths: List[Path] = []
        pages = _story_pages(story)
        if not pages or not any(_page_text(page) for page in pages):
            raise ValueError(f"A história não contém texto para audiobook ({language}).")

        segment_counter = 0
        providers_used = set()
        fallback_segments: List[int] = []

        for page in pages:
            text = _page_text(page)
            segments = _split_segments(text)

            for speaker_name, segment_text in segments:
                segment_counter += 1
                segment_path = output_dir / f"{base_name}_seg_{segment_counter:04d}.wav"

                resolved_speaker_wav = speaker_wav
                if provider == "xtts":
                    character_voice_id = voice_map.get(speaker_name.lower()) or voice_map.get("__narrator__", "")
                    character_wav = _resolve_speaker_wav(character_voice_id)
                    if character_wav:
                        resolved_speaker_wav = character_wav

                try:
                    if provider == "coqui_tts":
                        synth = _synthesize_http_provider("coqui_tts", segment_text, segment_path, language)
                    elif provider == "xtts":
                        synth = _synthesize_http_provider("xtts", segment_text, segment_path, language, speaker_wav=resolved_speaker_wav)
                    else:
                        synth = _synthesize_system_tts(segment_text, segment_path, language)
                except Exception as provider_error:
                    if provider == "system_tts":
                        raise RuntimeError(
                            f"Falha no TTS do segmento {segment_counter} ({language})."
                        ) from provider_error
                    synth = _synthesize_system_tts(segment_text, segment_path, language)
                    synth["fallback_used"] = True
                    synth["fallback_reason"] = str(provider_error)

                if not bool(synth.get("ok", False)):
                    raise RuntimeError(
                        f"O TTS não validou o segmento {segment_counter} ({language})."
                    )

                providers_used.add(str(synth.get("provider") or provider))
                if bool(synth.get("fallback_used", False)):
                    fallback_segments.append(segment_counter)
                part_paths.append(Path(synth["file_path"]))

        final_path = output_dir / f"{base_name}.wav"
        _merge_wavs(part_paths, final_path)

        outputs[language] = {
            "id": str(uuid4()),
            "type": "audiobook",
            "format": "wav",
            "language": language,
            "title": project_title,
            "provider": next(iter(providers_used)) if len(providers_used) == 1 else "mixed",
            "requested_provider": provider,
            "fallback_used": bool(fallback_segments),
            "fallback_segments": fallback_segments,
            "file_name": final_path.name,
            "file_path": str(final_path),
            "pages_count": len(pages),
            "segments_count": len(part_paths),
            "engine": f"{'+'.join(sorted(providers_used))}-runtime",
            "speaker_wav": speaker_wav if "xtts" in providers_used else "",
            "multi_voice": bool(audio_cast),
            "voice_quality_class": "development_fallback" if "system_tts" in providers_used else "provider_output_unverified",
            "final_voice_eligible": False if "system_tts" in providers_used else None,
        }

    return outputs
