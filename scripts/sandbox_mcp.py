#!/usr/bin/env python3
"""Minimal stdio MCP server that verifies Rust patches inside an offline Docker sandbox.

Exposes one MCP tool: `verify_rust_patch`.
Also supports `--warm-crate <name>` to populate the Docker Cargo cache once with network access
before running offline (`--network=none`) verification passes.
"""

from __future__ import annotations

import argparse
import contextlib
import difflib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

SUPPORTED_PROTOCOLS = {"2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"}
IGNORE_COPY_DIRS = {".git", "target", "node_modules", "__pycache__", ".vibelight"}
IGNORE_COPY_FILES = {"rust-toolchain", "rust-toolchain.toml"}


def env_path(name: str, default: str = "") -> Path | None:
    val = os.environ.get(name, default).strip()
    return Path(val).resolve() if val else None


def truncate(text: str, limit: int = 3500) -> str:
    if len(text) <= limit:
        return text
    head = limit // 2
    tail = limit - head
    return f"{text[:head]}\n... [truncated {len(text) - limit} chars] ...\n{text[-tail:]}"


def count_lines_changed(old: str, new: str) -> int:
    diff = difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="")
    changed = 0
    for line in diff:
        if line.startswith(("+++", "---", "@@")):
            continue
        if line.startswith(("+", "-")):
            changed += 1
    return changed


def copy_repo_snapshot(src: Path, dst: Path) -> None:
    def ignore(_dir: str, names: list[str]) -> set[str]:
        return {n for n in names if n in IGNORE_COPY_DIRS or n in IGNORE_COPY_FILES}

    shutil.copytree(src, dst, ignore=ignore, dirs_exist_ok=True)


def materialize_commit(repo_dir: Path, dst: Path, commit: str = "") -> bool:
    """Extract an exact git commit into dst without mutating repo_dir (parallel-safe)."""
    sha = commit.strip()
    if sha and re.fullmatch(r"[0-9a-f]{7,40}", sha) and (repo_dir / ".git").exists():
        proc = subprocess.run(
            ["git", "-C", str(repo_dir), "archive", "--format=tar", sha],
            capture_output=True,
        )
        if proc.returncode == 0 and proc.stdout:
            with tarfile.open(fileobj=io.BytesIO(proc.stdout), mode="r:") as tf:
                tf.extractall(dst, filter="data")
            return True
    copy_repo_snapshot(repo_dir, dst)
    return False


def target_volume_name(repo_name: str, crate: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "-", f"{repo_name}-{crate}").strip("-").lower()
    return f"adt-target-{slug[:50]}"


@contextlib.contextmanager
def volume_lock(volume: str, timeout_s: int = 600):
    lock_path = Path(tempfile.gettempdir()) / f"adt-lock-{volume}.lock"
    deadline = time.monotonic() + timeout_s
    fd: int | None = None
    while fd is None:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode("ascii"))
        except FileExistsError:
            # Reap stale lock if owning process vanished (>15m old fallback)
            try:
                age = time.time() - lock_path.stat().st_mtime
                if age > 900:
                    lock_path.unlink(missing_ok=True)
                    continue
            except OSError:
                continue
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Timed out waiting for lock {lock_path}")
            time.sleep(0.25)
    try:
        yield
    finally:
        try:
            os.close(fd)
        except OSError:
            pass
        lock_path.unlink(missing_ok=True)


def run_docker_cargo(
    workdir: Path,
    cargo_args: list[str],
    image: str,
    cache_volume: str,
    target_volume: str,
    network: str = "none",
    timeout_s: int = 180,
) -> tuple[int, str]:
    cmd = [
        "docker",
        "run",
        "--rm",
        f"--network={network}",
        "-e",
        "CARGO_HOME=/cargo-cache",
        "-e",
        "CARGO_TARGET_DIR=/adt-target",
        "-e",
        "CARGO_NET_OFFLINE=true" if network == "none" else "CARGO_NET_OFFLINE=false",
        "-v",
        f"{workdir.as_posix()}:/work",
        "-v",
        f"{cache_volume}:/cargo-cache",
        "-v",
        f"{target_volume}:/adt-target",
        "-w",
        "/work",
        image,
        "cargo",
        *cargo_args,
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            errors="replace",
        )
        combined = (proc.stdout + "\n" + proc.stderr).strip()
        return proc.returncode, combined
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        err = (exc.stderr or "") if isinstance(exc.stderr, str) else ""
        return 124, f"TIMEOUT after {timeout_s}s\n{out}\n{err}".strip()


def classify_original_failure(rc: int, output: str) -> str:
    if rc == 0:
        return "passed"
    if rc == 124:
        return "timeout"
    # Test harness prints "running N tests" before executing any test.
    ran_tests = "running " in output and " test" in output
    if not ran_tests and ("error[" in output or "error: could not compile" in output or "\nerror:" in output or output.startswith("error:")):
        return "compile_error"
    if "assertion" in output.lower() or "assert_eq" in output.lower():
        return "assertion"
    if "panicked at" in output or "FAILED" in output:
        return "panic"
    return "compile_error" if "error[" in output else "other_failure"


def wrap_test_module(test_code: str) -> str:
    stripped = test_code.strip()
    if not stripped:
        return ""
    if "mod adt_verify_tests" in stripped:
        return "\n\n" + stripped + "\n"
    return (
        "\n\n#[cfg(test)]\n"
        "#[allow(clippy::all, clippy::pedantic, clippy::unwrap_used, clippy::expect_used, missing_docs)]\n"
        "mod adt_verify_tests {\n"
        "    use super::*;\n\n"
        + "\n".join("    " + ln if ln else "" for ln in stripped.splitlines())
        + "\n}\n"
    )


def verify_rust_patch(arguments: dict[str, object]) -> dict[str, object]:
    seeds_dir = env_path("ADT_SEEDS_DIR")
    repo_root = env_path("ADT_REPO_ROOT")
    image = os.environ.get("ADT_DOCKER_IMAGE", "adt-rust-sandbox:latest")
    cache_volume = os.environ.get("ADT_CARGO_CACHE_VOLUME", "adt-cargo-cache")
    timeout_s = int(os.environ.get("ADT_DOCKER_TIMEOUT", "180"))

    if seeds_dir is None or repo_root is None:
        return {
            "ok": False,
            "gate_passed": False,
            "gate_reason": "missing_env_ADT_SEEDS_DIR_or_ADT_REPO_ROOT",
        }

    seed_id = str(arguments.get("seed_id", "")).strip()
    modified_content = str(arguments.get("modified_content", ""))
    test_code = str(arguments.get("test_code", ""))
    test_name = str(arguments.get("test_name", "")).strip()

    if not seed_id or "/" in seed_id or "\\" in seed_id or ".." in seed_id:
        return {"ok": False, "gate_passed": False, "gate_reason": "invalid_seed_id"}
    if not modified_content.strip():
        return {"ok": False, "gate_passed": False, "gate_reason": "empty_modified_content"}
    if not test_code.strip():
        return {"ok": False, "gate_passed": False, "gate_reason": "empty_test_code"}

    seed_file = (seeds_dir / f"{seed_id}.json").resolve()
    if not seed_file.is_file() or seeds_dir not in seed_file.parents:
        return {"ok": False, "gate_passed": False, "gate_reason": "seed_not_found"}

    seed = json.loads(seed_file.read_text(encoding="utf-8"))
    crate = str(seed["crate"])
    file_rel = Path(str(seed["file_path"]))
    if file_rel.is_absolute() or ".." in file_rel.parts:
        return {"ok": False, "gate_passed": False, "gate_reason": "unsafe_file_path"}

    original_source = str(seed["private_impl"])
    lines_changed = count_lines_changed(original_source, modified_content)
    wrapped_test = wrap_test_module(test_code)
    test_filter = f"adt_verify_tests::{test_name}" if test_name else "adt_verify_tests"

    tvol = target_volume_name(str(seed.get("repo", repo_root.name)), crate)
    with volume_lock(tvol, timeout_s=max(timeout_s * 3, 600)), tempfile.TemporaryDirectory(prefix="adt-sandbox-") as tmp:
        work = Path(tmp)
        copy_repo_snapshot(repo_root, work)
        target = work / file_rel
        if not target.is_file():
            return {"ok": False, "gate_passed": False, "gate_reason": "target_file_missing_in_repo"}

        # Gate 1: run verification test against ORIGINAL unmodified module
        target.write_text(original_source + wrapped_test, encoding="utf-8")
        orig_rc, orig_out = run_docker_cargo(
            work,
            ["test", "-p", crate, "--lib", "--", test_filter],
            image=image,
            cache_volume=cache_volume,
            target_volume=tvol,
            network="none",
            timeout_s=timeout_s,
        )
        orig_failure_kind = classify_original_failure(orig_rc, orig_out)
        orig_failed = orig_rc != 0
        orig_compiled = orig_failure_kind != "compile_error"

        # Gate 2: run verification test against PATCHED module
        target.write_text(modified_content + wrapped_test, encoding="utf-8")
        patch_rc, patch_out = run_docker_cargo(
            work,
            ["test", "-p", crate, "--lib", "--", test_filter],
            image=image,
            cache_volume=cache_volume,
            target_volume=tvol,
            network="none",
            timeout_s=timeout_s,
        )
        patch_passed = patch_rc == 0
        patch_compiled = patch_passed or ("running " in patch_out and " test" in patch_out)

        # Gate 3: run existing crate tests without the injected module
        existing_passed = False
        reg_out = "(skipped because patched verification test did not pass)"
        if patch_passed:
            target.write_text(modified_content, encoding="utf-8")
            reg_rc, reg_out = run_docker_cargo(
                work,
                ["test", "-p", crate, "--lib"],
                image=image,
                cache_volume=cache_volume,
                target_volume=tvol,
                network="none",
                timeout_s=timeout_s,
            )
            existing_passed = reg_rc == 0

    if not orig_failed:
        gate_reason = "original_test_already_passed"
    elif not patch_passed:
        gate_reason = "patched_compile_or_test_failed"
    elif not existing_passed:
        gate_reason = "existing_tests_regressed"
    elif orig_failure_kind == "compile_error":
        gate_reason = "original_compile_error_only"
    elif orig_failure_kind in ("assertion", "panic"):
        gate_reason = "fail_before_pass_after_no_regression"
    else:
        gate_reason = f"original_failure_{orig_failure_kind}"

    gate_passed = (
        orig_failed
        and patch_passed
        and existing_passed
        and orig_failure_kind in ("assertion", "panic")
    )

    return {
        "ok": True,
        "gate_passed": gate_passed,
        "gate_reason": gate_reason,
        "original_compiled": orig_compiled,
        "original_test_failed": orig_failed,
        "original_failure_kind": orig_failure_kind,
        "patched_compiled": patch_compiled,
        "patched_test_passed": patch_passed,
        "existing_tests_passed": existing_passed,
        "lines_changed": lines_changed,
        "original_excerpt": truncate(orig_out),
        "patched_excerpt": truncate(patch_out),
        "regression_excerpt": truncate(reg_out),
    }


def run_docker_pytest(
    workdir: Path,
    pytest_args: list[str],
    image: str,
    pythonpath: str = "src",
    timeout_s: int = 90,
) -> tuple[int, str]:
    cmd = [
        "docker",
        "run",
        "--rm",
        "--network=none",
        "-e",
        f"PYTHONPATH=/work/{pythonpath}" if pythonpath else "PYTHONPATH=/work",
        "-v",
        f"{workdir.as_posix()}:/work",
        "-w",
        "/work",
        image,
        "pytest",
        "-q",
        "--no-header",
        *pytest_args,
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            errors="replace",
        )
        return proc.returncode, (proc.stdout + "\n" + proc.stderr).strip()
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        err = (exc.stderr or "") if isinstance(exc.stderr, str) else ""
        return 124, f"TIMEOUT after {timeout_s}s\n{out}\n{err}".strip()


def classify_python_failure(rc: int, output: str) -> str:
    if rc == 0:
        return "passed"
    if rc == 124:
        return "timeout"
    if any(tok in output for tok in ("ImportError", "ModuleNotFoundError", "SyntaxError", "IndentationError", "ERROR collecting")):
        return "import_or_syntax_error"
    if "AssertionError" in output or "FAILED" in output:
        return "assertion"
    return "exception"


def verify_python_patch(arguments: dict[str, object]) -> dict[str, object]:
    seeds_dir = env_path("ADT_SEEDS_DIR")
    cache_repos_dir = env_path("ADT_CACHE_REPOS_DIR")
    default_repo_root = env_path("ADT_REPO_ROOT")
    image = os.environ.get("ADT_PYTHON_DOCKER_IMAGE", "adt-python-sandbox:latest")
    timeout_s = int(os.environ.get("ADT_DOCKER_TIMEOUT", "90"))

    if seeds_dir is None:
        return {"ok": False, "gate_passed": False, "gate_reason": "missing_env_ADT_SEEDS_DIR"}

    seed_id = str(arguments.get("seed_id", "")).strip()
    modified_content = str(arguments.get("modified_content", ""))
    test_code = str(arguments.get("test_code", ""))
    test_name = str(arguments.get("test_name", "")).strip()

    if not seed_id or "/" in seed_id or "\\" in seed_id or ".." in seed_id:
        return {"ok": False, "gate_passed": False, "gate_reason": "invalid_seed_id"}
    if not modified_content.strip():
        return {"ok": False, "gate_passed": False, "gate_reason": "empty_modified_content"}
    if not test_code.strip():
        return {"ok": False, "gate_passed": False, "gate_reason": "empty_test_code"}

    seed_file = (seeds_dir / f"{seed_id}.json").resolve()
    if not seed_file.is_file() or seeds_dir not in seed_file.parents:
        return {"ok": False, "gate_passed": False, "gate_reason": "seed_not_found"}

    seed = json.loads(seed_file.read_text(encoding="utf-8"))
    repo_name = str(seed.get("repo", ""))
    repo_root = (cache_repos_dir / repo_name) if (cache_repos_dir and repo_name and (cache_repos_dir / repo_name).is_dir()) else default_repo_root
    if repo_root is None or not repo_root.is_dir():
        return {"ok": False, "gate_passed": False, "gate_reason": "repo_root_not_found"}

    file_rel = Path(str(seed["file_path"]))
    if file_rel.is_absolute() or ".." in file_rel.parts:
        return {"ok": False, "gate_passed": False, "gate_reason": "unsafe_file_path"}

    original_source = str(seed["private_impl"])
    pythonpath = str(seed.get("pythonpath", "src"))
    test_paths = [str(p) for p in (seed.get("test_paths") or []) if str(p).strip()]
    lines_changed = count_lines_changed(original_source, modified_content)

    with tempfile.TemporaryDirectory(prefix="adt-py-sandbox-") as tmp:
        work = Path(tmp)
        materialize_commit(repo_root, work, str(seed.get("commit", "")))
        # Synthesize build-generated _version.py in temp copies (e.g. urllib3 hatch-vcs)
        init_file = work / pythonpath / repo_name / "__init__.py"
        ver_file = work / pythonpath / repo_name / "_version.py"
        if init_file.is_file() and not ver_file.is_file() and "from ._version import" in init_file.read_text(encoding="utf-8", errors="replace"):
            ver_file.write_text('__version__ = "0.0.0.dev0"\n__version_tuple__ = (0, 0, 0, "dev0")\n', encoding="utf-8")
        target = work / file_rel
        if not target.is_file():
            return {"ok": False, "gate_passed": False, "gate_reason": "target_file_missing_in_repo"}

        verify_test = work / "_adt_verify_test.py"
        verify_test.write_text(test_code, encoding="utf-8")
        verify_args = ["_adt_verify_test.py"]
        if test_name:
            verify_args += ["-k", test_name]

        # Gate 1: ORIGINAL unmodified module must fail the new test by assertion/exception
        target.write_text(original_source, encoding="utf-8")
        orig_rc, orig_out = run_docker_pytest(work, verify_args, image=image, pythonpath=pythonpath, timeout_s=timeout_s)
        orig_failure_kind = classify_python_failure(orig_rc, orig_out)
        orig_failed = orig_rc != 0
        orig_compiled = orig_failure_kind != "import_or_syntax_error"

        # Gate 2: PATCHED module must pass the new test
        target.write_text(modified_content, encoding="utf-8")
        patch_rc, patch_out = run_docker_pytest(work, verify_args, image=image, pythonpath=pythonpath, timeout_s=timeout_s)
        patch_passed = patch_rc == 0
        patch_compiled = classify_python_failure(patch_rc, patch_out) != "import_or_syntax_error"

        # Gate 3: focused existing regression tests must stay green
        existing_passed = False
        reg_out = "(skipped because patched verification test did not pass)"
        if patch_passed:
            verify_test.unlink(missing_ok=True)
            if test_paths:
                reg_rc, reg_out = run_docker_pytest(work, test_paths, image=image, pythonpath=pythonpath, timeout_s=timeout_s)
                existing_passed = reg_rc == 0
            else:
                existing_passed = True
                reg_out = "(no regression test_paths listed for this seed)"

    if not orig_failed:
        gate_reason = "original_test_already_passed"
    elif not patch_passed:
        gate_reason = "patched_import_or_test_failed"
    elif not existing_passed:
        gate_reason = "existing_tests_regressed"
    elif orig_failure_kind == "import_or_syntax_error":
        gate_reason = "original_import_or_syntax_error_only"
    elif orig_failure_kind in ("assertion", "exception"):
        gate_reason = "fail_before_pass_after_no_regression"
    else:
        gate_reason = f"original_failure_{orig_failure_kind}"

    gate_passed = (
        orig_failed
        and patch_passed
        and existing_passed
        and orig_failure_kind in ("assertion", "exception")
    )

    return {
        "ok": True,
        "gate_passed": gate_passed,
        "gate_reason": gate_reason,
        "original_compiled": orig_compiled,
        "original_test_failed": orig_failed,
        "original_failure_kind": orig_failure_kind,
        "patched_compiled": patch_compiled,
        "patched_test_passed": patch_passed,
        "existing_tests_passed": existing_passed,
        "lines_changed": lines_changed,
        "original_excerpt": truncate(orig_out),
        "patched_excerpt": truncate(patch_out),
        "regression_excerpt": truncate(reg_out),
    }


def run_docker_node(
    workdir: Path,
    node_args: list[str],
    image: str,
    timeout_s: int = 60,
) -> tuple[int, str]:
    cmd = [
        "docker",
        "run",
        "--rm",
        "--network=none",
        "-e",
        "NODE_PATH=/deps/node_modules",
        "-v",
        f"{workdir.as_posix()}:/work",
        "-w",
        "/work",
        image,
        "node",
        *node_args,
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s, errors="replace")
        return proc.returncode, (proc.stdout + "\n" + proc.stderr).strip()
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        err = (exc.stderr or "") if isinstance(exc.stderr, str) else ""
        return 124, f"TIMEOUT after {timeout_s}s\n{out}\n{err}".strip()


def classify_js_failure(rc: int, output: str) -> str:
    if rc == 0:
        return "passed"
    if rc == 124:
        return "timeout"
    if any(tok in output for tok in ("SyntaxError:", "ERR_MODULE_NOT_FOUND", "MODULE_NOT_FOUND", "Cannot find module", "does not provide an export named")):
        return "syntax_or_import_error"
    if "AssertionError" in output or "ERR_ASSERTION" in output or "not ok " in output or "✖" in output:
        return "assertion"
    return "exception"


def verify_js_patch(arguments: dict[str, object]) -> dict[str, object]:
    seeds_dir = env_path("ADT_SEEDS_DIR")
    cache_repos_dir = env_path("ADT_CACHE_REPOS_DIR")
    default_repo_root = env_path("ADT_REPO_ROOT")
    image = os.environ.get("ADT_JS_DOCKER_IMAGE", "adt-js-sandbox:latest")
    timeout_s = int(os.environ.get("ADT_DOCKER_TIMEOUT", "60"))

    if seeds_dir is None:
        return {"ok": False, "gate_passed": False, "gate_reason": "missing_env_ADT_SEEDS_DIR"}

    seed_id = str(arguments.get("seed_id", "")).strip()
    modified_content = str(arguments.get("modified_content", ""))
    test_code = str(arguments.get("test_code", ""))
    test_name = str(arguments.get("test_name", "")).strip()

    if not seed_id or "/" in seed_id or "\\" in seed_id or ".." in seed_id:
        return {"ok": False, "gate_passed": False, "gate_reason": "invalid_seed_id"}
    if not modified_content.strip():
        return {"ok": False, "gate_passed": False, "gate_reason": "empty_modified_content"}
    if not test_code.strip():
        return {"ok": False, "gate_passed": False, "gate_reason": "empty_test_code"}

    seed_file = (seeds_dir / f"{seed_id}.json").resolve()
    if not seed_file.is_file() or seeds_dir not in seed_file.parents:
        return {"ok": False, "gate_passed": False, "gate_reason": "seed_not_found"}

    seed = json.loads(seed_file.read_text(encoding="utf-8"))
    repo_name = str(seed.get("repo", ""))
    repo_root = (cache_repos_dir / repo_name) if (cache_repos_dir and repo_name and (cache_repos_dir / repo_name).is_dir()) else default_repo_root
    if repo_root is None or not repo_root.is_dir():
        return {"ok": False, "gate_passed": False, "gate_reason": "repo_root_not_found"}

    file_rel = Path(str(seed["file_path"]))
    if file_rel.is_absolute() or ".." in file_rel.parts:
        return {"ok": False, "gate_passed": False, "gate_reason": "unsafe_file_path"}

    original_source = str(seed["private_impl"])
    explicit_fmt = str(seed.get("module_format", "")).strip()
    lines_changed = count_lines_changed(original_source, modified_content)

    with tempfile.TemporaryDirectory(prefix="adt-js-sandbox-") as tmp:
        work = Path(tmp)
        materialize_commit(repo_root, work, str(seed.get("commit", "")))
        module_format = explicit_fmt
        if not module_format:
            pkg_json = work / "package.json"
            if pkg_json.is_file():
                try:
                    module_format = "esm" if json.loads(pkg_json.read_text(encoding="utf-8")).get("type") == "module" else "cjs"
                except (json.JSONDecodeError, OSError):
                    module_format = "cjs"
            else:
                module_format = "cjs"
        test_filename = "_adt_verify_test.mjs" if module_format == "esm" else "_adt_verify_test.cjs"
        target = work / file_rel
        if not target.is_file():
            return {"ok": False, "gate_passed": False, "gate_reason": "target_file_missing_in_repo"}

        verify_test = work / test_filename
        verify_test.write_text(test_code, encoding="utf-8")
        node_args = ["--test", test_filename]
        if test_name:
            node_args = ["--test", f"--test-name-pattern={test_name}", test_filename]

        # Gate 1: ORIGINAL unmodified module must fail the verification test
        target.write_text(original_source, encoding="utf-8")
        orig_rc, orig_out = run_docker_node(work, node_args, image=image, timeout_s=timeout_s)
        orig_failure_kind = classify_js_failure(orig_rc, orig_out)
        orig_failed = orig_rc != 0
        orig_compiled = orig_failure_kind != "syntax_or_import_error"

        # Gate 2: PATCHED module must pass the verification test
        target.write_text(modified_content, encoding="utf-8")
        patch_rc, patch_out = run_docker_node(work, node_args, image=image, timeout_s=timeout_s)
        patch_passed = patch_rc == 0
        patch_compiled = classify_js_failure(patch_rc, patch_out) != "syntax_or_import_error"

        # Gate 3: syntax/load sanity check on the patched module
        existing_passed = False
        reg_out = "(skipped because patched verification test did not pass)"
        if patch_passed:
            reg_rc, reg_out = run_docker_node(work, ["--check", file_rel.as_posix()], image=image, timeout_s=timeout_s)
            existing_passed = reg_rc == 0
            if existing_passed and not reg_out:
                reg_out = f"node --check {file_rel.as_posix()} passed"

    if not orig_failed:
        gate_reason = "original_test_already_passed"
    elif not patch_passed:
        gate_reason = "patched_syntax_or_test_failed"
    elif not existing_passed:
        gate_reason = "syntax_check_failed"
    elif orig_failure_kind == "syntax_or_import_error":
        gate_reason = "original_syntax_or_import_error_only"
    elif orig_failure_kind in ("assertion", "exception"):
        gate_reason = "fail_before_pass_after_no_regression"
    else:
        gate_reason = f"original_failure_{orig_failure_kind}"

    gate_passed = (
        orig_failed
        and patch_passed
        and existing_passed
        and orig_failure_kind in ("assertion", "exception")
    )

    return {
        "ok": True,
        "gate_passed": gate_passed,
        "gate_reason": gate_reason,
        "original_compiled": orig_compiled,
        "original_test_failed": orig_failed,
        "original_failure_kind": orig_failure_kind,
        "patched_compiled": patch_compiled,
        "patched_test_passed": patch_passed,
        "existing_tests_passed": existing_passed,
        "lines_changed": lines_changed,
        "original_excerpt": truncate(orig_out),
        "patched_excerpt": truncate(patch_out),
        "regression_excerpt": truncate(reg_out),
    }


ALLOC_PROBE_CPP = r"""
#include <atomic>
#include <cstddef>
#include <cstdlib>
#include <cstdio>
#include <new>

namespace adt_probe {
std::atomic<std::size_t> g_alloc_count{0};
std::atomic<std::size_t> g_alloc_bytes{0};
struct Reporter {
  ~Reporter() {
    std::fprintf(stderr, "\nADT_ALLOC_COUNT=%zu\nADT_ALLOC_BYTES=%zu\n",
                 g_alloc_count.load(std::memory_order_relaxed),
                 g_alloc_bytes.load(std::memory_order_relaxed));
  }
};
Reporter g_reporter;
}  // namespace adt_probe

void* operator new(std::size_t sz) {
  adt_probe::g_alloc_count.fetch_add(1, std::memory_order_relaxed);
  adt_probe::g_alloc_bytes.fetch_add(sz, std::memory_order_relaxed);
  if (void* p = std::malloc(sz ? sz : 1)) return p;
  throw std::bad_alloc();
}
void* operator new[](std::size_t sz) {
  adt_probe::g_alloc_count.fetch_add(1, std::memory_order_relaxed);
  adt_probe::g_alloc_bytes.fetch_add(sz, std::memory_order_relaxed);
  if (void* p = std::malloc(sz ? sz : 1)) return p;
  throw std::bad_alloc();
}
void operator delete(void* p) noexcept { std::free(p); }
void operator delete[](void* p) noexcept { std::free(p); }
void operator delete(void* p, std::size_t) noexcept { std::free(p); }
void operator delete[](void* p, std::size_t) noexcept { std::free(p); }
"""


def run_docker_cmd(
    workdir: Path,
    argv: list[str],
    image: str,
    timeout_s: int = 90,
) -> tuple[int, str, float]:
    cmd = [
        "docker",
        "run",
        "--rm",
        "--network=none",
        "-e",
        "LD_LIBRARY_PATH=/opt/boost/lib",
        "-v",
        f"{workdir.as_posix()}:/work",
        "-w",
        "/work",
        image,
        *argv,
    ]
    t0 = time.monotonic()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s, errors="replace")
        return proc.returncode, (proc.stdout + "\n" + proc.stderr).strip(), time.monotonic() - t0
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        err = (exc.stderr or "") if isinstance(exc.stderr, str) else ""
        return 124, f"TIMEOUT after {timeout_s}s\n{out}\n{err}".strip(), time.monotonic() - t0


def classify_cpp_failure(compile_rc: int, run_rc: int, run_out: str) -> str:
    if compile_rc == 124 or run_rc == 124:
        return "timeout"
    if compile_rc != 0:
        return "compile_error"
    if run_rc == 0:
        return "passed"
    lower = run_out.lower()
    if "addresssanitizer" in lower or "undefinedbehaviorsanitizer" in lower or "runtime error:" in lower:
        return "sanitizer"
    if "assert" in lower or "aborted" in lower or "sigabrt" in lower:
        return "assertion"
    return "exception"


def parse_alloc_metrics(output: str) -> tuple[int | None, int | None]:
    m_cnt = re.search(r"ADT_ALLOC_COUNT=(\d+)", output)
    m_byt = re.search(r"ADT_ALLOC_BYTES=(\d+)", output)
    return (int(m_cnt.group(1)) if m_cnt else None, int(m_byt.group(1)) if m_byt else None)


def verify_cpp_patch(arguments: dict[str, object]) -> dict[str, object]:
    seeds_dir = env_path("ADT_SEEDS_DIR")
    cache_repos_dir = env_path("ADT_CACHE_REPOS_DIR")
    default_repo_root = env_path("ADT_REPO_ROOT")
    image = os.environ.get("ADT_CPP_DOCKER_IMAGE", "adt-cpp-sandbox:latest")
    timeout_s = int(os.environ.get("ADT_DOCKER_TIMEOUT", "90"))

    if seeds_dir is None:
        return {"ok": False, "gate_passed": False, "gate_reason": "missing_env_ADT_SEEDS_DIR"}

    seed_id = str(arguments.get("seed_id", "")).strip()
    modified_content = str(arguments.get("modified_content", ""))
    test_code = str(arguments.get("test_code", ""))

    if not seed_id or "/" in seed_id or "\\" in seed_id or ".." in seed_id:
        return {"ok": False, "gate_passed": False, "gate_reason": "invalid_seed_id"}
    if not modified_content.strip():
        return {"ok": False, "gate_passed": False, "gate_reason": "empty_modified_content"}
    if not test_code.strip():
        return {"ok": False, "gate_passed": False, "gate_reason": "empty_test_code"}

    seed_file = (seeds_dir / f"{seed_id}.json").resolve()
    if not seed_file.is_file() or seeds_dir not in seed_file.parents:
        return {"ok": False, "gate_passed": False, "gate_reason": "seed_not_found"}

    seed = json.loads(seed_file.read_text(encoding="utf-8"))
    repo_name = str(seed.get("repo", ""))
    repo_root = (cache_repos_dir / repo_name) if (cache_repos_dir and repo_name and (cache_repos_dir / repo_name).is_dir()) else default_repo_root
    if repo_root is None or not repo_root.is_dir():
        return {"ok": False, "gate_passed": False, "gate_reason": "repo_root_not_found"}

    file_rel = Path(str(seed["file_path"]))
    if file_rel.is_absolute() or ".." in file_rel.parts:
        return {"ok": False, "gate_passed": False, "gate_reason": "unsafe_file_path"}

    original_source = ""
    commit = str(seed.get("commit", ""))

    compile_flags = [
        "clang++", "-std=c++20", "-O0", "-fuse-ld=lld",
        "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
        "-I/work/include", "-I/opt/boost/include",
        "-L/opt/boost/lib", "-Wl,-rpath,/opt/boost/lib",
        "_adt_test.cpp", "_adt_alloc_probe.cpp",
        "-lboost_cobalt", "-lboost_cobalt_io", "-lboost_process", "-lboost_context",
        "-lboost_filesystem", "-lboost_thread", "-lboost_chrono", "-pthread",
        "-o", "/work/_adt_bin",
    ]

    with tempfile.TemporaryDirectory(prefix="adt-cpp-sandbox-") as tmp:
        work = Path(tmp)
        materialize_commit(repo_root, work, commit)
        target = work / file_rel
        if not target.is_file():
            return {"ok": False, "gate_passed": False, "gate_reason": "target_file_missing_in_repo"}
        original_source = target.read_text(encoding="utf-8", errors="replace")
        lines_changed = count_lines_changed(original_source, modified_content)

        (work / "_adt_test.cpp").write_text(test_code, encoding="utf-8")
        (work / "_adt_alloc_probe.cpp").write_text(ALLOC_PROBE_CPP, encoding="utf-8")

        # Gate 1: ORIGINAL unmodified header must fail by assertion/sanitizer/exception
        target.write_text(original_source, encoding="utf-8")
        o_crc, o_cout, _ = run_docker_cmd(work, compile_flags, image=image, timeout_s=timeout_s)
        o_rrc, o_rout = (0, "") if o_crc != 0 else run_docker_cmd(work, ["/work/_adt_bin"], image=image, timeout_s=30)[:2]
        orig_failure_kind = classify_cpp_failure(o_crc, o_rrc, o_rout)
        orig_failed = (o_crc != 0) or (o_rrc != 0)
        orig_compiled = o_crc == 0
        orig_out = o_cout if o_crc != 0 else o_rout

        # Gate 2: PATCHED header must compile and pass cleanly under ASan/UBSan
        target.write_text(modified_content, encoding="utf-8")
        p_crc, p_cout, compile_s = run_docker_cmd(work, compile_flags, image=image, timeout_s=timeout_s)
        p_rrc, p_rout = (1, "") if p_crc != 0 else run_docker_cmd(work, ["/work/_adt_bin"], image=image, timeout_s=30)[:2]
        patch_compiled = p_crc == 0
        patch_passed = patch_compiled and p_rrc == 0
        patch_out = p_cout if p_crc != 0 else p_rout
        alloc_count, alloc_bytes = parse_alloc_metrics(p_rout) if patch_compiled else (None, None)

        # Gate 3: Measure preprocessed TU size (-E) for physical-design receipt
        preprocessed_kb = None
        if patch_passed:
            e_rc, e_out, _ = run_docker_cmd(
                work,
                ["clang++", "-std=c++20", "-E", "-I/work/include", "-I/opt/boost/include", "_adt_test.cpp"],
                image=image,
                timeout_s=timeout_s,
            )
            if e_rc == 0:
                preprocessed_kb = round(len(e_out.encode("utf-8")) / 1024.0, 1)

    if not orig_failed:
        gate_reason = "original_test_already_passed"
    elif not patch_passed:
        gate_reason = "patched_compile_or_test_failed"
    elif orig_failure_kind == "compile_error":
        gate_reason = "original_compile_error_only"
    elif orig_failure_kind in ("assertion", "sanitizer", "exception"):
        gate_reason = "fail_before_pass_after_no_regression"
    else:
        gate_reason = f"original_failure_{orig_failure_kind}"

    gate_passed = (
        orig_failed
        and patch_passed
        and orig_failure_kind in ("assertion", "sanitizer", "exception")
    )

    return {
        "ok": True,
        "gate_passed": gate_passed,
        "gate_reason": gate_reason,
        "original_compiled": orig_compiled,
        "original_test_failed": orig_failed,
        "original_failure_kind": orig_failure_kind,
        "patched_compiled": patch_compiled,
        "patched_test_passed": patch_passed,
        "existing_tests_passed": patch_passed,
        "lines_changed": lines_changed,
        "caller_compile_s": round(compile_s, 2),
        "preprocessed_kb": preprocessed_kb,
        "alloc_count": alloc_count,
        "alloc_bytes": alloc_bytes,
        "original_excerpt": truncate(orig_out),
        "patched_excerpt": truncate(patch_out),
    }


def verify_c_patch(arguments: dict[str, object]) -> dict[str, object]:
    """Verify a C11 patch offline via Clang + lld + ASan/UBSan in adt-cpp-sandbox."""
    seed_id = str(arguments.get("seed_id", "")).strip()
    modified_content = str(arguments.get("modified_content", ""))
    test_code = str(arguments.get("test_code", ""))
    if not seed_id or not modified_content or not test_code:
        return {"ok": False, "gate_passed": False, "gate_reason": "missing_required_arguments"}

    seeds_dir = env_path("ADT_SEEDS_DIR")
    cache_repos = env_path("ADT_CACHE_REPOS_DIR")
    image = os.environ.get("ADT_CPP_DOCKER_IMAGE", "adt-cpp-sandbox:latest")
    if seeds_dir is None or cache_repos is None:
        return {"ok": False, "gate_passed": False, "gate_reason": "sandbox_env_not_configured"}

    seed_file = seeds_dir / f"{seed_id}.json"
    if not seed_file.is_file():
        return {"ok": False, "gate_passed": False, "gate_reason": f"unknown_seed:{seed_id}"}
    seed = json.loads(seed_file.read_text(encoding="utf-8"))
    repo_dir = cache_repos / str(seed.get("repo", ""))
    file_path = str(seed.get("file_path", ""))
    sources = [str(s) for s in (seed.get("sources") or [])]
    if not repo_dir.is_dir() or not file_path:
        return {"ok": False, "gate_passed": False, "gate_reason": "missing_cached_c_repo"}

    # Split combined header/source bundle if modified_content kept our marker.
    marker = re.compile(r"\n/\* ===== ([^*]+?) ===== \*/\n")
    commit = str(seed.get("commit", ""))
    original_hdr = (
        (repo_dir / file_path).read_text(encoding="utf-8", errors="replace")
        if (repo_dir / file_path).is_file()
        else ""
    )

    def run_variant(patched: bool) -> tuple[bool, int, str]:
        nonlocal original_hdr
        with tempfile.TemporaryDirectory(prefix="adt-c-") as tmp:
            work = Path(tmp)
            materialize_commit(repo_dir, work, commit)
            if not patched and (work / file_path).is_file():
                original_hdr = (work / file_path).read_text(encoding="utf-8", errors="replace")
            if patched:
                parts = marker.split(modified_content)
                (work / file_path).write_text(parts[0], encoding="utf-8")
                for idx in range(1, len(parts) - 1, 2):
                    src_name, src_body = parts[idx].strip(), parts[idx + 1]
                    if src_name and "truncated for seed budget" not in src_body:
                        (work / src_name).write_text(src_body, encoding="utf-8")
            (work / "_adt_test.c").write_text(test_code, encoding="utf-8")
            src_args = " ".join(sources)
            cmd = (
                f"clang -std=c11 -O0 -g -fuse-ld=lld -fsanitize=address,undefined "
                f"-I/work -I/work/include -I/work/src/lib _adt_test.c {src_args} -lm -o /tmp/adt_c_bin && /tmp/adt_c_bin"
            )
            proc = subprocess.run(
                [
                    "docker", "run", "--rm", "--network=none",
                    "-v", f"{work.resolve()}:/work",
                    image, "sh", "-c", cmd,
                ],
                capture_output=True, text=True, errors="replace", timeout=120,
            )
            out = (proc.stdout + "\n" + proc.stderr).strip()
            compiled = proc.returncode == 0 or "adt_c_bin" not in out or "error:" not in out
            return compiled, proc.returncode, out

    orig_compiled, orig_rc, orig_out = run_variant(False)
    patch_compiled, patch_rc, patch_out = run_variant(True)
    lines_changed = count_lines_changed(original_hdr, marker.split(modified_content)[0])
    gate_passed = (orig_compiled and orig_rc != 0 and patch_compiled and patch_rc == 0)
    if not orig_compiled:
        reason = "original_did_not_compile"
    elif orig_rc == 0:
        reason = "original_test_did_not_fail"
    elif not patch_compiled:
        reason = "patched_did_not_compile"
    elif patch_rc != 0:
        reason = "patched_test_failed"
    else:
        reason = "fail_before_pass_after_no_regression"
    return {
        "ok": True,
        "gate_passed": gate_passed,
        "gate_reason": reason,
        "lines_changed": lines_changed,
        "original_test_failed": orig_rc != 0,
        "patched_test_passed": patch_rc == 0,
        "original_excerpt": truncate(orig_out),
        "patched_excerpt": truncate(patch_out),
    }


def verify_go_patch(arguments: dict[str, object]) -> dict[str, object]:
    """Verify a Go patch offline via go test in adt-go-sandbox."""
    seed_id = str(arguments.get("seed_id", "")).strip()
    modified_content = str(arguments.get("modified_content", ""))
    test_code = str(arguments.get("test_code", ""))
    if not seed_id or not modified_content or not test_code:
        return {"ok": False, "gate_passed": False, "gate_reason": "missing_required_arguments"}

    seeds_dir = env_path("ADT_SEEDS_DIR")
    cache_repos = env_path("ADT_CACHE_REPOS_DIR")
    image = os.environ.get("ADT_GO_DOCKER_IMAGE", "adt-go-sandbox:latest")
    if seeds_dir is None or cache_repos is None:
        return {"ok": False, "gate_passed": False, "gate_reason": "sandbox_env_not_configured"}

    seed_file = seeds_dir / f"{seed_id}.json"
    if not seed_file.is_file():
        return {"ok": False, "gate_passed": False, "gate_reason": f"unknown_seed:{seed_id}"}
    seed = json.loads(seed_file.read_text(encoding="utf-8"))
    repo_dir = cache_repos / str(seed.get("repo", ""))
    file_path = str(seed.get("file_path", ""))
    if not repo_dir.is_dir() or not file_path:
        return {"ok": False, "gate_passed": False, "gate_reason": "missing_cached_go_repo"}
    commit = str(seed.get("commit", ""))
    original_src = (
        (repo_dir / file_path).read_text(encoding="utf-8", errors="replace")
        if (repo_dir / file_path).is_file()
        else ""
    )
    pkg_rel = Path(file_path).parent
    pkg_spec = "." if str(pkg_rel) in ("", ".") else f"./{pkg_rel.as_posix()}"

    def run_variant(patched: bool, run_all: bool = False) -> tuple[int, str]:
        nonlocal original_src
        with tempfile.TemporaryDirectory(prefix="adt-go-") as tmp:
            work = Path(tmp)
            materialize_commit(repo_dir, work, commit)
            if not patched and not run_all and (work / file_path).is_file():
                original_src = (work / file_path).read_text(encoding="utf-8", errors="replace")
            if patched:
                (work / file_path).write_text(modified_content, encoding="utf-8")
            test_dir = work / pkg_rel
            test_dir.mkdir(parents=True, exist_ok=True)
            (test_dir / "adt_verify_test.go").write_text(test_code, encoding="utf-8")
            go_cmd = "go test -count=1 ./..." if run_all else f"go test -v -count=1 -run '^TestADT' {pkg_spec}"
            proc = subprocess.run(
                [
                    "docker", "run", "--rm", "--network=none",
                    "-v", f"{work.resolve()}:/work",
                    "-e", "HOME=/tmp",
                    image, "sh", "-c", go_cmd,
                ],
                capture_output=True, text=True, errors="replace", timeout=120,
            )
            return proc.returncode, (proc.stdout + "\n" + proc.stderr).strip()

    orig_rc, orig_out = run_variant(False)
    patch_rc, patch_out = run_variant(True)
    exist_rc, exist_out = (run_variant(True, run_all=True) if patch_rc == 0 else (1, ""))
    lines_changed = count_lines_changed(original_src, modified_content)
    gate_passed = (orig_rc != 0 and patch_rc == 0 and exist_rc == 0)
    if orig_rc == 0:
        reason = "original_test_did_not_fail"
    elif patch_rc != 0:
        reason = "patched_test_failed"
    elif exist_rc != 0:
        reason = "existing_tests_failed"
    else:
        reason = "fail_before_pass_after_no_regression"
    return {
        "ok": True,
        "gate_passed": gate_passed,
        "gate_reason": reason,
        "lines_changed": lines_changed,
        "original_test_failed": orig_rc != 0,
        "patched_test_passed": patch_rc == 0,
        "existing_tests_passed": exist_rc == 0,
        "original_excerpt": truncate(orig_out),
        "patched_excerpt": truncate(patch_out if exist_rc == 0 else exist_out),
    }


def send_json(obj: dict[str, object]) -> None:
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def handle_request(req: dict[str, object]) -> None:
    req_id = req.get("id")
    method = str(req.get("method", ""))
    params = req.get("params") or {}

    # Notifications have no id and expect no reply.
    if req_id is None:
        return

    if method == "initialize":
        client_proto = str(params.get("protocolVersion", "2024-11-05")) if isinstance(params, dict) else "2024-11-05"
        proto = client_proto if client_proto in SUPPORTED_PROTOCOLS else "2024-11-05"
        send_json(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": proto,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "adt-sandbox", "version": "0.1.0"},
                },
            }
        )
        return

    if method == "ping":
        send_json({"jsonrpc": "2.0", "id": req_id, "result": {}})
        return

    if method == "tools/list":
        send_json(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "tools": [
                        {
                            "name": "verify_rust_patch",
                            "description": (
                                "Verify a candidate Rust module patch inside an offline Docker container. "
                                "Runs the verification test on the unmodified file (fail-before), "
                                "then on the patched file (pass-after), then runs the crate's existing library tests."
                            ),
                            "inputSchema": {
                                "type": "object",
                                "properties": {
                                    "seed_id": {"type": "string"},
                                    "modified_content": {"type": "string"},
                                    "test_code": {"type": "string"},
                                    "test_name": {"type": "string"},
                                },
                                "required": ["seed_id", "modified_content", "test_code"],
                                "additionalProperties": False,
                            },
                        },
                        {
                            "name": "verify_python_patch",
                            "description": (
                                "Verify a candidate Python module patch inside an offline Docker pytest container. "
                                "Runs the verification test on the unmodified file (fail-before), "
                                "then on the patched file (pass-after), then runs focused existing tests."
                            ),
                            "inputSchema": {
                                "type": "object",
                                "properties": {
                                    "seed_id": {"type": "string"},
                                    "modified_content": {"type": "string"},
                                    "test_code": {"type": "string"},
                                    "test_name": {"type": "string"},
                                },
                                "required": ["seed_id", "modified_content", "test_code"],
                                "additionalProperties": False,
                            },
                        },
                        {
                            "name": "verify_js_patch",
                            "description": (
                                "Verify a candidate JavaScript module patch inside an offline Docker Node 22 container. "
                                "Runs node --test on the unmodified file (fail-before), "
                                "then on the patched file (pass-after), then runs node --check."
                            ),
                            "inputSchema": {
                                "type": "object",
                                "properties": {
                                    "seed_id": {"type": "string"},
                                    "modified_content": {"type": "string"},
                                    "test_code": {"type": "string"},
                                    "test_name": {"type": "string"},
                                },
                                "required": ["seed_id", "modified_content", "test_code"],
                                "additionalProperties": False,
                            },
                        },
                        {
                            "name": "verify_cpp_patch",
                            "description": (
                                "Verify a candidate C++20 header patch inside an offline Docker Clang + lld + Boost container "
                                "with ASan/UBSan and an allocation counter. Runs fail-before, pass-after, and reports compile time and preprocessed KB."
                            ),
                            "inputSchema": {
                                "type": "object",
                                "properties": {
                                    "seed_id": {"type": "string"},
                                    "modified_content": {"type": "string"},
                                    "test_code": {"type": "string"},
                                    "test_name": {"type": "string"},
                                },
                                "required": ["seed_id", "modified_content", "test_code"],
                                "additionalProperties": False,
                            },
                        },
                        {
                            "name": "verify_c_patch",
                            "description": (
                                "Verify a candidate C11 patch inside an offline Docker Clang + lld container with ASan/UBSan. "
                                "Runs fail-before and pass-after against the pinned repository sources."
                            ),
                            "inputSchema": {
                                "type": "object",
                                "properties": {
                                    "seed_id": {"type": "string"},
                                    "modified_content": {"type": "string"},
                                    "test_code": {"type": "string"},
                                    "test_name": {"type": "string"},
                                },
                                "required": ["seed_id", "modified_content", "test_code"],
                                "additionalProperties": False,
                            },
                        },
                        {
                            "name": "verify_go_patch",
                            "description": (
                                "Verify a candidate Go patch inside an offline Docker Go 1.24 container. "
                                "Runs TestADT fail-before, pass-after, and full go test ./... regression checks."
                            ),
                            "inputSchema": {
                                "type": "object",
                                "properties": {
                                    "seed_id": {"type": "string"},
                                    "modified_content": {"type": "string"},
                                    "test_code": {"type": "string"},
                                    "test_name": {"type": "string"},
                                },
                                "required": ["seed_id", "modified_content", "test_code"],
                                "additionalProperties": False,
                            },
                        },
                    ]
                },
            }
        )
        return

    if method == "tools/call":
        name = params.get("name") if isinstance(params, dict) else None
        arguments = params.get("arguments") if isinstance(params, dict) else {}
        if name == "verify_rust_patch" and isinstance(arguments, dict):
            result = verify_rust_patch(arguments)
        elif name == "verify_python_patch" and isinstance(arguments, dict):
            result = verify_python_patch(arguments)
        elif name == "verify_js_patch" and isinstance(arguments, dict):
            result = verify_js_patch(arguments)
        elif name == "verify_cpp_patch" and isinstance(arguments, dict):
            result = verify_cpp_patch(arguments)
        elif name == "verify_c_patch" and isinstance(arguments, dict):
            result = verify_c_patch(arguments)
        elif name == "verify_go_patch" and isinstance(arguments, dict):
            result = verify_go_patch(arguments)
        else:
            send_json(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": f"Unknown tool: {name}"},
                }
            )
            return
        send_json(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(result)}],
                    "isError": not bool(result.get("ok", False)),
                },
            }
        )
        return

    # Method not found (causes modern MCP clients probing server/discover to fall back to initialize).
    send_json(
        {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }
    )


def warm_crates(repo_root: Path, crates: list[str], image: str, cache_volume: str) -> int:
    with tempfile.TemporaryDirectory(prefix="adt-warm-") as tmp:
        work = Path(tmp)
        copy_repo_snapshot(repo_root, work)
        for crate in crates:
            tvol = target_volume_name(repo_root.name, crate)
            print(f"Warming Cargo cache + target volume '{tvol}' for crate '{crate}'...", flush=True)
            with volume_lock(tvol):
                rc, out = run_docker_cargo(
                    work,
                    ["test", "-p", crate, "--lib", "--no-run"],
                    image=image,
                    cache_volume=cache_volume,
                    target_volume=tvol,
                    network="bridge",
                    timeout_s=600,
                )
            if rc != 0:
                print(f"Failed warming {crate} (exit {rc}):\n{truncate(out, 2000)}", file=sys.stderr)
                return rc
            print(f"Warmed {crate} cleanly.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="adt-sandbox stdio MCP server.")
    parser.add_argument("--warm-crate", action="append", default=[], help="Pre-fetch dependencies for crate into Docker cache volume.")
    parser.add_argument("--repo", default="", help="Repo root for --warm-crate.")
    parser.add_argument("--image", default=os.environ.get("ADT_DOCKER_IMAGE", "adt-rust-sandbox:latest"))
    parser.add_argument("--cache-volume", default=os.environ.get("ADT_CARGO_CACHE_VOLUME", "adt-cargo-cache"))
    args = parser.parse_args()

    if args.warm_crate:
        repo = Path(args.repo).resolve() if args.repo else env_path("ADT_REPO_ROOT")
        if repo is None or not repo.is_dir():
            raise SystemExit("--repo or ADT_REPO_ROOT required for --warm-crate")
        return warm_crates(repo, args.warm_crate, args.image, args.cache_volume)

    for line in sys.stdin:
        text = line.strip()
        if not text:
            continue
        try:
            req = json.loads(text)
        except json.JSONDecodeError as exc:
            send_json({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}})
            continue
        if isinstance(req, dict):
            handle_request(req)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
