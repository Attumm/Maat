"""Startup Cost & One-Shot Execution Benchmark.

Measures process startup cost (T_startup: interpreter startup, module loading,
dynamic linking of C/Rust shared libraries, and one-time schema compilation)
plus single-pass validation cost inside a fresh OS process for nested
dictionary payloads of:
  1 KB, 100 KB, 1 MB, 10 MB, and 100 MB

Collects per-invocation:
  - End-to-end process wall time (ms), startup cost / import+compile time (ms),
    JSON parse time (ms), and single-pass validation time (ms)
  - CPU time: user (ms), sys/kernel (ms), total CPU (ms), and hardware CPU
    instructions retired (millions, macOS XNU rusage_info_v4)
  - Kernel syscalls: Unix BSD syscalls + Mach traps (macOS PROC_PIDTASKINFO)
  - Memory: Max RSS (MiB) and Peak Physical Memory Footprint (MiB)
  - OS paging/scheduling: page faults and context switches
"""

import argparse
import ctypes
import json
import os
from pathlib import Path
import resource
from statistics import median, stdev as _stdev
import subprocess
import sys
import tempfile
import time

REPO_ROOT = Path(__file__).resolve().parent.parent

PAYLOAD_TARGETS = [
    ('1KB', 1024),
    ('100KB', 100 * 1024),
    ('1MB', 1024 * 1024),
    ('10MB', 10 * 1024 * 1024),
    ('100MB', 100 * 1024 * 1024),
]

MODES = ('maat_dict', 'maat_class', 'maat_pydantic', 'pydantic_v2')


class _ProcTaskInfo(ctypes.Structure):
    _fields_ = [
        ('pti_virtual_size', ctypes.c_uint64),
        ('pti_resident_size', ctypes.c_uint64),
        ('pti_total_user', ctypes.c_uint64),
        ('pti_total_system', ctypes.c_uint64),
        ('pti_threads_user', ctypes.c_uint64),
        ('pti_threads_system', ctypes.c_uint64),
        ('pti_policy', ctypes.c_int32),
        ('pti_faults', ctypes.c_int32),
        ('pti_pageins', ctypes.c_int32),
        ('pti_cow_faults', ctypes.c_int32),
        ('pti_messages_sent', ctypes.c_int32),
        ('pti_messages_received', ctypes.c_int32),
        ('pti_syscalls_mach', ctypes.c_int32),
        ('pti_syscalls_unix', ctypes.c_int32),
        ('pti_csw', ctypes.c_int32),
        ('pti_threadnum', ctypes.c_int32),
        ('pti_numrunning', ctypes.c_int32),
        ('pti_priority', ctypes.c_int32),
    ]


class _RusageInfoV4(ctypes.Structure):
    _fields_ = [
        ('ri_uuid', ctypes.c_uint8 * 16),
        ('ri_user_time', ctypes.c_uint64),
        ('ri_system_time', ctypes.c_uint64),
        ('ri_pkg_idle_wkups', ctypes.c_uint64),
        ('ri_interrupt_wkups', ctypes.c_uint64),
        ('ri_pageins', ctypes.c_uint64),
        ('ri_wired_size', ctypes.c_uint64),
        ('ri_resident_size', ctypes.c_uint64),
        ('ri_phys_footprint', ctypes.c_uint64),
        ('ri_proc_start_abstime', ctypes.c_uint64),
        ('ri_proc_exit_abstime', ctypes.c_uint64),
        ('ri_child_user_time', ctypes.c_uint64),
        ('ri_child_system_time', ctypes.c_uint64),
        ('ri_child_pkg_idle_wkups', ctypes.c_uint64),
        ('ri_child_interrupt_wkups', ctypes.c_uint64),
        ('ri_child_pageins', ctypes.c_uint64),
        ('ri_child_elapsed_abstime', ctypes.c_uint64),
        ('ri_diskio_bytesread', ctypes.c_uint64),
        ('ri_diskio_byteswritten', ctypes.c_uint64),
        ('ri_cpu_time_qos_default', ctypes.c_uint64),
        ('ri_cpu_time_qos_maintenance', ctypes.c_uint64),
        ('ri_cpu_time_qos_background', ctypes.c_uint64),
        ('ri_cpu_time_qos_utility', ctypes.c_uint64),
        ('ri_cpu_time_qos_legacy', ctypes.c_uint64),
        ('ri_cpu_time_qos_user_initiated', ctypes.c_uint64),
        ('ri_cpu_time_qos_user_interactive', ctypes.c_uint64),
        ('ri_billed_system_time', ctypes.c_uint64),
        ('ri_serviced_system_time', ctypes.c_uint64),
        ('ri_logical_writes', ctypes.c_uint64),
        ('ri_lifetime_max_phys_footprint', ctypes.c_uint64),
        ('ri_instructions', ctypes.c_uint64),
        ('ri_cycles', ctypes.c_uint64),
        ('ri_billed_energy', ctypes.c_uint64),
        ('ri_serviced_energy', ctypes.c_uint64),
        ('ri_interval_max_phys_footprint', ctypes.c_uint64),
        ('ri_runnable_time', ctypes.c_uint64),
    ]


def _snapshot_self_os_counters():
    ru = resource.getrusage(resource.RUSAGE_SELF)
    rss_div = (1024.0 * 1024.0) if sys.platform == 'darwin' else 1024.0
    out = {
        'user_ms': ru.ru_utime * 1000.0,
        'sys_ms': ru.ru_stime * 1000.0,
        'cpu_ms': (ru.ru_utime + ru.ru_stime) * 1000.0,
        'rss_mb': ru.ru_maxrss / rss_div,
        'footprint_mb': ru.ru_maxrss / rss_div,
        'unix_syscalls': 0,
        'mach_syscalls': 0,
        'total_syscalls': 0,
        'faults': ru.ru_minflt + ru.ru_majflt,
        'csw': ru.ru_nvcsw + ru.ru_nivcsw,
        'instr_m': 0.0,
    }
    if sys.platform == 'darwin':
        libc = ctypes.CDLL('/usr/lib/libSystem.B.dylib')
        libc.proc_pidinfo.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int]
        libc.proc_pidinfo.restype = ctypes.c_int
        libc.proc_pid_rusage.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
        libc.proc_pid_rusage.restype = ctypes.c_int
        pid = os.getpid()
        pti = _ProcTaskInfo()
        if libc.proc_pidinfo(pid, 4, 0, ctypes.byref(pti), ctypes.sizeof(pti)) > 0:
            out['unix_syscalls'] = int(pti.pti_syscalls_unix)
            out['mach_syscalls'] = int(pti.pti_syscalls_mach)
            out['total_syscalls'] = int(pti.pti_syscalls_unix + pti.pti_syscalls_mach)
            out['faults'] = int(pti.pti_faults)
            out['csw'] = int(pti.pti_csw)
        ri = _RusageInfoV4()
        if libc.proc_pid_rusage(pid, 4, ctypes.byref(ri)) == 0:
            out['footprint_mb'] = ri.ri_lifetime_max_phys_footprint / (1024.0 * 1024.0)
            out['instr_m'] = ri.ri_instructions / 1_000_000.0
    return out


def _run_child_worker(mode: str, payload_file: str) -> None:
    t0 = time.perf_counter()
    if mode == 'maat_dict':
        from maat import validate

        record_schema = {
            'id': {'type': 'int', 'min_amount': 1},
            'tenant': {'type': 'str', 'min_length': 2, 'max_length': 64},
            'score': {'type': 'float'},
            'body': {'type': 'str', 'min_length': 1, 'max_length': 2048},
            'meta': {
                'type': 'dict',
                'nested': {
                    'shard': {'type': 'int', 'min_amount': 0},
                    'env': {'type': 'str', 'min_length': 2, 'max_length': 16},
                },
            },
        }
        batch_schema = {
            'request_id': {'type': 'str', 'min_length': 8, 'max_length': 64},
            'service': {'type': 'str', 'min_length': 2, 'max_length': 32},
            'version': {'type': 'int', 'min_amount': 1},
            'records': {'type': 'list_dicts', 'nested': record_schema},
        }
        run_once = lambda d: validate(d, batch_schema)  # noqa: E731
    elif mode == 'maat_class':
        from typing import List
        from maat import ClassAdaptor

        class Meta:
            shard: int = {'min_amount': 0}
            env: str = {'min_length': 2, 'max_length': 16}

        class Record:
            id: int = {'min_amount': 1}
            tenant: str = {'min_length': 2, 'max_length': 64}
            score: float
            body: str = {'min_length': 1, 'max_length': 2048}
            meta: Meta

        class Batch:
            request_id: str = {'min_length': 8, 'max_length': 64}
            service: str = {'min_length': 2, 'max_length': 32}
            version: int = {'min_amount': 1}
            records: List[Record]

        adaptor = ClassAdaptor(Batch)
        run_once = adaptor.validate
    elif mode in ('maat_pydantic', 'pydantic_v2'):
        from typing import Annotated, List
        if mode == 'maat_pydantic':
            from maat import BaseModel, ConfigDict, Field
        else:
            from pydantic import BaseModel, ConfigDict, Field

        class Meta(BaseModel):
            model_config = ConfigDict(extra='forbid')
            shard: Annotated[int, Field(ge=0)]
            env: Annotated[str, Field(min_length=2, max_length=16)]

        class Record(BaseModel):
            model_config = ConfigDict(extra='forbid')
            id: Annotated[int, Field(ge=1)]
            tenant: Annotated[str, Field(min_length=2, max_length=64)]
            score: float
            body: Annotated[str, Field(min_length=1, max_length=2048)]
            meta: Meta

        class Batch(BaseModel):
            model_config = ConfigDict(extra='forbid')
            request_id: Annotated[str, Field(min_length=8, max_length=64)]
            service: Annotated[str, Field(min_length=2, max_length=32)]
            version: Annotated[int, Field(ge=1)]
            records: List[Record]

        run_once = Batch.model_validate
    else:
        raise ValueError(f'Unknown mode: {mode}')

    t1 = time.perf_counter()
    with open(payload_file, 'rb') as fh:
        raw_bytes = fh.read()
    data = json.loads(raw_bytes)
    del raw_bytes
    t2 = time.perf_counter()
    res = run_once(data)
    t3 = time.perf_counter()

    rec_count = len(res['records']) if isinstance(res, dict) else len(res.records)
    stats = _snapshot_self_os_counters()
    stats.update({
        'import_ms': (t1 - t0) * 1000.0,
        'json_ms': (t2 - t1) * 1000.0,
        'val_ms': (t3 - t2) * 1000.0,
        'records': rec_count,
    })
    sys.stdout.write(json.dumps(stats) + '\n')


def _build_payload_file(path: Path, target_bytes: int) -> int:
    header = {
        'request_id': 'req-startup-bench-0000001',
        'service': 'ingest-gateway',
        'version': 2,
        'records': [],
    }
    base_overhead = len(json.dumps(header, separators=(',', ':')).encode('utf-8'))
    sample_body = 'x' * 820
    sample_rec = {
        'id': 1000,
        'tenant': 'acme-production',
        'score': 98.75,
        'body': sample_body,
        'meta': {'shard': 7, 'env': 'prod'},
    }
    rec_bytes = len(json.dumps(sample_rec, separators=(',', ':')).encode('utf-8')) + 1
    if target_bytes <= 2048:
        pad_len = max(16, target_bytes - base_overhead - (rec_bytes - len(sample_body)))
        records = [{**sample_rec, 'id': 1, 'body': 'a' * min(pad_len, 2000)}]
    else:
        n_recs = max(1, (target_bytes - base_overhead) // rec_bytes)
        records = [
            {
                'id': i + 1,
                'tenant': 'acme-production',
                'score': 98.75,
                'body': sample_body,
                'meta': {'shard': i & 15, 'env': 'prod'},
            }
            for i in range(n_recs)
        ]
    header['records'] = records
    encoded = json.dumps(header, separators=(',', ':')).encode('utf-8')
    path.write_bytes(encoded)
    return len(encoded)


def _spawn_one_shot(python_bin: str, mode: str, payload_path: Path) -> dict:
    env = dict(os.environ)
    env['PYTHONPATH'] = str(REPO_ROOT)
    t_start = time.perf_counter()
    proc = subprocess.run(
        [python_bin, __file__, '--worker', mode, str(payload_path)],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    wall_ms = (time.perf_counter() - t_start) * 1000.0
    stats = json.loads(proc.stdout.strip().splitlines()[-1])
    stats['wall_ms'] = wall_ms
    return stats


def _summary_stats(runs: list) -> dict:
    keys = ('wall_ms', 'import_ms', 'json_ms', 'val_ms', 'user_ms', 'sys_ms', 'cpu_ms', 'instr_m', 'total_syscalls', 'unix_syscalls', 'mach_syscalls', 'rss_mb', 'footprint_mb', 'faults', 'csw')
    out = {k: median(r[k] for r in runs) for k in keys}
    out['wall_min'] = min(r['wall_ms'] for r in runs)
    out['wall_sd'] = _stdev([r['wall_ms'] for r in runs]) if len(runs) > 1 else 0.0
    out['val_min'] = min(r['val_ms'] for r in runs)
    out['records'] = runs[0]['records']
    out['runs'] = len(runs)
    return out


def run_suite(runtimes: list, sizes_filter: set, repeats: int, large_repeats: int) -> None:
    with tempfile.TemporaryDirectory(prefix='maat_startup_') as tmp:
        tmp_dir = Path(tmp)
        payload_files = []
        print('Preparing normal nested dict JSON payloads on disk...')
        for label, target_b in PAYLOAD_TARGETS:
            if sizes_filter and label not in sizes_filter:
                continue
            p = tmp_dir / f'payload_{label}.json'
            actual_b = _build_payload_file(p, target_b)
            payload_files.append((label, actual_b, p))
            print(f'  {label:>5}: {actual_b / 1024.0:10.1f} KiB ({p.name})')
        print()

        header_cols = (
            f"{'Runtime':<8} | {'Size':>5} | {'Validator':<13} | {'N':>2} | {'Wall ms (±sd)':>15} | "
            f"{'Startup':>7} | {'Val ms':>7} | {'User ms':>7} | {'Kern ms':>7} | "
            f"{'Instr M':>7} | {'Syscalls (u+m)':>17} | {'Mem MiB':>7} | {'Faults':>6}"
        )
        sep = '-' * len(header_cols)
        print(header_cols)
        print(sep)

        for rt_label, py_bin in runtimes:
            for size_label, actual_b, p_path in payload_files:
                reps = repeats if actual_b <= 12 * 1024 * 1024 else large_repeats
                for mode in MODES:
                    runs = [_spawn_one_shot(py_bin, mode, p_path) for _ in range(reps)]
                    m = _summary_stats(runs)
                    wall_str = f"{m['wall_ms']:6.1f} (±{m['wall_sd']:4.1f})"
                    sc_str = f"{int(m['total_syscalls'])} ({int(m['unix_syscalls'])}+{int(m['mach_syscalls'])})"
                    mem_mb = max(m['rss_mb'], m['footprint_mb'])
                    print(
                        f"{rt_label:<8} | {size_label:>5} | {mode:<13} | {m['runs']:2d} | {wall_str:>15} | "
                        f"{m['import_ms']:7.1f} | {m['val_ms']:7.2f} | {m['user_ms']:7.1f} | {m['sys_ms']:7.1f} | "
                        f"{m['instr_m']:7.1f} | {sc_str:>17} | {mem_mb:7.1f} | {int(m['faults']):6d}"
                    )
                print(sep)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--worker', nargs=2, metavar=('MODE', 'PAYLOAD_FILE'))
    parser.add_argument('--python', default=sys.executable)
    parser.add_argument('--sizes', default='', help='Comma-separated subset e.g. 1KB,100KB,1MB')
    parser.add_argument('--repeats', type=int, default=5, help='Fresh-process repeats for <=10MB')
    parser.add_argument('--large-repeats', type=int, default=3, help='Fresh-process repeats for 100MB')
    args = parser.parse_args()

    if args.worker:
        _run_child_worker(args.worker[0], args.worker[1])
        return

    runtimes = [(f'Python {sys.version_info.major}.{sys.version_info.minor}', args.python)]
    sizes_filter = {s.strip() for s in args.sizes.split(',') if s.strip()}
    run_suite(runtimes, sizes_filter, args.repeats, args.large_repeats)


if __name__ == '__main__':
    main()
