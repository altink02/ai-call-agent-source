"""Hardware detection and hardware-aware model selection (spec §4, ADR-008).

The rule the spec is explicit about: *never select a model only because it is strong — it must fit
the hardware.* This module produces a :class:`HardwareProfile` and answers "can this model run
here, and how many concurrent calls can this box sustain?".

Implemented without psutil so the dev-lite profile needs no extra native dependency.
"""

from __future__ import annotations

import ctypes
import enum
import logging
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger(__name__)


class HardwareProfile(str, enum.Enum):
    CPU_ONLY = "cpu-only"
    GPU_6_8GB = "gpu-6-8"
    GPU_12_16GB = "gpu-12-16"
    GPU_HIGH = "gpu-high"
    CLUSTER = "cluster"


class GpuVendor(str, enum.Enum):
    NONE = "none"
    NVIDIA = "nvidia"
    AMD = "amd"
    APPLE = "apple"
    INTEL = "intel"


@dataclass(slots=True)
class GpuInfo:
    vendor: GpuVendor = GpuVendor.NONE
    name: str = "none"
    vram_gb: float = 0.0
    driver: str | None = None
    cuda_capability: str | None = None

    @property
    def usable_for_inference(self) -> bool:
        return self.vendor is GpuVendor.NVIDIA and self.vram_gb >= 4.0


@dataclass(slots=True)
class HardwareReport:
    os_name: str
    os_version: str
    arch: str
    cpu_name: str
    cpu_cores: int
    cpu_threads: int
    ram_total_gb: float
    ram_available_gb: float
    disk_free_gb: float
    disk_total_gb: float
    gpus: list[GpuInfo] = field(default_factory=list)
    #: False when ``cpu_cores`` is really the logical count because physical cores could not be
    #: probed. Consumers that display the figure should say "cores (est.)" in that case.
    cpu_cores_exact: bool = True
    profile: HardwareProfile = HardwareProfile.CPU_ONLY
    #: Human-readable reasons the machine is below a comfortable baseline. Shown in the UI.
    warnings: list[str] = field(default_factory=list)
    #: Measured concurrency ceiling used to cap campaigns and the UI.
    recommended_concurrent_calls: int = 1

    def to_dict(self) -> dict:
        data = asdict(self)
        data["profile"] = self.profile.value
        for gpu in data["gpus"]:
            gpu["vendor"] = (
                gpu["vendor"].value if hasattr(gpu["vendor"], "value") else gpu["vendor"]
            )
        return data

    @property
    def best_gpu(self) -> GpuInfo:
        if not self.gpus:
            return GpuInfo()
        return max(self.gpus, key=lambda g: g.vram_gb)


# --------------------------------------------------------------------------------------
# Primitive probes
# --------------------------------------------------------------------------------------


def _total_ram_gb() -> tuple[float, float]:
    """Return ``(total_gb, available_gb)``."""
    if sys.platform == "win32":

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        try:
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
            return (
                round(stat.ullTotalPhys / 1024**3, 2),
                round(stat.ullAvailPhys / 1024**3, 2),
            )
        except Exception:
            logger.debug("GlobalMemoryStatusEx failed", exc_info=True)

    try:
        meminfo = Path("/proc/meminfo").read_text(encoding="utf-8")
        values: dict[str, float] = {}
        for line in meminfo.splitlines():
            key, _, rest = line.partition(":")
            values[key.strip()] = float(rest.strip().split()[0])
        return (
            round(values.get("MemTotal", 0) / 1024**2, 2),
            round(values.get("MemAvailable", 0) / 1024**2, 2),
        )
    except Exception:
        return (0.0, 0.0)


def _cpu_name() -> str:
    if sys.platform == "win32":
        return os.environ.get("PROCESSOR_IDENTIFIER", platform.processor() or "unknown")
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            if line.lower().startswith("model name"):
                return line.split(":", 1)[1].strip()
    except Exception:
        pass
    return platform.processor() or platform.machine() or "unknown"


def _physical_cores(logical: int) -> tuple[int, bool]:
    """Best-effort physical core count. Returns ``(cores, is_exact)``.

    ``os.cpu_count()`` returns **logical** CPUs. On a 2-core/4-thread laptop that is 4, and
    reporting 4 physical cores overstates the machine's capacity. This matters because the report
    is shown to operators and used for capacity planning.

    ``psutil`` is not a dependency of this module by design (see the module docstring), so it is
    used only when it happens to be importable. Otherwise fall back to an OS query, and if that
    fails, report the logical count and say so rather than silently inventing a number.
    """
    try:
        # Optional dependency, deliberately not required (see the module docstring).
        import psutil

        physical = psutil.cpu_count(logical=False)
        if physical:
            return int(physical), True
    except Exception:
        pass

    if sys.platform == "win32":
        exe = shutil.which("wmic")
        if exe:
            try:
                out = subprocess.run(
                    [exe, "cpu", "get", "NumberOfCores", "/value"],
                    capture_output=True,
                    text=True,
                    timeout=8,
                    check=False,
                )
                # wmic prints "NumberOfCores=2" (possibly several, one per socket).
                total = 0
                for line in out.stdout.splitlines():
                    if "=" in line:
                        value = line.split("=", 1)[1].strip()
                        if value.isdigit():
                            total += int(value)
                if total > 0:
                    return total, True
            except Exception:
                pass

    # Could not determine it. Reporting the logical count is wrong but it is the honest fallback
    # as long as the caller marks it as inexact.
    return logical, False


def _probe_nvidia() -> GpuInfo | None:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        out = subprocess.run(
            [
                exe,
                "--query-gpu=name,memory.total,driver_version,compute_cap",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        if out.returncode != 0 or not out.stdout.strip():
            return None
        first = out.stdout.strip().splitlines()[0]
        parts = [p.strip() for p in first.split(",")]
        return GpuInfo(
            vendor=GpuVendor.NVIDIA,
            name=parts[0],
            vram_gb=round(float(parts[1]) / 1024, 2) if len(parts) > 1 else 0.0,
            driver=parts[2] if len(parts) > 2 else None,
            cuda_capability=parts[3] if len(parts) > 3 else None,
        )
    except Exception:
        logger.debug("nvidia-smi probe failed", exc_info=True)
        return None


def _probe_gpus() -> list[GpuInfo]:
    gpus: list[GpuInfo] = []
    nvidia = _probe_nvidia()
    if nvidia:
        gpus.append(nvidia)

    if not gpus and sys.platform == "darwin" and platform.machine() == "arm64":
        gpus.append(GpuInfo(vendor=GpuVendor.APPLE, name="Apple Silicon (unified memory)"))

    if not gpus and sys.platform == "win32":
        # Best-effort: surface the integrated adapter so the UI can explain *why* there is no
        # GPU acceleration, instead of just showing "none".
        try:
            out = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "(Get-CimInstance Win32_VideoController).Name -join '|'",
                ],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            names = [n.strip() for n in out.stdout.strip().split("|") if n.strip()]
            for name in names:
                vendor = GpuVendor.NONE
                lowered = name.lower()
                if "nvidia" in lowered:
                    vendor = GpuVendor.NVIDIA
                elif "amd" in lowered or "radeon" in lowered:
                    vendor = GpuVendor.AMD
                elif "intel" in lowered:
                    vendor = GpuVendor.INTEL
                gpus.append(GpuInfo(vendor=vendor, name=name, vram_gb=0.0))
        except Exception:
            logger.debug("windows GPU probe failed", exc_info=True)

    return gpus


def _disk(path: Path) -> tuple[float, float]:
    try:
        usage = shutil.disk_usage(path if path.exists() else Path.cwd())
        return (round(usage.free / 1024**3, 1), round(usage.total / 1024**3, 1))
    except Exception:
        return (0.0, 0.0)


# --------------------------------------------------------------------------------------
# Profile resolution
# --------------------------------------------------------------------------------------


def _resolve_profile(report: HardwareReport) -> tuple[HardwareProfile, list[str], int]:
    warnings: list[str] = []
    gpu = report.best_gpu

    if not report.cpu_cores_exact:
        warnings.append(
            f"Physical core count could not be determined; {report.cpu_cores} is the logical "
            "processor count and overstates the machine. Install psutil for an exact figure."
        )
    if report.cpu_threads <= 4 or report.ram_total_gb < 12:
        warnings.append(
            f"Only {report.cpu_threads} threads and {report.ram_total_gb:.1f} GB RAM detected. "
            "Local LLM + STT + TTS will not run at conversational latency on this machine."
        )
    if report.ram_available_gb < 2.0:
        warnings.append(
            f"Only {report.ram_available_gb:.1f} GB RAM currently free — close other applications "
            "before starting local models."
        )
    if report.disk_free_gb < 20:
        warnings.append(
            f"Only {report.disk_free_gb:.1f} GB free disk. Model downloads need 10-30 GB."
        )

    if gpu.vendor is GpuVendor.NVIDIA:
        if gpu.vram_gb >= 24:
            return HardwareProfile.GPU_HIGH, warnings, 8
        if gpu.vram_gb >= 12:
            return HardwareProfile.GPU_12_16GB, warnings, 5
        if gpu.vram_gb >= 6:
            return HardwareProfile.GPU_6_8GB, warnings, 3
        warnings.append(
            f"GPU {gpu.name} has only {gpu.vram_gb:.1f} GB VRAM — below the 6 GB floor for GPU "
            "inference. Falling back to CPU."
        )

    if not gpu.usable_for_inference:
        if gpu.vendor is GpuVendor.INTEL:
            warnings.append(
                f"GPU {gpu.name} is an integrated Intel adapter with no CUDA support — it cannot "
                "accelerate LLM/STT/TTS inference."
            )
        elif gpu.vendor is GpuVendor.NONE:
            warnings.append("No discrete GPU detected — CPU inference only.")

    # CPU-only ceiling. A rough but honest heuristic: each concurrent call needs ~1.5 threads of
    # sustained headroom plus ~1.5 GB RAM for the smallest usable model stack.
    by_threads = max(1, report.cpu_threads // 4)
    by_ram = max(1, int((report.ram_total_gb - 3.0) // 1.5))
    concurrency = max(1, min(by_threads, by_ram))
    return HardwareProfile.CPU_ONLY, warnings, concurrency


@lru_cache(maxsize=1)
def detect_hardware() -> HardwareReport:
    """Probe the machine once per process and cache the result."""
    total_ram, avail_ram = _total_ram_gb()
    free_disk, total_disk = _disk(Path.cwd())

    # os.cpu_count() is the LOGICAL processor count. Physical cores need a separate probe; on a
    # 2-core/4-thread CPU the two differ by 2x, and reporting logical as physical overstates the
    # machine. `cpu_threads` is what the profile heuristic uses, and that one really is logical.
    logical = os.cpu_count() or 1
    physical, cores_exact = _physical_cores(logical)

    report = HardwareReport(
        os_name=platform.system(),
        os_version=platform.version(),
        arch=platform.machine(),
        cpu_name=_cpu_name(),
        cpu_cores=physical,
        cpu_threads=logical,
        cpu_cores_exact=cores_exact,
        ram_total_gb=total_ram,
        ram_available_gb=avail_ram,
        disk_free_gb=free_disk,
        disk_total_gb=total_disk,
        gpus=_probe_gpus(),
    )

    profile, warnings, concurrency = _resolve_profile(report)
    report.profile = profile
    report.warnings = warnings
    report.recommended_concurrent_calls = concurrency
    return report


# --------------------------------------------------------------------------------------
# Model fit
# --------------------------------------------------------------------------------------


@dataclass(slots=True)
class ModelFit:
    model_key: str
    fits: bool
    reason: str
    recommended_quantisation: str | None = None


@dataclass(frozen=True, slots=True)
class ModelRequirement:
    """Approximate resident memory a model needs to be usable at a practical quantisation.

    These are **estimates, not measurements**, and the wording used to justify a verdict says so.
    The basis for each figure is stated in the docstring of `MODEL_REQUIREMENTS`. Nothing here is
    a substitute for benchmarking the actual model on the actual machine — that is what
    `benchmark_latency_ms` on `ModelConfig` is for.

    Why this table exists at all: `check_model_fit` originally took the requirement as a parameter,
    and the seeder passed `0.0` with a comment claiming this module "owns that knowledge". It did
    not. With both thresholds at zero the function fell through to `ModelFit(..., True, "fits")`
    for every model, so a 7.7 GB two-core laptop was reported as able to run a 70B model. A fit
    check that cannot return "no" is worse than no fit check, because it looks like a verdict.
    """

    ram_gb: float
    vram_gb: float = 0.0


#: Per-model memory requirements, keyed by the `model_key` used in `app.core.licensing`.
#:
#: LLM figures assume a 4-bit quantisation (Q4_K_M), which is the practical default on CPU: they
#: are roughly `parameters x 0.6 GB` plus ~1 GB of context and runtime overhead. Encoder and
#: acoustic models (STT, VAD, TTS, embeddings) are stated at fp16/int8 as shipped, since
#: quantising them buys little. Figures are rounded up, because over-promising is the failure mode
#: that matters here.
MODEL_REQUIREMENTS: dict[str, ModelRequirement] = {
    # --- LLM ---------------------------------------------------------------------------------
    "tinyllama-1.1b": ModelRequirement(ram_gb=1.5),
    "qwen2.5-3b": ModelRequirement(ram_gb=3.0),
    "qwen3": ModelRequirement(ram_gb=4.0),  # the platform default; smallest practical Qwen3
    "phi-4": ModelRequirement(ram_gb=9.5),  # 14B
    "mistral-small-3": ModelRequirement(ram_gb=15.0),  # 24B
    "gemma-3": ModelRequirement(ram_gb=17.0),  # 27B
    "llama-3.3": ModelRequirement(ram_gb=42.0),  # 70B
    # --- STT ---------------------------------------------------------------------------------
    "whisper": ModelRequirement(ram_gb=3.5),  # large-v3
    "faster-whisper": ModelRequirement(ram_gb=3.0),  # CTranslate2 int8
    "whisper-cpp": ModelRequirement(ram_gb=1.6),  # base.en GGML
    "parakeet-tdt-0.6b-v3": ModelRequirement(ram_gb=2.5),
    # --- VAD / turn detection ----------------------------------------------------------------
    "silero-vad": ModelRequirement(ram_gb=0.2),
    "pipecat-smart-turn": ModelRequirement(ram_gb=1.2),
    "livekit-turn-detector": ModelRequirement(ram_gb=0.6),
    # --- TTS ---------------------------------------------------------------------------------
    "chatterbox": ModelRequirement(ram_gb=4.5),
    "openvoice-v2": ModelRequirement(ram_gb=4.0),
    "piper1-gpl": ModelRequirement(ram_gb=0.4),
    "piper-legacy": ModelRequirement(ram_gb=0.3),
    "piper-voice-thorsten": ModelRequirement(ram_gb=0.1),
    "piper-voice-sq-al-edon": ModelRequirement(ram_gb=0.1),
    # --- Runtimes and retrieval --------------------------------------------------------------
    "sherpa-onnx": ModelRequirement(ram_gb=0.6),
    "bge-m3": ModelRequirement(ram_gb=2.4),
    "multilingual-e5": ModelRequirement(ram_gb=1.1),
    "bge-reranker-v2-m3": ModelRequirement(ram_gb=2.4),
}


def check_model_fit(
    *,
    model_key: str,
    min_ram_gb: float = 0.0,
    min_vram_gb: float = 0.0,
    report: HardwareReport | None = None,
) -> ModelFit:
    """Decide whether a model can run here, with a reason a human can act on.

    When the caller supplies no thresholds, the values from `MODEL_REQUIREMENTS` are used. A model
    absent from that table is reported as fitting **with an explicit caveat**, never silently.
    """
    report = report or detect_hardware()
    gpu = report.best_gpu

    requirement = MODEL_REQUIREMENTS.get(model_key)
    estimated = False
    if min_ram_gb <= 0 and min_vram_gb <= 0:
        if requirement is None:
            return ModelFit(
                model_key,
                True,
                "no memory requirement is recorded for this model, so it has not been assessed "
                "against this machine",
            )
        min_ram_gb = requirement.ram_gb
        min_vram_gb = requirement.vram_gb
        estimated = True

    suffix = " (estimated from the model's parameter count)" if estimated else ""

    if min_vram_gb > 0:
        if not gpu.usable_for_inference:
            return ModelFit(
                model_key,
                False,
                f"requires {min_vram_gb:.0f} GB VRAM but no usable NVIDIA GPU is present",
            )
        if gpu.vram_gb < min_vram_gb:
            return ModelFit(
                model_key,
                False,
                f"requires {min_vram_gb:.0f} GB VRAM, only {gpu.vram_gb:.1f} GB available",
            )

    if min_ram_gb > 0 and report.ram_total_gb < min_ram_gb:
        return ModelFit(
            model_key,
            False,
            f"requires about {min_ram_gb:.0f} GB RAM, only {report.ram_total_gb:.1f} GB "
            f"installed{suffix}",
        )

    if report.ram_available_gb < min_ram_gb * 0.6 and min_ram_gb > 0:
        return ModelFit(
            model_key,
            True,
            f"fits in total RAM ({report.ram_total_gb:.1f} GB) but only "
            f"{report.ram_available_gb:.1f} GB is currently free — close other applications",
            recommended_quantisation="Q4_K_M",
        )

    return ModelFit(model_key, True, f"fits{suffix}")


def summary_line() -> str:
    r = detect_hardware()
    gpu = r.best_gpu
    gpu_part = f"{gpu.name} ({gpu.vram_gb:.1f} GB)" if gpu.name != "none" else "no usable GPU"
    return (
        f"{r.cpu_name} · {r.cpu_threads} threads · {r.ram_total_gb:.1f} GB RAM "
        f"({r.ram_available_gb:.1f} GB free) · {gpu_part} · profile={r.profile.value} · "
        f"max concurrent calls={r.recommended_concurrent_calls}"
    )
