"""Shared helpers for provider-specific video generation tools."""

from __future__ import annotations

import base64
import ipaddress
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from tools.base_tool import ToolResult, ToolStatus


HEYGEN_MAX_DOWNLOAD_BYTES = 512 * 1024 * 1024
HEYGEN_MAX_IMAGE_BYTES = 20 * 1024 * 1024
HEYGEN_DOWNLOAD_HOST_SUFFIXES = (".heygen.ai",)
HEYGEN_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")


class _HeyGenJobStateError(RuntimeError):
    def __init__(self, message: str, *, job_state: str, video_id: str) -> None:
        super().__init__(message)
        self.job_state = job_state
        self.video_id = video_id


def _heygen_failure(
    error: str,
    *,
    submission_state: str,
    job_state: str,
    video_id: str | None = None,
) -> ToolResult:
    data: dict[str, Any] = {
        "provider": "heygen",
        "submission_state": submission_state,
        "job_state": job_state,
        "retry_safe": False,
        "cost_reported": False,
        "actual_cost_usd": None,
        "billing_state": "unknown",
    }
    if video_id is not None:
        data["video_id"] = video_id
    return ToolResult(success=False, error=error, data=data, cost_usd=None)


WAN_VARIANTS = {
    "wan2.1-1.3b": {
        "name": "Wan 2.1 (1.3B)",
        "hf_id": "Wan-AI/Wan2.1-T2V-1.3B-Diffusers",
        "hf_i2v_id": "Wan-AI/Wan2.1-I2V-14B-480P-Diffusers",
        "pipeline_class": "WanPipeline",
        "vram_mb": 8000,
        "quality": "high",
        "speed": "medium",
        "t2v": True,
        "i2v": True,
        "license": "Apache-2.0",
        "default_width": 832,
        "default_height": 480,
        "default_num_frames": 81,
        "fps": 16,
    },
    "wan2.1-14b": {
        "name": "Wan 2.1 (14B)",
        "hf_id": "Wan-AI/Wan2.1-T2V-14B-Diffusers",
        "hf_i2v_id": "Wan-AI/Wan2.1-I2V-14B-480P-Diffusers",
        "pipeline_class": "WanPipeline",
        "vram_mb": 24000,
        "quality": "highest",
        "speed": "slow",
        "t2v": True,
        "i2v": True,
        "license": "Apache-2.0",
        "default_width": 1280,
        "default_height": 720,
        "default_num_frames": 81,
        "fps": 16,
    },
}

HUNYUAN_VARIANTS = {
    "hunyuan-1.5": {
        "name": "HunyuanVideo 1.5",
        "hf_id": "tencent/HunyuanVideo-1.5",
        "pipeline_class": "HunyuanVideoPipeline",
        "vram_mb": 14000,
        "quality": "high",
        "speed": "medium",
        "t2v": True,
        "i2v": True,
        "license": "Apache-2.0",
        "default_width": 848,
        "default_height": 480,
        "default_num_frames": 121,
        "fps": 24,
    },
}

LTX_LOCAL_VARIANTS = {
    "ltx2-local": {
        "name": "LTX-2 (Local)",
        "hf_id": "Lightricks/LTX-2",
        "pipeline_class": "LTXPipeline",
        "vram_mb": 12000,
        "quality": "high",
        "speed": "medium",
        "t2v": True,
        "i2v": True,
        "license": "LTX-2-Community",
        "default_width": 768,
        "default_height": 512,
        "default_num_frames": 121,
        "fps": 30,
    },
}

COGVIDEO_VARIANTS = {
    "cogvideo-5b": {
        "name": "CogVideoX 1.5 (5B)",
        "hf_id": "THUDM/CogVideoX-5b",
        "pipeline_class": "CogVideoXPipeline",
        "vram_mb": 12000,
        "quality": "medium",
        "speed": "medium",
        "t2v": True,
        "i2v": True,
        "license": "Apache-2.0",
        "default_width": 720,
        "default_height": 480,
        "default_num_frames": 49,
        "fps": 8,
    },
    "cogvideo-2b": {
        "name": "CogVideoX (2B)",
        "hf_id": "THUDM/CogVideoX-2b",
        "pipeline_class": "CogVideoXPipeline",
        "vram_mb": 6000,
        "quality": "medium",
        "speed": "fast",
        "t2v": True,
        "i2v": False,
        "license": "Apache-2.0",
        "default_width": 720,
        "default_height": 480,
        "default_num_frames": 49,
        "fps": 8,
    },
}

LTX2_FRAME_COUNTS = {
    "1s": 25,
    "2s": 49,
    "3s": 73,
    "4s": 97,
    "5s": 121,
    "6.7s": 161,
    "8s": 193,
}


def get_torch_device() -> str:
    """Return best available torch device: cuda > mps (Apple Silicon Metal) > cpu.

    Priority order:
      1. cuda  — NVIDIA GPU (fastest for most diffusion models)
      2. mps   — Apple Silicon Metal (M1/M2/M3/M4/M5, macOS >= 12.3)
      3. cpu   — fallback, always available but slow

    MPS detection is guarded for torch builds that lack ``torch.backends.mps``
    (e.g. older pip wheels or Linux builds).  We check both build-time support
    (``is_built()``) and runtime availability (``is_available()``).
    """
    try:
        import torch as _torch  # noqa: PLC0415
    except ImportError:
        return "cpu"
    if _torch.cuda.is_available():
        return "cuda"
    # Guard: torch.backends.mps may not exist on older/non-macOS builds
    try:
        mps_backend = getattr(_torch, "backends", None)
        mps_backend = getattr(mps_backend, "mps", None) if mps_backend else None
        if mps_backend is not None:
            # Check build-time support first, then runtime availability
            is_built = getattr(mps_backend, "is_built", lambda: True)()
            is_available = getattr(mps_backend, "is_available", lambda: False)()
            if is_built and is_available:
                return "mps"
    except Exception:
        pass
    return "cpu"


def local_generation_enabled() -> bool:
    return os.environ.get("VIDEO_GEN_LOCAL_ENABLED", "").lower() in {"true", "1", "yes"}


def local_generation_status() -> ToolStatus:
    if not local_generation_enabled():
        return ToolStatus.UNAVAILABLE
    try:
        import diffusers  # noqa: F401
        import torch  # noqa: F401
    except ImportError:
        return ToolStatus.UNAVAILABLE
    return ToolStatus.AVAILABLE


def local_install_instructions() -> str:
    return (
        "Enable local video generation and install the diffusers stack:\n"
        "  export VIDEO_GEN_LOCAL_ENABLED=true\n"
        "  uv pip install diffusers transformers accelerate torch pillow requests\n"
        "\n"
        "GPU support — pick what matches your hardware:\n"
        "  NVIDIA CUDA    — works out of the box with the above\n"
        "  Apple Silicon (MPS, macOS >= 12.3) — works out of the box; no extra build\n"
        "  CPU fallback   — slow but functional on any machine\n"
        "\n"
        "VRAM profile: see the selected tool's resource_profile for minimum VRAM."
    )


def estimate_quality_cost(quality: str) -> float:
    if quality == "highest":
        return 0.50
    if quality == "high":
        return 0.35
    if quality == "low":
        return 0.15
    return 0.20


def estimate_speed_runtime(speed: str) -> float:
    return {"fastest": 30.0, "fast": 60.0, "medium": 120.0, "slow": 300.0}.get(speed, 120.0)


def estimate_local_runtime(speed: str) -> float:
    return {"fast": 120.0, "medium": 240.0, "slow": 600.0}.get(speed, 240.0)


def load_diffusers_pipeline(pipeline_class: str, model_id: str, enable_offload: bool):
    import diffusers
    import torch

    pipeline_map = {
        "WanPipeline": "WanPipeline",
        "HunyuanVideoPipeline": "HunyuanVideoPipeline",
        "LTXPipeline": "LTXPipeline",
        "CogVideoXPipeline": "CogVideoXPipeline",
    }
    pipeline_name = pipeline_map.get(pipeline_class, pipeline_class)
    pipeline_class_obj = getattr(diffusers, pipeline_name)

    device = get_torch_device()
    # bfloat16 is only reliable on CUDA; MPS uses float16 for inference,
    # CPU must use float32 (float16 is emulated and unreliable on CPU)
    if device == "cuda" and torch.cuda.is_bf16_supported():
        dtype = torch.bfloat16
    elif device == "cpu":
        dtype = torch.float32
    else:
        dtype = torch.float16

    pipeline = pipeline_class_obj.from_pretrained(model_id, torch_dtype=dtype)

    if enable_offload:
        if device == "cuda":
            pipeline.enable_model_cpu_offload()
        else:
            # enable_model_cpu_offload() is CUDA-only; fall back to direct device placement
            pipeline = pipeline.to(device)
    else:
        pipeline = pipeline.to(device)

    if hasattr(pipeline, "enable_attention_slicing"):
        pipeline.enable_attention_slicing()

    if hasattr(pipeline, "vae") and pipeline.vae is not None:
        if hasattr(pipeline.vae, "enable_tiling"):
            pipeline.vae.enable_tiling()
        if hasattr(pipeline.vae, "enable_slicing"):
            pipeline.vae.enable_slicing()
    return pipeline


def load_reference_image(inputs: dict[str, Any], width: int, height: int):
    from io import BytesIO

    import requests
    from PIL import Image

    ref_path = inputs.get("reference_image_path")
    ref_url = inputs.get("reference_image_url")

    if ref_path:
        image = Image.open(ref_path).convert("RGB")
    elif ref_url:
        response = requests.get(ref_url, timeout=60)
        response.raise_for_status()
        image = Image.open(BytesIO(response.content)).convert("RGB")
    else:
        return ToolResult(
            success=False,
            error="image_to_video requires reference_image_url or reference_image_path",
        )

    return image.resize((width, height), Image.LANCZOS)


def generate_local_video(
    *,
    tool_name: str,
    variants: dict[str, dict[str, Any]],
    default_variant: str,
    inputs: dict[str, Any],
) -> ToolResult:
    import torch
    from diffusers.utils import export_to_video

    variant = inputs.get("model_variant", default_variant)
    if variant not in variants:
        return ToolResult(
            success=False,
            error=f"Unknown model_variant: {variant}. Available: {', '.join(sorted(variants))}",
        )

    meta = variants[variant]
    prompt = inputs["prompt"]
    operation = inputs.get("operation", "text_to_video")
    seed = inputs.get("seed")
    enable_offload = inputs.get("enable_model_offload", True)

    if operation == "image_to_video" and not meta.get("i2v"):
        return ToolResult(
            success=False,
            error=f"{meta['name']} does not support image_to_video.",
        )

    width = inputs.get("width", meta["default_width"])
    height = inputs.get("height", meta["default_height"])
    num_frames = inputs.get("num_frames", meta["default_num_frames"])
    fps = meta["fps"]
    model_id = meta.get("hf_i2v_id") if operation == "image_to_video" and meta.get("hf_i2v_id") else meta["hf_id"]
    pipeline = load_diffusers_pipeline(meta["pipeline_class"], model_id, enable_offload)

    generation_args: dict[str, Any] = {
        "prompt": prompt,
        "num_frames": num_frames,
        "width": width,
        "height": height,
        "num_inference_steps": inputs.get("num_inference_steps", 30),
    }
    if seed is not None:
        generation_args["generator"] = torch.Generator(device="cpu").manual_seed(seed)
    if operation == "image_to_video":
        image = load_reference_image(inputs, width, height)
        if isinstance(image, ToolResult):
            return image
        generation_args["image"] = image
    if meta["pipeline_class"] == "CogVideoXPipeline":
        generation_args["negative_prompt"] = "worst quality, low quality, blurry, distorted, watermark"

    output = pipeline(**generation_args)
    frames = output.frames[0] if hasattr(output, "frames") else output.images

    output_path = Path(inputs.get("output_path", f"{tool_name}_{variant}.mp4"))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    export_to_video(frames, str(output_path), fps=fps)

    return ToolResult(
        success=True,
        data={
            "provider": tool_name,
            "model_variant": variant,
            "provider_name": meta["name"],
            "mode": "local",
            "prompt": prompt,
            "model_id": model_id,
            "width": width,
            "height": height,
            "num_frames": num_frames,
            "fps": fps,
            "duration_seconds": round(num_frames / fps, 2),
            "operation": operation,
            "output": str(output_path),
            "format": "mp4",
            "license": meta["license"],
            **probe_output(output_path),
        },
        artifacts=[str(output_path)],
        seed=seed,
        model=model_id,
    )


def poll_heygen(video_id: str, api_key: str, timeout: int = 600) -> dict[str, Any]:
    import requests

    headers = {"x-api-key": api_key}
    url = f"https://api.heygen.com/v3/videos/{video_id}"
    deadline = time.time() + timeout
    interval = 5.0

    while time.time() < deadline:
        try:
            response = requests.get(
                url,
                headers=headers,
                timeout=30,
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            raise _HeyGenJobStateError(
                "HeyGen status request failed; job state is unknown.",
                job_state="unknown",
                video_id=video_id,
            ) from exc
        if 300 <= response.status_code < 400:
            raise _HeyGenJobStateError(
                "HeyGen status request returned a redirect; job state is unknown.",
                job_state="unknown",
                video_id=video_id,
            )
        if response.status_code >= 400:
            raise _HeyGenJobStateError(
                "HeyGen status request failed; job state is unknown.",
                job_state="unknown",
                video_id=video_id,
            )
        try:
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
                raise TypeError("invalid HeyGen status response shape")
            data = payload["data"]
        except (requests.RequestException, TypeError, ValueError) as exc:
            raise _HeyGenJobStateError(
                "HeyGen status response was invalid; job state is unknown.",
                job_state="unknown",
                video_id=video_id,
            ) from exc
        status = data.get("status", "")

        if status == "completed":
            if data.get("video_url"):
                return data
            raise _HeyGenJobStateError(
                "HeyGen completed without a video_url.",
                job_state="completed",
                video_id=video_id,
            )

        if status == "failed":
            failure_code = data.get("failure_code")
            if isinstance(failure_code, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", failure_code):
                raise _HeyGenJobStateError(
                    f"HeyGen generation failed (code={failure_code}).",
                    job_state="failed",
                    video_id=video_id,
                )
            raise _HeyGenJobStateError(
                "HeyGen generation failed.",
                job_state="failed",
                video_id=video_id,
            )
        if status not in {"pending", "processing"}:
            raise _HeyGenJobStateError(
                "HeyGen returned an unsupported video status; job state is unknown.",
                job_state="unknown",
                video_id=video_id,
            )

        time.sleep(min(interval, max(0.0, deadline - time.time())))
        interval = min(interval * 1.2, 30.0)

    raise _HeyGenJobStateError(
        "HeyGen generation is still pending; resume polling with video_id.",
        job_state="pending",
        video_id=video_id,
    )


def _is_valid_video(path: Path) -> bool:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe or not path.is_file() or path.stat().st_size == 0:
        return False
    try:
        completed = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-show_entries",
                "stream=codec_type",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
            shell=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return completed.returncode == 0 and "video" in completed.stdout.splitlines()


def _is_safe_https_url(
    value: Any,
    *,
    allowed_host_suffixes: tuple[str, ...] | None = None,
) -> bool:
    if not isinstance(value, str):
        return False
    try:
        parsed = urlsplit(value)
        hostname_value = parsed.hostname
        port_value = parsed.port
    except ValueError:
        return False
    if parsed.scheme != "https" or not hostname_value or parsed.username or parsed.password:
        return False
    if port_value is not None and not 1 <= port_value <= 65535:
        return False
    hostname = hostname_value.lower().rstrip(".")
    if not hostname:
        return False
    if hostname == "localhost" or hostname.endswith((".localhost", ".local")):
        return False
    if allowed_host_suffixes is not None and not any(
        hostname == suffix.removeprefix(".") or hostname.endswith(suffix)
        for suffix in allowed_host_suffixes
    ):
        return False
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        # POSIX resolvers also accept legacy IPv4 spellings (127.1, one-part
        # decimal, hex, and octal). Canonicalize numeric-looking hosts without
        # performing DNS so those forms receive the same global-address check.
        if not re.fullmatch(r"(?:0[xX][0-9A-Fa-f]+|[0-9.]+)", hostname):
            return True
        try:
            address = ipaddress.ip_address(socket.inet_aton(hostname))
        except OSError:
            return False
    return address.is_global


def upload_image_fal(image_path: str) -> str:
    """Upload a local image to fal.ai storage and return a public URL."""
    import requests

    api_key = os.environ.get("FAL_KEY") or os.environ.get("FAL_AI_API_KEY")
    if not api_key:
        raise RuntimeError("FAL_KEY or FAL_AI_API_KEY required for image upload")

    path = Path(image_path)
    if not path.exists():
        raise FileNotFoundError(f"Image not found: {image_path}")

    suffix = path.suffix.lower()
    content_type = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp"}.get(
        suffix.lstrip("."), "image/png"
    )

    # Initiate upload
    init_resp = requests.post(
        "https://rest.alpha.fal.ai/storage/upload/initiate",
        headers={"Authorization": f"Key {api_key}", "Content-Type": "application/json"},
        json={"content_type": content_type, "file_name": path.name},
        timeout=30,
    )
    init_resp.raise_for_status()
    data = init_resp.json()

    # Upload file content
    put_resp = requests.put(
        data["upload_url"],
        headers={"Content-Type": content_type},
        data=path.read_bytes(),
        timeout=60,
    )
    put_resp.raise_for_status()

    return data["file_url"]


def generate_heygen_video(inputs: dict[str, Any]) -> ToolResult:
    """Run the HeyGen operation behind a total, state-preserving boundary."""
    state: dict[str, str | None] = {
        "submission_state": "not_submitted",
        "job_state": "not_created",
        "video_id": None,
    }
    try:
        return _generate_heygen_video(inputs, state)
    except Exception:
        submitted = state["submission_state"] != "not_submitted"
        return _heygen_failure(
            (
                "HeyGen video generation failed after submission without a provider-safe result."
                if submitted
                else "HeyGen video generation failed without a provider-safe result."
            ),
            submission_state=str(state["submission_state"]),
            job_state=str(state["job_state"]),
            video_id=state["video_id"],
        )


def _generate_heygen_video(
    inputs: dict[str, Any],
    state: dict[str, str | None],
) -> ToolResult:
    import requests

    if inputs.get("paid_call_approved") is not True:
        return ToolResult(success=False, error="HeyGen generation requires paid_call_approved=true.")
    if inputs.get("unmetered_cost_acknowledged") is not True:
        return ToolResult(
            success=False,
            error="HeyGen generation requires unmetered_cost_acknowledged=true.",
        )
    if "expected_cost_usd" in inputs:
        return ToolResult(
            success=False,
            error=(
                "HeyGen does not accept expected_cost_usd because it cannot enforce a dollar ceiling; "
                "use unmetered_cost_acknowledged=true."
            ),
        )

    def clean_text(key: str, *, max_length: int = 2048) -> tuple[str | None, str | None]:
        value = inputs.get(key)
        if value is None:
            return None, None
        if not isinstance(value, str) or not value.strip():
            if key == "script":
                return None, "HeyGen script must contain non-whitespace text."
            return None, f"HeyGen {key} is invalid."
        cleaned = value.strip()
        if len(cleaned) > max_length:
            return None, f"HeyGen {key} is invalid."
        return cleaned, None

    cleaned: dict[str, str | None] = {}
    for key, max_length in (
        ("script", 20_000),
        ("audio_url", 4096),
        ("audio_asset_id", 128),
        ("avatar_id", 128),
        ("reference_image_url", 4096),
        ("reference_image_path", 4096),
        ("image_asset_id", 128),
        ("voice_id", 128),
        ("motion_prompt", 2048),
        ("prompt", 2048),
        ("title", 256),
        ("resolution", 16),
        ("aspect_ratio", 16),
    ):
        value, error = clean_text(key, max_length=max_length)
        if error is not None:
            return ToolResult(success=False, error=error)
        cleaned[key] = value

    avatar_id = cleaned["avatar_id"]
    ref_url = cleaned["reference_image_url"]
    ref_path = cleaned["reference_image_path"]
    image_asset_id = cleaned["image_asset_id"]
    for key, value in (
        ("avatar_id", avatar_id),
        ("image_asset_id", image_asset_id),
        ("audio_asset_id", cleaned["audio_asset_id"]),
        ("voice_id", cleaned["voice_id"]),
    ):
        if value is not None and HEYGEN_ID_PATTERN.fullmatch(value) is None:
            return ToolResult(success=False, error=f"HeyGen {key} is invalid.")
    if ref_url is not None and not _is_safe_https_url(ref_url):
        return ToolResult(
            success=False,
            error="HeyGen reference_image_url must be a valid HTTPS URL.",
        )

    visual_sources = [value for value in (avatar_id, ref_url, ref_path, image_asset_id) if value]
    if len(visual_sources) != 1:
        return ToolResult(
            success=False,
            error="HeyGen requires exactly one visual source: avatar_id, reference_image_url, reference_image_path, or image_asset_id.",
        )

    script = cleaned["script"]
    audio_url = cleaned["audio_url"]
    audio_asset_id = cleaned["audio_asset_id"]
    if audio_url is not None and not _is_safe_https_url(audio_url):
        return ToolResult(success=False, error="HeyGen audio_url must be a valid HTTPS URL.")
    audio_sources = [value for value in (script, audio_url, audio_asset_id) if value]
    if len(audio_sources) != 1:
        return ToolResult(
            success=False,
            error="HeyGen requires exactly one audio source: script, audio_url, or audio_asset_id.",
        )
    if not avatar_id and script and not cleaned["voice_id"]:
        return ToolResult(success=False, error="HeyGen image videos require voice_id when script is used.")

    aspect_ratio = cleaned["aspect_ratio"] or "16:9"
    if aspect_ratio not in {"16:9", "9:16", "4:5", "5:4", "1:1", "auto"}:
        return ToolResult(success=False, error="HeyGen aspect_ratio is invalid.")
    resolution = cleaned["resolution"]
    if resolution is not None and resolution not in {"720p", "1080p", "4k"}:
        return ToolResult(success=False, error="HeyGen resolution is invalid.")

    requested_output_path = inputs.get("output_path")
    if requested_output_path is None:
        return ToolResult(
            success=False,
            error="HeyGen requires an explicit output_path before submission.",
        )
    if not isinstance(requested_output_path, str) or not requested_output_path.strip():
        return ToolResult(success=False, error="HeyGen output_path must target a regular file.")
    output_candidate = Path(requested_output_path.strip())
    if output_candidate.is_symlink() or (output_candidate.exists() and not output_candidate.is_file()):
        return ToolResult(success=False, error="HeyGen output_path must target a regular file.")
    preflight_path: Path | None = None
    try:
        output_candidate.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            prefix=".heygen-output-preflight.",
            dir=output_candidate.parent,
            delete=False,
        ) as preflight:
            preflight_path = Path(preflight.name)
    except OSError:
        return ToolResult(success=False, error="HeyGen could not prepare the output directory.")
    finally:
        if preflight_path is not None:
            preflight_path.unlink(missing_ok=True)

    api_key = os.environ.get("HEYGEN_API_KEY")
    if not api_key:
        return ToolResult(success=False, error="HEYGEN_API_KEY not set.")

    motion_prompt = cleaned["motion_prompt"] or cleaned["prompt"]
    request_payload: dict[str, Any] = {
        "type": "avatar" if avatar_id else "image",
        "aspect_ratio": aspect_ratio,
        "output_format": "mp4",
    }
    if avatar_id:
        request_payload["avatar_id"] = avatar_id
    elif ref_url:
        request_payload["image"] = {"type": "url", "url": ref_url}
    elif image_asset_id:
        request_payload["image"] = {"type": "asset_id", "asset_id": image_asset_id}
    else:
        if ref_path is None:
            return ToolResult(success=False, error="HeyGen reference_image_path is invalid.")
        path = Path(ref_path)
        if path.is_symlink() or not path.is_file():
            return ToolResult(success=False, error="HeyGen reference_image_path was not found.")
        try:
            image_size = path.stat().st_size
        except OSError:
            return ToolResult(success=False, error="HeyGen reference_image_path could not be inspected.")
        if image_size <= 0 or image_size > HEYGEN_MAX_IMAGE_BYTES:
            return ToolResult(success=False, error="HeyGen reference_image_path exceeds the supported size.")
        try:
            from PIL import Image

            with Image.open(path) as image:
                image_format = image.format
                image.verify()
            media_type = {
                "JPEG": "image/jpeg",
                "PNG": "image/png",
                "WEBP": "image/webp",
            }.get(image_format or "")
            if media_type is None:
                raise ValueError("unsupported image format")
            image_data = path.read_bytes()
        except Exception:
            return ToolResult(
                success=False,
                error="HeyGen reference_image_path must contain a supported image.",
            )
        request_payload["image"] = {
            "type": "base64",
            "media_type": media_type,
            "data": base64.b64encode(image_data).decode("ascii"),
        }

    for key, value in (
        ("script", script),
        ("audio_url", audio_url),
        ("audio_asset_id", audio_asset_id),
        ("voice_id", cleaned["voice_id"]),
        ("motion_prompt", motion_prompt),
        ("title", cleaned["title"]),
        ("resolution", resolution),
    ):
        if value is not None:
            request_payload[key] = value

    state["submission_state"] = "unknown"
    state["job_state"] = "unknown"
    try:
        response = requests.post(
            "https://api.heygen.com/v3/videos",
            headers={"x-api-key": api_key, "Content-Type": "application/json"},
            json=request_payload,
            timeout=30,
            allow_redirects=False,
        )
    except requests.RequestException:
        return _heygen_failure(
            "HeyGen create request failed; submission status is unknown.",
            submission_state="unknown",
            job_state="unknown",
        )
    if 300 <= response.status_code < 400:
        return _heygen_failure(
            "HeyGen create request returned a redirect; submission status is unknown.",
            submission_state="unknown",
            job_state="unknown",
        )
    if response.status_code >= 500:
        return _heygen_failure(
            "HeyGen create request failed; submission status is unknown.",
            submission_state="unknown",
            job_state="unknown",
        )
    if response.status_code >= 400:
        return _heygen_failure(
            "HeyGen create request was rejected.",
            submission_state="rejected",
            job_state="not_created",
        )
    try:
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, TypeError, ValueError):
        return _heygen_failure(
            "HeyGen create response was invalid; submission status is unknown.",
            submission_state="unknown",
            job_state="unknown",
        )
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
        return _heygen_failure(
            "HeyGen create response was invalid; submission status is unknown.",
            submission_state="unknown",
            job_state="unknown",
        )
    video_id = payload["data"].get("video_id")
    if not isinstance(video_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", video_id):
        return _heygen_failure(
            "HeyGen create response did not include a valid video_id; submission status is unknown.",
            submission_state="unknown",
            job_state="unknown",
        )
    state["submission_state"] = "accepted"
    state["job_state"] = "unknown"
    state["video_id"] = video_id

    try:
        video = poll_heygen(video_id, api_key, timeout=600)
    except _HeyGenJobStateError as exc:
        return _heygen_failure(
            str(exc),
            submission_state="accepted",
            job_state=exc.job_state,
            video_id=exc.video_id,
        )
    except Exception:
        return _heygen_failure(
            "HeyGen polling failed; job state is unknown.",
            submission_state="accepted",
            job_state="unknown",
            video_id=video_id,
        )
    state["job_state"] = "completed"
    video_url = video["video_url"]
    if not _is_safe_https_url(video_url):
        return _heygen_failure(
            "HeyGen completed without a valid HTTPS video_url.",
            submission_state="accepted",
            job_state="completed",
            video_id=video_id,
        )
    if not _is_safe_https_url(
        video_url,
        allowed_host_suffixes=HEYGEN_DOWNLOAD_HOST_SUFFIXES,
    ):
        return _heygen_failure(
            "HeyGen completed without a trusted HTTPS video_url.",
            submission_state="accepted",
            job_state="completed",
            video_id=video_id,
        )
    output_path = output_candidate
    output_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        download = requests.get(
            video_url,
            timeout=120,
            allow_redirects=False,
            stream=True,
        )
    except requests.RequestException:
        return _heygen_failure(
            "HeyGen download request failed for the completed job.",
            submission_state="accepted",
            job_state="completed",
            video_id=video_id,
        )
    if 300 <= download.status_code < 400:
        return _heygen_failure(
            "HeyGen download returned a redirect.",
            submission_state="accepted",
            job_state="completed",
            video_id=video_id,
        )
    if download.status_code >= 400:
        return _heygen_failure(
            "HeyGen download request failed for the completed job.",
            submission_state="accepted",
            job_state="completed",
            video_id=video_id,
        )
    try:
        download.raise_for_status()
    except requests.RequestException:
        return _heygen_failure(
            "HeyGen download request failed for the completed job.",
            submission_state="accepted",
            job_state="completed",
            video_id=video_id,
        )
    raw_content_length = download.headers.get("Content-Length")
    if raw_content_length is not None:
        try:
            content_length = int(raw_content_length)
        except (TypeError, ValueError):
            content_length = None
        if content_length is not None and content_length > HEYGEN_MAX_DOWNLOAD_BYTES:
            return _heygen_failure(
                "HeyGen download exceeded the maximum artifact size.",
                submission_state="accepted",
                job_state="completed",
                video_id=video_id,
            )
    staging_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix=f".{output_path.name}.",
            suffix=".part",
            dir=output_path.parent,
            delete=False,
        ) as staging:
            staging_path = Path(staging.name)
            downloaded_bytes = 0
            for chunk in download.iter_content(chunk_size=1024 * 1024):
                if not chunk:
                    continue
                downloaded_bytes += len(chunk)
                if downloaded_bytes > HEYGEN_MAX_DOWNLOAD_BYTES:
                    return _heygen_failure(
                        "HeyGen download exceeded the maximum artifact size.",
                        submission_state="accepted",
                        job_state="completed",
                        video_id=video_id,
                    )
                staging.write(chunk)
        if not _is_valid_video(staging_path):
            return _heygen_failure(
                "HeyGen download was not a valid video artifact.",
                submission_state="accepted",
                job_state="completed",
                video_id=video_id,
            )
        os.replace(staging_path, output_path)
        staging_path = None
    except requests.RequestException:
        return _heygen_failure(
            "HeyGen download request failed for the completed job.",
            submission_state="accepted",
            job_state="completed",
            video_id=video_id,
        )
    except OSError:
        return _heygen_failure(
            "HeyGen could not publish the downloaded video artifact.",
            submission_state="accepted",
            job_state="completed",
            video_id=video_id,
        )
    finally:
        if staging_path is not None:
            staging_path.unlink(missing_ok=True)

    source_type = "avatar" if avatar_id else "image"
    return ToolResult(
        success=True,
        data={
            "provider": "heygen",
            "provider_name": "HeyGen Avatar Video",
            "mode": "api",
            "motion_prompt": motion_prompt,
            "aspect_ratio": aspect_ratio,
            "operation": f"{source_type}_video",
            "video_id": video_id,
            "output": str(output_path),
            "format": "mp4",
            "duration_seconds": video.get("duration"),
            "cost_reported": False,
            "actual_cost_usd": None,
            "billing_state": "unknown",
            "submission_state": "accepted",
            "job_state": "completed",
            "retry_safe": False,
            **probe_output(output_path),
        },
        artifacts=[str(output_path)],
        cost_usd=None,
        model=source_type,
    )


def generate_ltx_modal_video(inputs: dict[str, Any]) -> ToolResult:
    import base64

    import requests

    endpoint_url = os.environ.get("MODAL_LTX2_ENDPOINT_URL")
    if not endpoint_url:
        return ToolResult(success=False, error="MODAL_LTX2_ENDPOINT_URL not set.")

    prompt = inputs["prompt"]
    operation = inputs.get("operation", "text_to_video")
    aspect = inputs.get("aspect_ratio", "16:9")
    width = inputs.get("width")
    height = inputs.get("height")
    if width is None or height is None:
        if aspect == "16:9":
            width, height = 1024, 576
        elif aspect == "9:16":
            width, height = 576, 1024
        else:
            width, height = 512, 512

    num_frames = inputs.get("num_frames", LTX2_FRAME_COUNTS.get(inputs.get("duration_hint", "5s"), 121))
    if (num_frames - 1) % 8 != 0:
        num_frames = ((num_frames - 1) // 8) * 8 + 1

    payload: dict[str, Any] = {
        "prompt": prompt,
        "width": width,
        "height": height,
        "num_frames": num_frames,
        "fps": 24,
        "steps": inputs.get("num_inference_steps", 30),
        "negative_prompt": "worst quality, low quality, blurry, distorted, watermark, text, logo",
    }
    if inputs.get("seed") is not None:
        payload["seed"] = inputs["seed"]

    if operation == "image_to_video":
        ref_path = inputs.get("reference_image_path")
        ref_url = inputs.get("reference_image_url")
        if ref_path:
            payload["input_image"] = base64.b64encode(Path(ref_path).read_bytes()).decode()
        elif ref_url:
            payload["input_image_url"] = ref_url
        else:
            return ToolResult(
                success=False,
                error="image_to_video requires reference_image_url or reference_image_path",
            )

    response = requests.post(endpoint_url, json=payload, timeout=300)
    response.raise_for_status()
    output_path = Path(inputs.get("output_path", "ltx_video_modal.mp4"))
    output_path.parent.mkdir(parents=True, exist_ok=True)

    content_type = response.headers.get("content-type", "")
    if "video" in content_type or "octet-stream" in content_type:
        output_path.write_bytes(response.content)
    else:
        response_payload = response.json()
        video_url = response_payload.get("video_url") or response_payload.get("url")
        if not video_url:
            return ToolResult(success=False, error=f"No video data in response: {response_payload}")
        download = requests.get(video_url, timeout=120)
        download.raise_for_status()
        output_path.write_bytes(download.content)

    return ToolResult(
        success=True,
        data={
            "provider": "ltx-modal",
            "provider_name": "LTX-2 (Modal)",
            "mode": "modal",
            "prompt": prompt,
            "width": width,
            "height": height,
            "num_frames": num_frames,
            "fps": 24,
            "duration_seconds": round(num_frames / 24, 2),
            "operation": operation,
            "output": str(output_path),
            "format": "mp4",
        },
        artifacts=[str(output_path)],
        seed=inputs.get("seed"),
        model="ltx-2",
    )


def probe_output(path: Path) -> dict[str, Any]:
    info: dict[str, Any] = {"file_size_bytes": path.stat().st_size}
    if not shutil.which("ffprobe"):
        return info

    import json

    try:
        proc = subprocess.run(
            [
                "ffprobe",
                "-v",
                "quiet",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if proc.returncode == 0:
            probe = json.loads(proc.stdout)
            fmt = probe.get("format", {})
            info["duration_seconds"] = float(fmt.get("duration", 0))
            info["file_size_mb"] = round(path.stat().st_size / (1024 * 1024), 2)
            for stream in probe.get("streams", []):
                if stream.get("codec_type") == "video":
                    info["video_width"] = int(stream.get("width", 0))
                    info["video_height"] = int(stream.get("height", 0))
                    info["video_codec"] = stream.get("codec_name", "")
                    break
    except Exception:
        pass
    return info
