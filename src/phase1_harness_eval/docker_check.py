"""Apple Silicon / Rosetta Docker preflight check before committing WorkBuddy-Bench sweeps."""

from __future__ import annotations

import platform
import subprocess
import time
from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class ContainerSmokeResult:
    image_or_label: str
    track: str
    exit_code: int
    elapsed_sec: float
    arch_error_detected: bool
    timed_out: bool
    stderr_excerpt: str


@dataclass(frozen=True)
class DockerPreflightReport:
    passed: bool
    host_machine: str
    docker_server_arch: str
    rosetta_amd64_ok: bool
    smoke_results: list[ContainerSmokeResult]
    recommendation: str


CommandRunner = Callable[[list[str], float], tuple[int, str, str, float, bool]]


def _default_runner(cmd: list[str], timeout_sec: float) -> tuple[int, str, str, float, bool]:
    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr, round(time.monotonic() - t0, 3), False
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = exc.stderr.decode() if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return 124, out, err, round(time.monotonic() - t0, 3), True
    except FileNotFoundError as exc:
        return 127, "", str(exc), round(time.monotonic() - t0, 3), False


def run_docker_preflight_check(
    smoke_images: list[tuple[str, str]] | None = None,
    max_seconds_per_smoke_task: float = 180.0,
    runner: CommandRunner | None = None,
) -> DockerPreflightReport:
    """Verify Docker daemon, linux/amd64 execution on Apple Silicon, and sample container latency."""
    exec_fn = runner or _default_runner
    host_arch = platform.machine().lower()

    rc, out, err, _, _ = exec_fn(
        ["docker", "info", "--format", "{{.Architecture}}"], 15.0
    )
    if rc != 0:
        return DockerPreflightReport(
            passed=False,
            host_machine=host_arch,
            docker_server_arch="unavailable",
            rosetta_amd64_ok=False,
            smoke_results=[],
            recommendation=(
                f"STOP: Docker daemon is unavailable ({err.strip() or 'exit ' + str(rc)}). "
                "Start OrbStack/Lima on the Mac mini or move to an x86_64 Ubuntu cloud VM."
            ),
        )
    server_arch = out.strip() or "unknown"

    # Probe linux/amd64 binary execution explicitly
    rc_amd, out_amd, err_amd, elapsed_amd, to_amd = exec_fn(
        ["docker", "run", "--rm", "--platform", "linux/amd64", "ubuntu:24.04", "uname", "-m"],
        60.0,
    )
    amd64_ok = (rc_amd == 0) and ("x86_64" in out_amd) and (not to_amd)

    targets = smoke_images or [
        ("wb-smoke-code", "code"),
        ("wb-smoke-office", "office"),
    ]
    results: list[ContainerSmokeResult] = []
    for image_tag, track in targets:
        if smoke_images is None:
            # Default lightweight amd64 python/libreoffice-style container probe when no custom tag passed
            cmd = [
                "docker",
                "run",
                "--rm",
                "--platform",
                "linux/amd64",
                "python:3.12-slim",
                "python3",
                "-c",
                "import platform; assert platform.machine() == 'x86_64'; print('OK')",
            ]
        else:
            cmd = ["docker", "run", "--rm", image_tag, "true"]

        s_rc, _, s_err, s_elapsed, s_to = exec_fn(cmd, max_seconds_per_smoke_task)
        low_err = s_err.lower()
        arch_err = (
            "exec format error" in low_err
            or "rosetta error" in low_err
            or "platform (linux/amd64) does not match" in low_err and s_rc != 0
        )
        results.append(
            ContainerSmokeResult(
                image_or_label=image_tag,
                track=track,
                exit_code=s_rc,
                elapsed_sec=s_elapsed,
                arch_error_detected=arch_err,
                timed_out=s_to or (s_elapsed > max_seconds_per_smoke_task),
                stderr_excerpt=s_err.strip()[:200],
            )
        )

    any_failed = (not amd64_ok) or any(
        r.exit_code != 0 or r.arch_error_detected or r.timed_out for r in results
    )
    if any_failed:
        rec = (
            "FALLBACK TO X86_64 CLOUD VM: Apple Silicon / linux/amd64 Docker probe failed or "
            f"exceeded {max_seconds_per_smoke_task:.0f}s (amd64_ok={amd64_ok}, elapsed={elapsed_amd:.1f}s). "
            "Do not trust Mac mini runtime/cost estimates; run sweep on an x86_64 Ubuntu VM."
        )
    else:
        rec = (
            f"DOCKER PREFLIGHT PASSED on {host_arch} (daemon={server_arch}, linux/amd64 OK in "
            f"{elapsed_amd:.1f}s). Safe to smoke-test 2 Code + 2 Office WorkBuddy tasks."
        )

    return DockerPreflightReport(
        passed=not any_failed,
        host_machine=host_arch,
        docker_server_arch=server_arch,
        rosetta_amd64_ok=amd64_ok,
        smoke_results=results,
        recommendation=rec,
    )
