"""Local Windows regression with pywin32. Each test gets a separate bounded Job Object.

Run with --blender <exe> (repeatable) and --addon <zip> for the Blender tests.
With no Blender paths, only the Python regressions run.
"""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import win32api
import win32event
import win32job
import win32process


ROOT = Path(__file__).resolve().parents[1]


def run(command, env, memory_mib):
    # Suspend before importing Python packages so descendants inherit the same budget.
    job = win32job.CreateJobObject(None, "")
    cls = win32job.JobObjectExtendedLimitInformation
    limits = win32job.QueryInformationJobObject(job, cls)
    limits["BasicLimitInformation"]["LimitFlags"] = (
        win32job.JOB_OBJECT_LIMIT_JOB_MEMORY | win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    )
    limits["JobMemoryLimit"] = memory_mib * 1024**2
    win32job.SetInformationJobObject(job, cls, limits)
    line = subprocess.list2cmdline(command)
    print(f"Running {line}", flush=True)
    proc, thread, _, _ = win32process.CreateProcess(
        None, line, None, None, True, win32process.CREATE_SUSPENDED,
        env, str(ROOT), win32process.STARTUPINFO(),
    )
    try:
        try:
            win32job.AssignProcessToJobObject(job, proc)
        except BaseException:
            win32api.TerminateProcess(proc, 1)
            raise
        win32process.ResumeThread(thread)
        while win32event.WaitForSingleObject(proc, 250) == win32event.WAIT_TIMEOUT:
            pass
        code = win32process.GetExitCodeProcess(proc)
        peak = win32job.QueryInformationJobObject(job, cls)["PeakJobMemoryUsed"]
        print(f"Exit {code}, peak {peak / 1024**2:.1f} MiB", flush=True)
        if code:
            raise subprocess.CalledProcessError(code, command)
    finally:
        thread.Close()
        proc.Close()
        job.Close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blender", action="append", default=[], type=Path)
    parser.add_argument("--addon", type=Path)
    parser.add_argument("--memory-mib", type=int, default=4096)
    args = parser.parse_args()
    if args.blender and not args.addon:
        parser.error("--addon is needed for installation and packaging tests")
    env = dict(os.environ, PYTHONUTF8="1", OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
    run([sys.executable, "-m", "pytest", "tests", "-q"], env, args.memory_mib)
    for name in ("material_bake_smoke", "frame_profile_extract_smoke",
                 "export_buffers_regression", "profile_contract_smoke"):
        run([sys.executable, ROOT / "tests" / (name + ".py")], env, args.memory_mib)
    for exe in args.blender:
        cases = sorted((ROOT / "tests").glob("blender*smoke.py"))
        cases.append(ROOT / "tests" / "material_bake_blender_smoke.py")
        for case in cases:
            with tempfile.TemporaryDirectory(prefix="gmi-regression-") as tmp:
                local = dict(env, TEMP=tmp, TMP=tmp)
                for key in ("CONFIG", "SCRIPTS", "EXTENSIONS"):
                    path = Path(tmp) / key
                    path.mkdir()
                    local["BLENDER_USER_" + key] = str(path)
                command = [exe.resolve(), "--background", "--factory-startup", "--disable-autoexec",
                           "--threads", "2", "--python-exit-code", "1", "--python", case]
                if case.stem in ("blender_install_smoke", "blender_vendored_pack_smoke"):
                    command += ["--", args.addon.resolve()]
                run(command, local, args.memory_mib)


if __name__ == "__main__":
    main()
