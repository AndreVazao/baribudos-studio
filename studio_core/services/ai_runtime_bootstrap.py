"""Legacy startup hooks retained as safe no-op compatibility shims.

Local engines must be started through the authenticated and authorized engine
manager API. Application startup must never create engine processes.
"""


def start_stable_diffusion():
    raise RuntimeError("Use the authenticated local-engine-manager API.")


def start_whisper():
    raise RuntimeError("Whisper startup is not exposed outside an authenticated API operation.")


def start_tts():
    raise RuntimeError("Use the authenticated local-audio-engine-manager API.")


def start_all():
    # Kept for older imports; deliberately does not spawn any process.
    return {"ok": True, "started": False, "reason": "explicit_authenticated_api_required"}
