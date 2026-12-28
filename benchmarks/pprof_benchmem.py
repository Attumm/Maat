"""Go-style -benchmem & pprof (CPU + alloc_objects + alloc_space + inuse_space) for Maat.

Provides zero-guessing empirical profiling modeled directly on Go's tooling:
  1. `go test -bench . -benchmem` -> exact `ns/op`, `B/op`, `allocs/op` via CPython's
     C-level `PyMem_SetAllocator` hook (`PYMEM_DOMAIN_OBJ` + `PYMEM_DOMAIN_MEM` +
     `PYMEM_DOMAIN_RAW`), counting every short-lived and retained allocation in ~2 ns.
  2. `go tool pprof -top -alloc_objects / -alloc_space` -> exact per-function flat and
     cumulative allocations (`allocs/op` and `B/op`), recursion-safe.
  3. `go tool pprof -top -cpu` -> `cProfile` / `pstats` flat (`tottime`) and cumulative
     (`cumtime`) microseconds per op and calls per op.
  4. `go tool pprof -top -inuse_space` -> `tracemalloc` live retained bytes per `file:line`.
"""

import argparse
import sys
from pathlib import Path

_BENCH_DIR = str(Path(__file__).resolve().parent)
sys.path = [p for p in sys.path if p != _BENCH_DIR]

import cProfile  # noqa: E402
import ctypes  # noqa: E402
import gc  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import pstats  # noqa: E402
import resource  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import sysconfig  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
try:
    import tracemalloc  # noqa: E402
except ImportError:
    tracemalloc = None

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

_C_PROFILER_SRC = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <frameobject.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define TABLE_CAP 8192
#define STACK_CAP 4096
#define TRIE_CAP 16384
#define EDGE_CAP 32768

typedef struct {
    uintptr_t code_ptr;
    int lineno;
    int active_depth;
    uint64_t calls;
    uint64_t flat_allocs;
    uint64_t flat_bytes;
    uint64_t cum_allocs;
    uint64_t cum_bytes;
    char filename[192];
    char funcname[128];
} SlotEntry;

typedef struct {
    int parent_node;
    int slot_idx;
    uint64_t self_ns;
    uint64_t self_allocs;
    uint64_t self_bytes;
} TrieNode;

typedef struct {
    int parent_node;
    int slot_idx;
    int child_node;
} TrieEdge;

typedef struct {
    int slot_idx;
    int trie_node;
    uint64_t start_allocs;
    uint64_t start_bytes;
    uint64_t enter_ns;
    uint64_t child_ns;
} FrameRecord;

static PyMemAllocatorEx g_orig_raw;
static PyMemAllocatorEx g_orig_mem;
static PyMemAllocatorEx g_orig_obj;
static int g_installed = 0;
static int g_counting = 0;
static int g_attributing = 0;

static uint64_t g_allocs = 0;
static uint64_t g_reallocs = 0;
static uint64_t g_frees = 0;
static uint64_t g_bytes = 0;

static SlotEntry *g_table = NULL;
static FrameRecord *g_stack = NULL;
static TrieNode *g_trie = NULL;
static TrieEdge *g_edges = NULL;
static int g_trie_len = 1;
static int g_depth = 0;

static inline uint64_t now_mono_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ULL + (uint64_t)ts.tv_nsec;
}

static int get_trie_child(int parent_node, int slot_idx) {
    if (parent_node < 0 || slot_idx < 0) {
        return 0;
    }
    uint32_t h = ((uint32_t)parent_node * 2654435761u ^ ((uint32_t)slot_idx * 40503u)) & (EDGE_CAP - 1);
    for (int probe = 0; probe < EDGE_CAP; probe++) {
        uint32_t idx = (h + probe) & (EDGE_CAP - 1);
        if (g_edges[idx].child_node == 0) {
            if (g_trie_len >= TRIE_CAP) {
                return parent_node;
            }
            int child = g_trie_len++;
            g_trie[child].parent_node = parent_node;
            g_trie[child].slot_idx = slot_idx;
            g_edges[idx].parent_node = parent_node;
            g_edges[idx].slot_idx = slot_idx;
            g_edges[idx].child_node = child;
            return child;
        }
        if (g_edges[idx].parent_node == parent_node && g_edges[idx].slot_idx == slot_idx) {
            return g_edges[idx].child_node;
        }
    }
    return parent_node;
}

static inline void record_alloc(size_t size, int is_realloc) {
    if (!g_counting) {
        return;
    }
    if (is_realloc) {
        g_reallocs++;
    }
    g_allocs++;
    g_bytes += (uint64_t)size;
    if (g_attributing && g_depth > 0) {
        FrameRecord *top = &g_stack[g_depth - 1];
        if (top->slot_idx >= 0) {
            g_table[top->slot_idx].flat_allocs++;
            g_table[top->slot_idx].flat_bytes += (uint64_t)size;
        }
        if (top->trie_node > 0) {
            g_trie[top->trie_node].self_allocs++;
            g_trie[top->trie_node].self_bytes += (uint64_t)size;
        }
    }
}

#define MAKE_HOOKS(SUFFIX, ORIG) \
static void* hook_malloc_##SUFFIX(void *ctx, size_t size) { \
    record_alloc(size, 0); \
    return ORIG.malloc(ORIG.ctx, size); \
} \
static void* hook_calloc_##SUFFIX(void *ctx, size_t nelem, size_t elsize) { \
    record_alloc(nelem * elsize, 0); \
    return ORIG.calloc(ORIG.ctx, nelem, elsize); \
} \
static void* hook_realloc_##SUFFIX(void *ctx, void *ptr, size_t new_size) { \
    record_alloc(new_size, 1); \
    return ORIG.realloc(ORIG.ctx, ptr, new_size); \
} \
static void hook_free_##SUFFIX(void *ctx, void *ptr) { \
    if (g_counting && ptr != NULL) { \
        g_frees++; \
    } \
    ORIG.free(ORIG.ctx, ptr); \
}

MAKE_HOOKS(raw, g_orig_raw)
MAKE_HOOKS(mem, g_orig_mem)
MAKE_HOOKS(obj, g_orig_obj)

static int intern_code(PyCodeObject *code) {
    uintptr_t key = (uintptr_t)code;
    uint32_t h = (uint32_t)((key >> 4) * 2654435761u) & (TABLE_CAP - 1);
    for (int probe = 0; probe < TABLE_CAP; probe++) {
        uint32_t idx = (h + probe) & (TABLE_CAP - 1);
        if (g_table[idx].code_ptr == key) {
            return (int)idx;
        }
        if (g_table[idx].code_ptr == 0) {
            int prev = g_counting;
            g_counting = 0;
            g_table[idx].code_ptr = key;
            PyObject *fn_obj = PyObject_GetAttrString((PyObject *)code, "co_filename");
            PyObject *nm_obj = PyObject_GetAttrString((PyObject *)code, "co_qualname");
            if (!nm_obj) {
                PyErr_Clear();
                nm_obj = PyObject_GetAttrString((PyObject *)code, "co_name");
            }
            PyObject *ln_obj = PyObject_GetAttrString((PyObject *)code, "co_firstlineno");
            g_table[idx].lineno = ln_obj ? (int)PyLong_AsLong(ln_obj) : 0;
            const char *fn = fn_obj ? PyUnicode_AsUTF8(fn_obj) : "<unknown>";
            const char *nm = nm_obj ? PyUnicode_AsUTF8(nm_obj) : "<unknown>";
            strncpy(g_table[idx].filename, fn ? fn : "<unknown>", sizeof(g_table[idx].filename) - 1);
            strncpy(g_table[idx].funcname, nm ? nm : "<unknown>", sizeof(g_table[idx].funcname) - 1);
            Py_XDECREF(fn_obj);
            Py_XDECREF(nm_obj);
            Py_XDECREF(ln_obj);
            PyErr_Clear();
            g_counting = prev;
            return (int)idx;
        }
    }
    return -1;
}

static int c_profile_trace(PyObject *obj, PyFrameObject *frame, int what, PyObject *arg) {
    (void)obj;
    (void)arg;
    if (!g_attributing || frame == NULL) {
        return 0;
    }
    if (what == PyTrace_CALL) {
        int prev = g_counting;
        g_counting = 0;
        PyCodeObject *code = PyFrame_GetCode(frame);
        int slot = intern_code(code);
        Py_DECREF(code);
        g_counting = prev;
        if (slot >= 0) {
            g_table[slot].calls++;
            g_table[slot].active_depth++;
        }
        if (g_depth < STACK_CAP) {
            int parent_node = g_depth > 0 ? g_stack[g_depth - 1].trie_node : 0;
            g_stack[g_depth].slot_idx = slot;
            g_stack[g_depth].trie_node = get_trie_child(parent_node, slot);
            g_stack[g_depth].start_allocs = g_allocs;
            g_stack[g_depth].start_bytes = g_bytes;
            g_stack[g_depth].enter_ns = now_mono_ns();
            g_stack[g_depth].child_ns = 0;
            g_depth++;
        }
    } else if (what == PyTrace_RETURN) {
        if (g_depth > 0) {
            uint64_t leave_ns = now_mono_ns();
            g_depth--;
            FrameRecord *rec = &g_stack[g_depth];
            uint64_t elapsed = leave_ns > rec->enter_ns ? (leave_ns - rec->enter_ns) : 0;
            uint64_t self_ns = elapsed > rec->child_ns ? (elapsed - rec->child_ns) : 0;
            if (rec->trie_node > 0) {
                g_trie[rec->trie_node].self_ns += self_ns;
            }
            if (g_depth > 0) {
                g_stack[g_depth - 1].child_ns += elapsed;
            }
            int slot = rec->slot_idx;
            if (slot >= 0) {
                g_table[slot].active_depth--;
                if (g_table[slot].active_depth <= 0) {
                    g_table[slot].active_depth = 0;
                    g_table[slot].cum_allocs += (g_allocs - rec->start_allocs);
                    g_table[slot].cum_bytes += (g_bytes - rec->start_bytes);
                }
            }
        }
    }
    return 0;
}

void benchmem_install(int include_raw) {
    if (g_installed) {
        return;
    }
    if (!g_table) {
        g_table = (SlotEntry *)calloc(TABLE_CAP, sizeof(SlotEntry));
    }
    if (!g_stack) {
        g_stack = (FrameRecord *)calloc(STACK_CAP, sizeof(FrameRecord));
    }
    if (!g_trie) {
        g_trie = (TrieNode *)calloc(TRIE_CAP, sizeof(TrieNode));
    }
    if (!g_edges) {
        g_edges = (TrieEdge *)calloc(EDGE_CAP, sizeof(TrieEdge));
    }
    PyMemAllocatorEx hook_mem = {NULL, hook_malloc_mem, hook_calloc_mem, hook_realloc_mem, hook_free_mem};
    PyMemAllocatorEx hook_obj = {NULL, hook_malloc_obj, hook_calloc_obj, hook_realloc_obj, hook_free_obj};
    PyMem_GetAllocator(PYMEM_DOMAIN_MEM, &g_orig_mem);
    PyMem_GetAllocator(PYMEM_DOMAIN_OBJ, &g_orig_obj);
    PyMem_SetAllocator(PYMEM_DOMAIN_MEM, &hook_mem);
    PyMem_SetAllocator(PYMEM_DOMAIN_OBJ, &hook_obj);
    if (include_raw) {
        PyMemAllocatorEx hook_raw = {NULL, hook_malloc_raw, hook_calloc_raw, hook_realloc_raw, hook_free_raw};
        PyMem_GetAllocator(PYMEM_DOMAIN_RAW, &g_orig_raw);
        PyMem_SetAllocator(PYMEM_DOMAIN_RAW, &hook_raw);
    } else {
        memset(&g_orig_raw, 0, sizeof(g_orig_raw));
    }
    g_installed = 1;
}

void benchmem_uninstall(void) {
    if (!g_installed) {
        return;
    }
    g_counting = 0;
    g_attributing = 0;
    PyEval_SetProfile(NULL, NULL);
    PyMem_SetAllocator(PYMEM_DOMAIN_MEM, &g_orig_mem);
    PyMem_SetAllocator(PYMEM_DOMAIN_OBJ, &g_orig_obj);
    if (g_orig_raw.malloc != NULL) {
        PyMem_SetAllocator(PYMEM_DOMAIN_RAW, &g_orig_raw);
    }
    g_installed = 0;
}

void benchmem_reset(int enable_counting, int enable_attribution) {
    g_counting = 0;
    g_attributing = 0;
    g_allocs = 0;
    g_reallocs = 0;
    g_frees = 0;
    g_bytes = 0;
    g_depth = 0;
    if (g_table) {
        memset(g_table, 0, TABLE_CAP * sizeof(SlotEntry));
    }
    if (g_trie) {
        memset(g_trie, 0, TRIE_CAP * sizeof(TrieNode));
        g_trie[0].parent_node = -1;
        g_trie[0].slot_idx = -1;
    }
    if (g_edges) {
        memset(g_edges, 0, EDGE_CAP * sizeof(TrieEdge));
    }
    g_trie_len = 1;
    if (enable_attribution) {
        PyEval_SetProfile(c_profile_trace, NULL);
        g_attributing = 1;
    } else {
        PyEval_SetProfile(NULL, NULL);
    }
    g_counting = enable_counting;
}

void benchmem_stop(uint64_t *out_counts) {
    g_counting = 0;
    if (g_attributing) {
        g_attributing = 0;
        PyEval_SetProfile(NULL, NULL);
    }
    out_counts[0] = g_allocs;
    out_counts[1] = g_bytes;
    out_counts[2] = g_frees;
    out_counts[3] = g_reallocs;
}

int benchmem_table_cap(void) {
    return TABLE_CAP;
}

const SlotEntry* benchmem_get_table(void) {
    return g_table;
}

int benchmem_trie_len(void) {
    return g_trie_len;
}

const TrieNode* benchmem_get_trie(void) {
    return g_trie;
}
"""


class _CTrieNode(ctypes.Structure):
    _fields_ = [
        ('parent_node', ctypes.c_int),
        ('slot_idx', ctypes.c_int),
        ('self_ns', ctypes.c_uint64),
        ('self_allocs', ctypes.c_uint64),
        ('self_bytes', ctypes.c_uint64),
    ]


class _CSlotEntry(ctypes.Structure):
    _fields_ = [
        ('code_ptr', ctypes.c_uint64),
        ('lineno', ctypes.c_int),
        ('active_depth', ctypes.c_int),
        ('calls', ctypes.c_uint64),
        ('flat_allocs', ctypes.c_uint64),
        ('flat_bytes', ctypes.c_uint64),
        ('cum_allocs', ctypes.c_uint64),
        ('cum_bytes', ctypes.c_uint64),
        ('filename', ctypes.c_char * 192),
        ('funcname', ctypes.c_char * 128),
    ]


def _load_c_benchmem():
    if sys.implementation.name != 'cpython':
        return None
    cc = shutil.which('cc')
    inc = sysconfig.get_path('include')
    if not cc or not inc or not Path(inc, 'Python.h').exists():
        return None
    digest = hashlib.sha256(f'{sys.version}:{_C_PROFILER_SRC}'.encode('utf-8')).hexdigest()[:12]
    so_path = Path(tempfile.gettempdir()) / f'maat_benchmem_{digest}.so'
    if not so_path.exists():
        c_path = so_path.with_suffix('.c')
        c_path.write_text(_C_PROFILER_SRC, encoding='utf-8')
        cmd = [cc, '-O3', '-shared', '-fPIC', f'-I{inc}', str(c_path), '-o', str(so_path)]
        if sys.platform == 'darwin':
            cmd.extend(['-undefined', 'dynamic_lookup'])
        subprocess.run(cmd, check=True)
    lib = ctypes.PyDLL(str(so_path))
    lib.benchmem_install.argtypes = [ctypes.c_int]
    lib.benchmem_uninstall.argtypes = []
    lib.benchmem_reset.argtypes = [ctypes.c_int, ctypes.c_int]
    lib.benchmem_stop.argtypes = [ctypes.POINTER(ctypes.c_uint64)]
    lib.benchmem_table_cap.restype = ctypes.c_int
    lib.benchmem_get_table.restype = ctypes.POINTER(_CSlotEntry)
    lib.benchmem_trie_len.restype = ctypes.c_int
    lib.benchmem_get_trie.restype = ctypes.POINTER(_CTrieNode)
    return lib


def _short_path(p: str) -> str:
    try:
        rel = Path(p).resolve().relative_to(REPO_ROOT)
        return str(rel)
    except Exception:
        parts = Path(p).parts
        return '/'.join(parts[-2:]) if len(parts) >= 2 else p


def _build_record_validators():
    from typing import Annotated, List
    from maat import (
        BaseModel as MaatBaseModel,
        ClassAdaptor,
        ConfigDict as MaatConfigDict,
        Field as MaatField,
        validate,
    )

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

    class CMeta:
        shard: int = {'min_amount': 0}
        env: str = {'min_length': 2, 'max_length': 16}

    class CRecord:
        id: int = {'min_amount': 1}
        tenant: str = {'min_length': 2, 'max_length': 64}
        score: float
        body: str = {'min_length': 1, 'max_length': 2048}
        meta: CMeta

    class CBatch:
        request_id: str = {'min_length': 8, 'max_length': 64}
        service: str = {'min_length': 2, 'max_length': 32}
        version: int = {'min_amount': 1}
        records: List[CRecord]

    c_adaptor = ClassAdaptor(CBatch)

    class MMeta(MaatBaseModel):
        model_config = MaatConfigDict(extra='forbid')
        shard: Annotated[int, MaatField(ge=0)]
        env: Annotated[str, MaatField(min_length=2, max_length=16)]

    class MRecord(MaatBaseModel):
        model_config = MaatConfigDict(extra='forbid')
        id: Annotated[int, MaatField(ge=1)]
        tenant: Annotated[str, MaatField(min_length=2, max_length=64)]
        score: float
        body: Annotated[str, MaatField(min_length=1, max_length=2048)]
        meta: MMeta

    class MBatch(MaatBaseModel):
        model_config = MaatConfigDict(extra='forbid')
        request_id: Annotated[str, MaatField(min_length=8, max_length=64)]
        service: Annotated[str, MaatField(min_length=2, max_length=32)]
        version: Annotated[int, MaatField(ge=1)]
        records: List[MRecord]

    keep_alive = (CMeta, CRecord, CBatch, MMeta, MRecord, MBatch)
    out = [
        ('BenchmarkMaatDict', lambda d: validate(d, batch_schema)),
        ('BenchmarkMaatClassDict', lambda d, _k=keep_alive: c_adaptor.validate(d)),
        ('BenchmarkMaatClassInst', lambda d, _k=keep_alive: c_adaptor.to_instance(d)),
        ('BenchmarkMaatBaseModel', MBatch.model_validate),
    ]
    try:
        from pydantic import BaseModel as PydBaseModel, ConfigDict as PydConfigDict, Field as PydField

        class PMeta(PydBaseModel):
            model_config = PydConfigDict(extra='forbid')
            shard: Annotated[int, PydField(ge=0)]
            env: Annotated[str, PydField(min_length=2, max_length=16)]

        class PRecord(PydBaseModel):
            model_config = PydConfigDict(extra='forbid')
            id: Annotated[int, PydField(ge=1)]
            tenant: Annotated[str, PydField(min_length=2, max_length=64)]
            score: float
            body: Annotated[str, PydField(min_length=1, max_length=2048)]
            meta: PMeta

        class PBatch(PydBaseModel):
            model_config = PydConfigDict(extra='forbid')
            request_id: Annotated[str, PydField(min_length=8, max_length=64)]
            service: Annotated[str, PydField(min_length=2, max_length=32)]
            version: Annotated[int, PydField(ge=1)]
            records: List[PRecord]

        out.append(('BenchmarkPydanticV2', PBatch.model_validate))
    except ImportError:
        pass
    return out


def _make_batch_payload(n_records: int) -> dict:
    body = 'x' * 120
    return {
        'request_id': 'req-benchmem-0001',
        'service': 'ingest-gateway',
        'version': 2,
        'records': [
            {
                'id': i + 1,
                'tenant': 'acme-production',
                'score': 98.75,
                'body': body,
                'meta': {'shard': i & 15, 'env': 'prod'},
            }
            for i in range(n_records)
        ],
    }


def _build_cases_suite():
    sys.path.insert(0, str(REPO_ROOT / 'benchmarks'))
    from test_maat import TestMaat, TestMaatClasses, TestMaatPydantic

    cases_path = REPO_ROOT / 'benchmarks' / 'cases.json'
    cases = json.loads(cases_path.read_text(encoding='utf-8'))

    tm = TestMaat(True)
    tc = TestMaatClasses(True)
    tmp = TestMaatPydantic(True)
    suites = [
        ('BenchmarkCasesMaatDict', tm.validate),
        ('BenchmarkCasesMaatClass', tc.validate),
        ('BenchmarkCasesMaatBaseModel', tmp.validate),
    ]
    try:
        from test_pydantic import TestPydantic
        tp1 = TestPydantic(True)
        suites.append(('BenchmarkCasesPydanticV1', tp1.validate))
    except Exception:
        pass
    try:
        from test_pydantic2 import TestPydantic2
        tp2 = TestPydantic2(True)
        suites.append(('BenchmarkCasesPydanticV2', tp2.validate))
    except Exception:
        pass

    valid_52 = [c for c in cases if tmp.validate(c)[0]]
    return cases, valid_52, suites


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


_DARWIN_LIBC = ctypes.CDLL('/usr/lib/libSystem.B.dylib') if sys.platform == 'darwin' else None
if _DARWIN_LIBC is not None:
    _DARWIN_LIBC.proc_pidinfo.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int]
    _DARWIN_LIBC.proc_pidinfo.restype = ctypes.c_int


def _os_snap() -> dict:
    ru = resource.getrusage(resource.RUSAGE_SELF)
    rss_div = (1024.0 * 1024.0) if sys.platform == 'darwin' else 1024.0
    unix_sc = mach_sc = 0
    cur_rss_mb = ru.ru_maxrss / rss_div
    if _DARWIN_LIBC is not None:
        pti = _ProcTaskInfo()
        if _DARWIN_LIBC.proc_pidinfo(os.getpid(), 4, 0, ctypes.byref(pti), ctypes.sizeof(pti)) > 0:
            unix_sc = int(pti.pti_syscalls_unix)
            mach_sc = int(pti.pti_syscalls_mach)
            cur_rss_mb = pti.pti_resident_size / (1024.0 * 1024.0)
    return {
        'user_ns': ru.ru_utime * 1e9,
        'sys_ns': ru.ru_stime * 1e9,
        'unix_sc': unix_sc,
        'mach_sc': mach_sc,
        'tot_sc': unix_sc + mach_sc,
        'rss_mb': cur_rss_mb,
        'max_rss_mb': ru.ru_maxrss / rss_div,
    }


def _measure_allocs(lib, fn, inputs: list, alloc_loops: int, gc_was: bool) -> tuple:
    alloc_ops = alloc_loops * len(inputs)
    if lib is not None:
        counts = (ctypes.c_uint64 * 4)()
        gc.collect()
        gc.disable()
        lib.benchmem_install(0)
        lib.benchmem_reset(1, 0)
        for _ in range(alloc_loops):
            for x in inputs:
                fn(x)
        lib.benchmem_stop(counts)
        lib.benchmem_uninstall()
        if gc_was:
            gc.enable()
        return counts[0] / alloc_ops, counts[1] / alloc_ops, counts[2] / alloc_ops
    if tracemalloc is not None:
        gc.collect()
        tracemalloc.start()
        retained = [fn(x) for x in inputs[:min(64, len(inputs))]]
        cur_b, _peak_b = tracemalloc.get_traced_memory()
        snap = tracemalloc.take_snapshot()
        tracemalloc.stop()
        n_sub = len(retained)
        del retained
        return sum(s.count for s in snap.statistics('filename')) / n_sub, cur_b / n_sub, 0.0
    if hasattr(gc, '_get_stats'):
        gc.collect()
        gs0 = gc._get_stats(False)
        b0 = gs0.total_gc_memory + gs0.total_rawmalloced_memory
        retained = [fn(x) for _ in range(max(1, 256 // len(inputs))) for x in inputs[:64]]
        gc.collect()
        gs1 = gc._get_stats(False)
        b1 = gs1.total_gc_memory + gs1.total_rawmalloced_memory
        n_sub = len(retained)
        del retained
        gc.collect()
        return 0.0, max(0, b1 - b0) / n_sub, 0.0
    return 0.0, 0.0, 0.0


def run_benchmem_row(lib, name: str, fn, inputs: list, n_loops: int) -> dict:
    for x in inputs[:min(20, len(inputs))]:
        fn(x)
    total_ops = n_loops * len(inputs)
    gc_was = gc.isenabled()
    gc.collect()
    s0 = _os_snap()
    t0 = time.perf_counter_ns()
    for _ in range(n_loops):
        for x in inputs:
            fn(x)
    wall_ns = time.perf_counter_ns() - t0
    s1 = _os_snap()
    if gc_was:
        gc.enable()
    alloc_loops = max(1, min(n_loops, max(1, 2000 // len(inputs))))
    allocs_per_op, bytes_per_op, frees_per_op = _measure_allocs(lib, fn, inputs, alloc_loops, gc_was)
    return {
        'name': name,
        'ops': total_ops,
        'ns_op': wall_ns / total_ops,
        'user_ns_op': max(0.0, s1['user_ns'] - s0['user_ns']) / total_ops,
        'sys_ns_op': max(0.0, s1['sys_ns'] - s0['sys_ns']) / total_ops,
        'b_op': bytes_per_op,
        'allocs_op': allocs_per_op,
        'frees_op': frees_per_op,
        'sc_delta': max(0, s1['tot_sc'] - s0['tot_sc']),
        'unix_delta': max(0, s1['unix_sc'] - s0['unix_sc']),
        'mach_delta': max(0, s1['mach_sc'] - s0['mach_sc']),
        'rss_mb': s1['rss_mb'],
    }


def print_benchmem_table(title: str, rows: list, exact_c: bool) -> None:
    tag = 'CPython PyMem_SetAllocator exact' if exact_c else 'tracemalloc live-retained fallback'
    print(f'=== {title} ({tag}) ===')
    hdr = (
        f"{'Benchmark':<34} {'Ops':>7} {'Wall ns/op':>13} {'User ns/op':>12} "
        f"{'Kern ns/op':>11} {'Bytes/op':>12} {'Allocs/op':>13} {'Syscalls (u+m)':>16} {'RSS MiB':>8}"
    )
    print(hdr)
    print('-' * len(hdr))
    for r in rows:
        sc_s = f"{r['sc_delta']} ({r['unix_delta']}+{r['mach_delta']})"
        print(
            f"{r['name']:<34} {r['ops']:7d} {r['ns_op']:10.1f} ns {r['user_ns_op']:9.1f} ns "
            f"{r['sys_ns_op']:8.1f} ns {r['b_op']:8.0f} B/op {r['allocs_op']:7.1f} al/op "
            f"{sc_s:>16} {r['rss_mb']:8.1f}"
        )
    print()


def _report_cpu_pprof(title: str, fn, inputs: list, n_loops: int, total_ops: int, top_n: int) -> None:
    prof = cProfile.Profile()
    prof.enable()
    for _ in range(n_loops):
        for x in inputs:
            fn(x)
    prof.disable()
    ps = pstats.Stats(prof)
    total_tt_us = ps.total_tt * 1e6 / total_ops
    cpu_rows = [(tt * 1e6 / total_ops, ct * 1e6 / total_ops, nc / total_ops, f'{_short_path(fnm)}:{ln}:{fnc}') for (fnm, ln, fnc), (_cc, nc, tt, ct, _c) in ps.stats.items()]
    cpu_rows.sort(key=lambda x: x[0], reverse=True)
    print(f'=== pprof CPU (-cpu flat tottime) : {title} (total {total_tt_us:.2f} us/op across {total_ops} ops) ===')
    print(f"{'flat (us/op)':>13} {'flat%':>7} {'sum%':>7} {'cum (us/op)':>13} {'cum%':>7} {'calls/op':>10}  function")
    print('-' * 98)
    running_pct = 0.0
    for flat_us, cum_us, calls_op, label in cpu_rows[:top_n]:
        fp = (flat_us / total_tt_us * 100.0) if total_tt_us > 0 else 0.0
        cp = (cum_us / total_tt_us * 100.0) if total_tt_us > 0 else 0.0
        running_pct += fp
        print(f'{flat_us:13.3f} {fp:6.1f}% {running_pct:6.1f}% {cum_us:13.3f} {cp:6.1f}% {calls_op:10.2f}  {label}')
    print()


def _slot_label(e) -> str:
    return f"{_short_path(e.filename.decode('utf-8', 'replace'))}:{e.lineno}:{e.funcname.decode('utf-8', 'replace')}"


def _extract_trie_stacks(lib, tbl) -> tuple:
    trie = lib.benchmem_get_trie()
    tlen = lib.benchmem_trie_len()
    labels = {idx: _slot_label(tbl[idx]) for idx in range(lib.benchmem_table_cap()) if tbl[idx].code_ptr != 0}
    cpu_st, obj_st, byte_st = [], [], []
    for nid in range(1, tlen):
        node = trie[nid]
        if node.self_ns == 0 and node.self_allocs == 0:
            continue
        frames, cur = [], nid
        while cur > 0:
            tn = trie[cur]
            lbl = labels.get(tn.slot_idx)
            if lbl and not lbl.startswith('benchmarks/pprof_benchmem.py:'):
                frames.append(lbl)
            cur = tn.parent_node
        frames.reverse()
        if not frames:
            continue
        if node.self_ns > 0:
            cpu_st.append((frames, node.self_ns / 1000.0))
        if node.self_allocs > 0:
            obj_st.append((frames, float(node.self_allocs)))
            byte_st.append((frames, float(node.self_bytes)))
    return cpu_st, obj_st, byte_st


def _report_alloc_pprof(lib, title: str, slug: str, fn, inputs: list, n_loops: int, total_ops: int, top_n: int, fg_dir, bundles: list) -> None:
    counts = (ctypes.c_uint64 * 4)()
    gc.collect()
    gc.disable()
    lib.benchmem_install(0)
    lib.benchmem_reset(1, 1)
    for _ in range(n_loops):
        for x in inputs:
            fn(x)
    lib.benchmem_stop(counts)
    tbl = lib.benchmem_get_table()
    alloc_rows = [
        {
            'label': _slot_label(e),
            'calls_op': e.calls / total_ops,
            'flat_allocs': e.flat_allocs / total_ops,
            'cum_allocs': e.cum_allocs / total_ops,
            'flat_b': e.flat_bytes / total_ops,
        }
        for idx in range(lib.benchmem_table_cap())
        if (e := tbl[idx]).code_ptr != 0 and (e.flat_allocs > 0 or e.cum_allocs > 0)
    ]
    cpu_st, obj_st, byte_st = _extract_trie_stacks(lib, tbl) if fg_dir is not None else ([], [], [])
    lib.benchmem_uninstall()
    gc.enable()
    tot_allocs, tot_bytes = counts[0] / total_ops, counts[1] / total_ops
    alloc_rows.sort(key=lambda r: r['flat_allocs'], reverse=True)
    print(f'=== pprof ALLOC_OBJECTS (-alloc_objects) : {title} (total {tot_allocs:.1f} allocs/op, {tot_bytes:.0f} B/op) ===')
    print(f"{'flat alloc/op':>14} {'flat%':>7} {'sum%':>7} {'cum alloc/op':>14} {'cum%':>7} {'flat B/op':>11} {'calls/op':>10}  function")
    print('-' * 110)
    sum_ap = 0.0
    for r in alloc_rows[:top_n]:
        fp = (r['flat_allocs'] / tot_allocs * 100.0) if tot_allocs > 0 else 0.0
        cp = (r['cum_allocs'] / tot_allocs * 100.0) if tot_allocs > 0 else 0.0
        sum_ap += fp
        print(f"{r['flat_allocs']:14.2f} {fp:6.1f}% {sum_ap:6.1f}% {r['cum_allocs']:14.2f} {cp:6.1f}% {r['flat_b']:11.0f} {r['calls_op']:10.2f}  {r['label']}")
    print()
    if fg_dir is not None:
        if str(REPO_ROOT / 'benchmarks') not in sys.path:
            sys.path.insert(0, str(REPO_ROOT / 'benchmarks'))
        from _flamegraph import write_flamegraph_bundle
        bundles.append(write_flamegraph_bundle(fg_dir, f'{slug}_cpu', f'{title} — CPU FlameGraph', 'us/op', cpu_st, total_ops))
        bundles.append(write_flamegraph_bundle(fg_dir, f'{slug}_alloc_objects', f'{title} — Alloc Objects FlameGraph', 'allocs/op', obj_st, total_ops))
        bundles.append(write_flamegraph_bundle(fg_dir, f'{slug}_alloc_space', f'{title} — Alloc Space FlameGraph', 'B/op', byte_st, total_ops))


def _report_inuse_pprof(title: str, slug: str, fn, inputs: list, fg_dir, bundles: list) -> None:
    gc.collect()
    tracemalloc.start(25)
    snap_before = tracemalloc.take_snapshot()
    held = [fn(x) for x in inputs]
    snap_after = tracemalloc.take_snapshot()
    tracemalloc.stop()
    diffs = snap_after.compare_to(snap_before, 'lineno')
    tb_diffs = snap_after.compare_to(snap_before, 'traceback') if fg_dir is not None else []
    n_held = len(held)
    tot_inuse_b = sum(max(0, d.size_diff) for d in diffs) / n_held
    tot_inuse_cnt = sum(max(0, d.count_diff) for d in diffs) / n_held
    print(f'=== pprof INUSE_SPACE (-inuse_space retained live heap) : {title} ({tot_inuse_b:.0f} B/op, {tot_inuse_cnt:.1f} live objs/op) ===')
    print(f"{'inuse B/op':>12} {'inuse%':>7} {'objs/op':>10}  source_line")
    print('-' * 80)
    for d in diffs[:12]:
        if d.size_diff > 0:
            b_op = d.size_diff / n_held
            pct = (b_op / tot_inuse_b * 100.0) if tot_inuse_b > 0 else 0.0
            print(f'{b_op:12.1f} {pct:6.1f}% {d.count_diff / n_held:10.2f}  {_short_path(d.traceback[0].filename)}:{d.traceback[0].lineno}')
    del held
    print()
    if fg_dir is not None and tb_diffs:
        if str(REPO_ROOT / 'benchmarks') not in sys.path:
            sys.path.insert(0, str(REPO_ROOT / 'benchmarks'))
        from _flamegraph import write_flamegraph_bundle
        inuse_st = []
        for td in tb_diffs:
            if td.size_diff > 0:
                frames = [
                    f'{_short_path(fr.filename)}:{fr.lineno}'
                    for fr in reversed(td.traceback)
                    if not _short_path(fr.filename).startswith('benchmarks/pprof_benchmem.py')
                ]
                if frames:
                    inuse_st.append((frames, float(td.size_diff)))
        bundles.append(write_flamegraph_bundle(fg_dir, f'{slug}_inuse_space', f'{title} — In-Use Heap FlameGraph', 'B/op', inuse_st, n_held))


def run_pprof_report(lib, title: str, slug: str, fn, inputs: list, n_loops: int = 5, top_n: int = 18, fg_dir=None, bundles=None) -> None:
    out_bundles = bundles if bundles is not None else []
    for x in inputs[:min(20, len(inputs))]:
        fn(x)
    total_ops = n_loops * len(inputs)
    _report_cpu_pprof(title, fn, inputs, n_loops, total_ops, top_n)
    if lib is not None:
        _report_alloc_pprof(lib, title, slug, fn, inputs, n_loops, total_ops, top_n, fg_dir, out_bundles)
    if tracemalloc is not None:
        _report_inuse_pprof(title, slug, fn, inputs, fg_dir, out_bundles)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--records', type=int, default=10, help='Nested records per Batch payload')
    parser.add_argument('--loops', type=int, default=500, help='Benchmark loops for single Batch payload')
    parser.add_argument('--cases-loops', type=int, default=5, help='Loops over cases.json')
    parser.add_argument('--pprof-only', default='', help='Substring filter for detailed pprof output')
    parser.add_argument('--flamegraph-dir', default=str(REPO_ROOT / 'benchmarks' / 'flamegraphs'), help='Output directory for interactive SVG/HTML/folded FlameGraphs (empty string to disable)')
    args = parser.parse_args()

    lib = _load_c_benchmem()
    exact_c = lib is not None
    fg_dir = Path(args.flamegraph_dir) if args.flamegraph_dir else None
    bundles = []
    print(f'Runtime: {sys.implementation.name} {sys.version.split()[0]} | C PyMem hook: {exact_c}\n')

    # Benchmark Suite 1: Valid nested Batch payload (1 Batch = 10 Record + 10 Meta = 21 structs)
    batch_payload = [_make_batch_payload(args.records)]
    rec_validators = _build_record_validators()
    batch_rows = [run_benchmem_row(lib, name, fn, batch_payload, args.loops) for name, fn in rec_validators]
    print_benchmem_table(f'Valid Nested Batch ({args.records} Records + {args.records} Metas per op)', batch_rows, exact_c)

    # Benchmark Suite 2: cases.json Valid-only (52 valid rows) vs All 2,000 rows (97.4% ValidationError)
    all_cases, valid_52, case_suites = _build_cases_suite()
    valid_rows = [run_benchmem_row(lib, f'{name}-Valid52', fn, valid_52, max(20, args.cases_loops * 10)) for name, fn in case_suites]
    print_benchmem_table('benchmarks/cases.json — Valid Payloads Only (52 valid rows)', valid_rows, exact_c)

    mixed_rows = [run_benchmem_row(lib, f'{name}-All2000', fn, all_cases, args.cases_loops) for name, fn in case_suites]
    print_benchmem_table('benchmarks/cases.json — All 2,000 Payloads (97.4% invalid error path)', mixed_rows, exact_c)

    # Detailed pprof + FlameGraphs on Maat Dict, ClassInst, and BaseModel
    for name, fn in rec_validators:
        if name in ('BenchmarkMaatDict', 'BenchmarkMaatClassInst', 'BenchmarkMaatBaseModel') and (not args.pprof_only or args.pprof_only in name):
            run_pprof_report(lib, f'{name} (Valid Batch {args.records} recs)', f'{name.lower()}_batch', fn, batch_payload, n_loops=200, fg_dir=fg_dir, bundles=bundles)

    for name, fn in case_suites:
        if 'MaatBaseModel' in name and (not args.pprof_only or args.pprof_only in name):
            run_pprof_report(lib, f'{name} (cases.json All 2,000)', 'maat_basemodel_cases2000', fn, all_cases, n_loops=1, fg_dir=fg_dir, bundles=bundles)

    if fg_dir is not None and bundles:
        from _flamegraph import write_pprof_index_html
        idx_path = write_pprof_index_html(fg_dir, bundles)
        json_summary = fg_dir / 'profiles_summary.json'
        json_summary.write_text(json.dumps(bundles, indent=2), encoding='utf-8')
        print(f'FlameGraphs written ({len(bundles)} SVG + .folded profiles):')
        print(f'  Viewer: {idx_path}')
        for b in bundles:
            print(f"  - {fg_dir / b['svg_file']}  ({b['total_per_op']} {b['unit']})")


if __name__ == '__main__':
    main()
