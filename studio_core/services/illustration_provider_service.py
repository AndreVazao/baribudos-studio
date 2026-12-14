from __future__ import annotations

import json
import os
import time
import urllib.parse
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit
from typing import Any, Dict
from uuid import uuid4

from PIL import Image, ImageDraw

from studio_core.core.config import resolve_storage_path
from studio_core.core.storage import read_json
from studio_core.services.local_engine_auth import basic_auth_headers, bearer_auth_headers

DEFAULT_PROVIDER = os.getenv("BARIBUDOS_ILLUSTRATION_PROVIDER", "stable_diffusion").strip() or "stable_diffusion"
DEFAULT_COMFYUI_URL = os.getenv("BARIBUDOS_COMFYUI_URL", "http://127.0.0.1:8188").strip()
DEFAULT_A1111_URL = os.getenv("BARIBUDOS_A1111_URL", "http://127.0.0.1:7860").strip()
LOCAL_AI_STATUS_FILE = "data/local_ai_status.json"


def _safe_dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _safe_text(value: Any) -> str:
    return str(value or "").strip()


def _generated_dir() -> Path:
    path = resolve_storage_path("illustrations", "generated")
    path.mkdir(parents=True, exist_ok=True)
    return path


def _http_json(url: str, payload: Dict[str, Any], timeout: int = 300, headers: Dict[str, str] | None = None) -> Dict[str, Any]:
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


def _http_get_json(url: str, timeout: int = 180, headers: Dict[str, str] | None = None) -> Dict[str, Any]:
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as res:
        raw = res.read().decode("utf-8")
        return json.loads(raw) if raw else {}


def _download_file(url: str, output_path: Path, timeout: int = 300, headers: Dict[str, str] | None = None) -> None:
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as res:
        output_path.write_bytes(res.read())


def _load_local_ai_status() -> Dict[str, Any]:
    return _safe_dict(read_json(LOCAL_AI_STATUS_FILE, {}))


def _provider_url_from_status(provider: str) -> str:
    status = _load_local_ai_status()
    providers = _safe_dict(status.get("providers", {}))

    if provider == "automatic1111":
        return _safe_text(_safe_dict(providers.get("automatic1111", {})).get("api_url")) or DEFAULT_A1111_URL

    if provider == "stable_diffusion":
        return _safe_text(_safe_dict(providers.get("comfyui", {})).get("api_url")) or DEFAULT_COMFYUI_URL

    return ""


def _validated_engine_url(raw_url: str, expected_port: int) -> str:
    value = _safe_text(raw_url)
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme != "http"
            or parsed.hostname not in {"127.0.0.1", "localhost"}
            or parsed.port != expected_port
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError
    except ValueError:
        raise RuntimeError("Local engine URL must use the configured loopback endpoint.") from None
    return value.rstrip("/")


def generate_placeholder_image(prompt: str, output_path: Path) -> None:
    width = 1280
    height = 720

    img = Image.new("RGB", (width, height), (245, 238, 214))
    draw = ImageDraw.Draw(img)

    draw.rectangle((40, 40, width - 40, height - 40), outline=(47, 94, 46), width=6)
    draw.text((80, 80), "Baribudos Studio Placeholder", fill=(47, 94, 46))
    draw.text((80, 160), _safe_text(prompt)[:240], fill=(80, 80, 80))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(output_path)


def generate_local_basic(prompt: str, saga_style: Dict[str, Any] | None = None) -> str:
    raise RuntimeError("local_basic_is_placeholder_not_a_real_illustration_provider")


def _style_to_prompt_suffix(saga_style: Dict[str, Any] | None) -> str:
    style = _safe_dict(saga_style)
    bits = []

    palette = _safe_dict(style.get("palette", {}))
    if palette:
        bits.append(
            "palette "
            f"primary {palette.get('primary', '')}, "
            f"secondary {palette.get('secondary', '')}, "
            f"accent {palette.get('accent', '')}, "
            f"background {palette.get('background', '')}, "
            f"character_base {palette.get('character_base', '')}"
        )

    visual = _safe_dict(style.get("visual", {}))
    if visual:
        for key in ["style", "environment", "lighting", "tone"]:
            text = _safe_text(visual.get(key))
            if text:
                bits.append(f"{key} {text}")

    character_rules = _safe_text(style.get("character_rules"))
    if character_rules:
        bits.append(character_rules)

    return ", ".join(bit for bit in bits if bit).strip()


def _build_final_prompt(prompt: str, saga_style: Dict[str, Any] | None = None) -> str:
    suffix = _style_to_prompt_suffix(saga_style)
    final_prompt = _safe_text(prompt)
    if suffix:
        final_prompt = f"{final_prompt}, {suffix}"
    return final_prompt.strip()


def _comfyui_basic_workflow(prompt: str) -> Dict[str, Any]:
    return {
        "3": {
            "inputs": {
                "seed": int(time.time() * 1000) % 2147483647,
                "steps": 22,
                "cfg": 7,
                "sampler_name": "euler",
                "scheduler": "normal",
                "denoise": 1,
                "model": ["4", 0],
                "positive": ["6", 0],
                "negative": ["7", 0],
                "latent_image": ["5", 0],
            },
            "class_type": "KSampler",
        },
        "4": {
            "inputs": {
                "ckpt_name": "v1-5-pruned-emaonly.safetensors",
            },
            "class_type": "CheckpointLoaderSimple",
        },
        "5": {
            "inputs": {
                "width": 1024,
                "height": 1024,
                "batch_size": 1,
            },
            "class_type": "EmptyLatentImage",
        },
        "6": {
            "inputs": {
                "text": prompt,
                "clip": ["4", 1],
            },
            "class_type": "CLIPTextEncode",
        },
        "7": {
            "inputs": {
                "text": "low quality, blurry, distorted, deformed, extra limbs, bad anatomy, text, watermark",
                "clip": ["4", 1],
            },
            "class_type": "CLIPTextEncode",
        },
        "8": {
            "inputs": {
                "samples": ["3", 0],
                "vae": ["4", 2],
            },
            "class_type": "VAEDecode",
        },
        "9": {
            "inputs": {
                "filename_prefix": "baribudos_studio",
                "images": ["8", 0],
            },
            "class_type": "SaveImage",
        },
    }


def _comfyui_history_image_url(base_url: str, history: Dict[str, Any], prompt_id: str) -> str:
    prompt_data = _safe_dict(history.get(prompt_id, {}))
    outputs = _safe_dict(prompt_data.get("outputs", {}))

    for _, node_output in outputs.items():
        node_dict = _safe_dict(node_output)
        images = node_dict.get("images", [])
        if isinstance(images, list) and images:
            img = _safe_dict(images[0])
            filename = _safe_text(img.get("filename"))
            subfolder = _safe_text(img.get("subfolder"))
            img_type = _safe_text(img.get("type", "output")) or "output"
            if filename:
                query = urllib.parse.urlencode({
                    "filename": filename,
                    "subfolder": subfolder,
                    "type": img_type,
                })
                return f"{base_url}/view?{query}"

    return ""


def generate_comfyui(prompt: str, saga_style: Dict[str, Any] | None = None, base_url: str | None = None) -> str:
    final_prompt = _build_final_prompt(prompt, saga_style=saga_style)
    workflow = _comfyui_basic_workflow(final_prompt)
    comfy_url = _validated_engine_url(_safe_text(base_url) or _provider_url_from_status("stable_diffusion") or DEFAULT_COMFYUI_URL, 8188)
    auth_headers = bearer_auth_headers("comfyui")

    response = _http_json(f"{comfy_url}/prompt", {"prompt": workflow}, headers=auth_headers)
    prompt_id = _safe_text(response.get("prompt_id"))
    if not prompt_id:
        raise RuntimeError("ComfyUI não devolveu prompt_id.")

    started = time.time()
    while time.time() - started < 600:
        time.sleep(2)
        history = _http_get_json(f"{comfy_url}/history/{prompt_id}", headers=auth_headers)
        image_url = _comfyui_history_image_url(comfy_url, history, prompt_id)
        if image_url:
            output_path = _generated_dir() / f"illustration_{uuid4()}.png"
            _download_file(image_url, output_path, headers=auth_headers)
            return str(output_path)

    raise RuntimeError("Timeout à espera da geração ComfyUI.")


def generate_automatic1111(prompt: str, saga_style: Dict[str, Any] | None = None, base_url: str | None = None) -> str:
    final_prompt = _build_final_prompt(prompt, saga_style=saga_style)
    a1111_url = _validated_engine_url(_safe_text(base_url) or _provider_url_from_status("automatic1111") or DEFAULT_A1111_URL, 7860)
    auth_headers = basic_auth_headers("automatic1111")

    payload = {
        "prompt": final_prompt,
        "negative_prompt": "low quality, blurry, distorted, deformed, extra limbs, bad anatomy, text, watermark",
        "steps": 22,
        "cfg_scale": 7,
        "width": 1024,
        "height": 1024,
        "sampler_name": "Euler",
        "batch_size": 1,
        "n_iter": 1,
    }

    response = _http_json(f"{a1111_url}/sdapi/v1/txt2img", payload, timeout=600, headers=auth_headers)
    images = response.get("images", [])
    if not isinstance(images, list) or not images:
        raise RuntimeError("Automatic1111 não devolveu imagens.")

    image_b64 = _safe_text(images[0])
    if not image_b64:
        raise RuntimeError("Automatic1111 devolveu imagem vazia.")

    output_path = _generated_dir() / f"illustration_{uuid4()}.png"
    output_path.write_bytes(__import__("base64").b64decode(image_b64))
    return str(output_path)


def generate_stable_diffusion(prompt: str, saga_style: Dict[str, Any] | None = None) -> str:
    return generate_comfyui(prompt, saga_style=saga_style)


def generate_cloud_openai(prompt: str, saga_style: Dict[str, Any] | None = None) -> str:
    raise RuntimeError("openai_image_provider_not_implemented")


def generate_illustration(
    prompt: str,
    provider: str | None = None,
    saga_style: Dict[str, Any] | None = None
) -> Dict[str, Any]:
    selected_provider = _safe_text(provider or DEFAULT_PROVIDER) or DEFAULT_PROVIDER
    allowed = {"stable_diffusion", "automatic1111", "openai", "local_basic"}

    if selected_provider not in allowed:
        return {
            "id": str(uuid4()),
            "provider": selected_provider,
            "prompt": prompt,
            "ok": False,
            "fallback_used": False,
            "error": "unsupported_illustration_provider",
        }

    try:
        if selected_provider == "stable_diffusion":
            path = generate_stable_diffusion(prompt, saga_style=saga_style)
        elif selected_provider == "automatic1111":
            path = generate_automatic1111(prompt, saga_style=saga_style)
        elif selected_provider == "openai":
            path = generate_cloud_openai(prompt, saga_style=saga_style)
        else:
            path = generate_local_basic(prompt, saga_style=saga_style)

        image_path = Path(_safe_text(path)).expanduser()
        if not image_path.is_file() or image_path.stat().st_size <= 0:
            raise RuntimeError("illustration_provider_returned_missing_or_empty_file")

        # Verify the output is a decodable image before it enters the asset pipeline.
        with Image.open(image_path) as image:
            image.verify()

        return {
            "id": str(uuid4()),
            "provider": selected_provider,
            "prompt": prompt,
            "file_path": str(image_path),
            "ok": True,
            "fallback_used": False,
        }

    except Exception as exc:
        # Never turn a provider outage/configuration error into a fake placeholder.
        return {
            "id": str(uuid4()),
            "provider": selected_provider,
            "prompt": prompt,
            "ok": False,
            "fallback_used": False,
            "error": str(exc),
        }
