#define _CRT_SECURE_NO_WARNINGS
#define WIN32_LEAN_AND_MEAN
#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0A00
#endif
#include <windows.h>
#include <powrprof.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#pragma comment(lib, "powrprof.lib")

extern uint64_t dependent(uint64_t iters);
extern uint64_t independent(uint64_t iters);
extern void *chase(void *p, uint64_t iters);
extern uint64_t mixed_work(void *p, uint64_t iters);

typedef struct _PROCESSOR_POWER_INFORMATION {
    ULONG Number;
    ULONG MaxMhz;
    ULONG CurrentMhz;
    ULONG MhzLimit;
    ULONG MaxIdleState;
    ULONG CurrentIdleState;
} PROCESSOR_POWER_INFORMATION;

typedef struct {
    int cpu;
    int core_idx;
    int llc_idx;
    int eff_class;
    int sched_class;
    int parked;
    int allocated;
    ULONG max_mhz;
    ULONG cur_mhz;
    ULONG mhz_limit;
} CpuInfo;

static volatile uint64_t g_sink = 0;
static LARGE_INTEGER g_qpf;
static CpuInfo g_topo[64];
static FILE *g_timeline = NULL;
static const char *g_arm_name = "default";
static int g_qos_mode = 0; /* 0=default, 1=high, 2=eco */
static int g_high_prio = 1;

static int64_t now_qpc(void) {
    LARGE_INTEGER c;
    QueryPerformanceCounter(&c);
    return (int64_t)c.QuadPart;
}

static double qpc_to_ns(int64_t dqpc) {
    return (double)dqpc * 1e9 / (double)g_qpf.QuadPart;
}

static void record_timeline(const char *phase, int cpu, const char *detail, int64_t q0, int64_t q1, double val) {
    if (!g_timeline) return;
    fprintf(g_timeline, "%s,%s,%d,%s,%lld,%lld,%lld,%.4f\n",
            g_arm_name, phase, cpu, detail,
            (long long)q0, (long long)q1, (long long)g_qpf.QuadPart, val);
    fflush(g_timeline);
}

static int cmp_double(const void *a, const void *b) {
    double da = *(const double *)a, db = *(const double *)b;
    return (da < db) ? -1 : (da > db) ? 1 : 0;
}

static int apply_thread_qos(HANDLE hThread, int qos_mode, DWORD *out_err) {
    if (out_err) *out_err = 0;
    if (qos_mode == 0) return 1;
    THREAD_POWER_THROTTLING_STATE st;
    memset(&st, 0, sizeof(st));
    st.Version = THREAD_POWER_THROTTLING_CURRENT_VERSION;
    st.ControlMask = THREAD_POWER_THROTTLING_EXECUTION_SPEED;
    st.StateMask = (qos_mode == 2) ? THREAD_POWER_THROTTLING_EXECUTION_SPEED : 0;
    BOOL ok = SetThreadInformation(hThread, ThreadPowerThrottling, &st, sizeof(st));
    if (!ok && out_err) *out_err = GetLastError();
    return ok ? 1 : 0;
}

static int apply_process_qos(int qos_mode, DWORD *out_err) {
    if (out_err) *out_err = 0;
    if (qos_mode == 0) return 1;
    PROCESS_POWER_THROTTLING_STATE st;
    memset(&st, 0, sizeof(st));
    st.Version = PROCESS_POWER_THROTTLING_CURRENT_VERSION;
    st.ControlMask = PROCESS_POWER_THROTTLING_EXECUTION_SPEED;
    st.StateMask = (qos_mode == 2) ? PROCESS_POWER_THROTTLING_EXECUTION_SPEED : 0;
    BOOL ok = SetProcessInformation(GetCurrentProcess(), ProcessPowerThrottling, &st, sizeof(st));
    if (!ok && out_err) *out_err = GetLastError();
    return ok ? 1 : 0;
}

static void pin_current_thread(int cpu) {
    DWORD_PTR mask = ((DWORD_PTR)1) << cpu;
    SetThreadAffinityMask(GetCurrentThread(), mask);
    SetThreadPriority(GetCurrentThread(), g_high_prio ? THREAD_PRIORITY_HIGHEST : THREAD_PRIORITY_NORMAL);
    apply_thread_qos(GetCurrentThread(), g_qos_mode, NULL);
    Sleep(5);
}

static double measure_dep_ghz(uint64_t iters, int64_t *out_q0, int64_t *out_q1) {
    int64_t q0 = now_qpc();
    g_sink ^= dependent(iters);
    int64_t q1 = now_qpc();
    if (out_q0) *out_q0 = q0;
    if (out_q1) *out_q1 = q1;
    double dt = qpc_to_ns(q1 - q0);
    return (8.0 * (double)iters) / dt;
}

static void **build_chase_4k(void) {
    const size_t n = 512;
    void **buf = (void **)_aligned_malloc(n * sizeof(void *), 64);
    size_t idx[64];
    for (size_t i = 0; i < 64; i++) idx[i] = i;
    uint32_t seed = 0x12345678u;
    for (size_t i = 63; i > 0; i--) {
        seed = seed * 1664525u + 1013904223u;
        size_t j = seed % (i + 1);
        size_t tmp = idx[i]; idx[i] = idx[j]; idx[j] = tmp;
    }
    for (size_t i = 0; i < 64; i++) {
        size_t cur = idx[i] * 8;
        size_t nxt = idx[(i + 1) % 64] * 8;
        buf[cur] = &buf[nxt];
    }
    return buf;
}

static double measure_chase_ns(void **buf, uint64_t iters, int64_t *out_q0, int64_t *out_q1) {
    void *p = buf[0];
    int64_t q0 = now_qpc();
    p = chase(p, iters);
    int64_t q1 = now_qpc();
    if (out_q0) *out_q0 = q0;
    if (out_q1) *out_q1 = q1;
    g_sink ^= (uint64_t)(uintptr_t)p;
    return qpc_to_ns(q1 - q0) / (8.0 * (double)iters);
}

static double measure_mixed_ns(void **buf, uint64_t iters, int64_t *out_q0, int64_t *out_q1) {
    void *p = buf[0];
    int64_t q0 = now_qpc();
    uint64_t r = mixed_work(p, iters);
    int64_t q1 = now_qpc();
    if (out_q0) *out_q0 = q0;
    if (out_q1) *out_q1 = q1;
    g_sink ^= r;
    return qpc_to_ns(q1 - q0) / (double)iters;
}

static int query_topology(CpuInfo *info, int max_cpus) {
    SYSTEM_INFO si;
    GetSystemInfo(&si);
    int ncpu = (int)si.dwNumberOfProcessors;
    if (ncpu > max_cpus) ncpu = max_cpus;
    for (int i = 0; i < ncpu; i++) {
        memset(&info[i], 0, sizeof(CpuInfo));
        info[i].cpu = i;
        info[i].core_idx = -1;
        info[i].llc_idx = -1;
        info[i].eff_class = -1;
        info[i].sched_class = -1;
    }

    ULONG len = 0;
    GetSystemCpuSetInformation(NULL, 0, &len, GetCurrentProcess(), 0);
    if (len > 0) {
        BYTE *buf = (BYTE *)malloc(len);
        if (buf && GetSystemCpuSetInformation((PSYSTEM_CPU_SET_INFORMATION)buf, len, &len, GetCurrentProcess(), 0)) {
            ULONG off = 0;
            while (off < len) {
                PSYSTEM_CPU_SET_INFORMATION item = (PSYSTEM_CPU_SET_INFORMATION)(buf + off);
                if (item->Type == CpuSetInformation) {
                    int cpu = item->CpuSet.LogicalProcessorIndex;
                    if (cpu >= 0 && cpu < ncpu) {
                        info[cpu].core_idx = item->CpuSet.CoreIndex;
                        info[cpu].llc_idx = item->CpuSet.LastLevelCacheIndex;
                        info[cpu].eff_class = item->CpuSet.EfficiencyClass;
                        info[cpu].sched_class = item->CpuSet.SchedulingClass;
                        info[cpu].parked = item->CpuSet.Parked;
                        info[cpu].allocated = item->CpuSet.Allocated;
                    }
                }
                if (item->Size == 0) break;
                off += item->Size;
            }
        }
        free(buf);
    }

    PROCESSOR_POWER_INFORMATION *ppi = (PROCESSOR_POWER_INFORMATION *)calloc((size_t)ncpu, sizeof(PROCESSOR_POWER_INFORMATION));
    if (ppi) {
        if (CallNtPowerInformation(ProcessorInformation, NULL, 0, ppi, (ULONG)(ncpu * sizeof(PROCESSOR_POWER_INFORMATION))) == 0) {
            for (int i = 0; i < ncpu; i++) {
                int c = (int)ppi[i].Number;
                if (c >= 0 && c < ncpu) {
                    info[c].max_mhz = ppi[i].MaxMhz;
                    info[c].cur_mhz = ppi[i].CurrentMhz;
                    info[c].mhz_limit = ppi[i].MhzLimit;
                }
            }
        }
        free(ppi);
    }
    return ncpu;
}

static ULONG get_cpu_current_mhz(int cpu, int ncpu) {
    PROCESSOR_POWER_INFORMATION ppi[64];
    memset(ppi, 0, sizeof(ppi));
    if (CallNtPowerInformation(ProcessorInformation, NULL, 0, ppi, (ULONG)(ncpu * sizeof(PROCESSOR_POWER_INFORMATION))) == 0) {
        for (int i = 0; i < ncpu; i++) {
            if ((int)ppi[i].Number == cpu) return ppi[i].CurrentMhz;
        }
    }
    return 0;
}

typedef struct {
    int cpu;
    volatile LONG *ready_cnt;
    volatile LONG *go_flag;
    uint64_t warmup_iters;
    uint64_t measure_iters;
    double ghz;
    int cpu_start;
    int cpu_end;
} WorkerArg;

static DWORD WINAPI mc_worker(LPVOID param) {
    WorkerArg *a = (WorkerArg *)param;
    pin_current_thread(a->cpu);
    InterlockedIncrement(a->ready_cnt);
    while (!InterlockedCompareExchange(a->go_flag, 0, 0)) {
        YieldProcessor();
    }
    a->cpu_start = (int)GetCurrentProcessorNumber();
    g_sink ^= dependent(a->warmup_iters);
    a->ghz = measure_dep_ghz(a->measure_iters, NULL, NULL);
    a->cpu_end = (int)GetCurrentProcessorNumber();
    return 0;
}

static void run_multicore_group(const int *cpus, int n, uint64_t warmup_iters, uint64_t measure_iters,
                                double *out_ghz, int64_t *out_q0, int64_t *out_q1) {
    HANDLE threads[64];
    WorkerArg args[64];
    volatile LONG ready_cnt = 0;
    volatile LONG go_flag = 0;

    for (int i = 0; i < n; i++) {
        args[i].cpu = cpus[i];
        args[i].ready_cnt = &ready_cnt;
        args[i].go_flag = &go_flag;
        args[i].warmup_iters = warmup_iters;
        args[i].measure_iters = measure_iters;
        args[i].ghz = 0.0;
        threads[i] = CreateThread(NULL, 0, mc_worker, &args[i], 0, NULL);
    }
    while (InterlockedCompareExchange(&ready_cnt, 0, 0) < n) {
        Sleep(1);
    }
    if (out_q0) *out_q0 = now_qpc();
    InterlockedExchange(&go_flag, 1);
    WaitForMultipleObjects((DWORD)n, threads, TRUE, INFINITE);
    if (out_q1) *out_q1 = now_qpc();
    for (int i = 0; i < n; i++) {
        CloseHandle(threads[i]);
        out_ghz[i] = args[i].ghz;
    }
}

static int select_cpus(const char *spec, int ncpu, int *out_cpus) {
    int count = 0;
    if (strcmp(spec, "all") == 0) {
        for (int i = 0; i < ncpu; i++) out_cpus[count++] = i;
        return count;
    }
    if (strcmp(spec, "pcores") == 0) {
        int max_eff = -1;
        for (int i = 0; i < ncpu; i++) {
            if (g_topo[i].eff_class > max_eff) max_eff = g_topo[i].eff_class;
        }
        if (max_eff > 0) {
            for (int i = 0; i < ncpu; i++) {
                if (g_topo[i].eff_class == max_eff) out_cpus[count++] = i;
            }
            if (count > 0) return count;
        }
        for (int i = 0; i < ncpu; i++) out_cpus[count++] = i;
        return count;
    }
    if (strncmp(spec, "subset:", 7) == 0) {
        const char *p = spec + 7;
        while (*p) {
            char *end = NULL;
            long v = strtol(p, &end, 10);
            if (end == p) break;
            if (v >= 0 && v < ncpu) out_cpus[count++] = (int)v;
            p = (*end == ',') ? (end + 1) : end;
        }
        return count;
    }
    /* "reps": pick one representative CPU per distinct (llc_idx, eff_class, sched_class) among P-cores */
    if (strcmp(spec, "reps") == 0) {
        int pcpus[64];
        int np = select_cpus("pcores", ncpu, pcpus);
        for (int i = 0; i < np; i++) {
            int c = pcpus[i];
            int dup = 0;
            for (int j = 0; j < count; j++) {
                int o = out_cpus[j];
                if (g_topo[c].llc_idx == g_topo[o].llc_idx &&
                    g_topo[c].eff_class == g_topo[o].eff_class &&
                    g_topo[c].sched_class == g_topo[o].sched_class) {
                    dup = 1;
                    break;
                }
            }
            if (!dup) out_cpus[count++] = c;
        }
        /* Ensure deterministic cap if homogeneous with per-core LLC (e.g. VM) */
        if (count == 1 && np >= 3) {
            out_cpus[count++] = pcpus[np / 2];
            out_cpus[count++] = pcpus[np - 1];
        } else if (count == np && np > 6) {
            int same_tier = 1;
            for (int i = 1; i < np; i++) {
                if (g_topo[pcpus[i]].eff_class != g_topo[pcpus[0]].eff_class ||
                    g_topo[pcpus[i]].sched_class != g_topo[pcpus[0]].sched_class) {
                    same_tier = 0;
                    break;
                }
            }
            if (same_tier) {
                out_cpus[0] = pcpus[0];
                out_cpus[1] = pcpus[np / 2];
                out_cpus[2] = pcpus[np - 1];
                count = 3;
            }
        }
        return count;
    }
    for (int i = 0; i < ncpu; i++) out_cpus[count++] = i;
    return count;
}

static void write_mc_row(FILE *fm, const char *name, const int *cpus, int n, const double *res, int64_t q0, int64_t q1) {
    double sum = 0.0, mn = 1e9, mx = 0.0;
    for (int i = 0; i < n; i++) {
        sum += res[i];
        if (res[i] < mn) mn = res[i];
        if (res[i] > mx) mx = res[i];
    }
    fprintf(fm, "%s,%s,%d,\"", g_arm_name, name, n);
    for (int i = 0; i < n; i++) fprintf(fm, "%s%d", i ? ";" : "", cpus[i]);
    fprintf(fm, "\",\"");
    for (int i = 0; i < n; i++) fprintf(fm, "%s%.3f", i ? ";" : "", res[i]);
    fprintf(fm, "\",%.4f,%.4f,%.4f,%lld,%lld\n", sum / n, mn, mx, (long long)q0, (long long)q1);
    fflush(fm);
    record_timeline("multicore", -1, name, q0, q1, sum / n);
}

int main(int argc, char **argv) {
    if (argc < 2) {
        fprintf(stderr, "Usage: core_freq_sweep.exe <output_dir> [--arm <name>] [--mode full|quick|qos] [--cpus pcores|all|reps|subset:a,b] [--qos default|high|eco] [--priority high|normal]\n");
        return 1;
    }
    const char *out_dir = argv[1];
    const char *mode = "full";
    const char *cpu_spec = "pcores";
    const char *qos_str = "default";
    const char *prio_str = "high";

    for (int i = 2; i < argc; i++) {
        if (strcmp(argv[i], "--arm") == 0 && i + 1 < argc) g_arm_name = argv[++i];
        else if (strcmp(argv[i], "--mode") == 0 && i + 1 < argc) mode = argv[++i];
        else if (strcmp(argv[i], "--cpus") == 0 && i + 1 < argc) cpu_spec = argv[++i];
        else if (strcmp(argv[i], "--qos") == 0 && i + 1 < argc) qos_str = argv[++i];
        else if (strcmp(argv[i], "--priority") == 0 && i + 1 < argc) prio_str = argv[++i];
    }

    if (strcmp(qos_str, "high") == 0) g_qos_mode = 1;
    else if (strcmp(qos_str, "eco") == 0) g_qos_mode = 2;
    else g_qos_mode = 0;

    g_high_prio = (strcmp(prio_str, "normal") != 0);

    QueryPerformanceFrequency(&g_qpf);
    SetPriorityClass(GetCurrentProcess(), g_high_prio ? HIGH_PRIORITY_CLASS : NORMAL_PRIORITY_CLASS);

    DWORD proc_qos_err = 0;
    int proc_qos_ok = apply_process_qos(g_qos_mode, &proc_qos_err);

    int ncpu = query_topology(g_topo, 64);
    int sel_cpus[64];
    int nsel = select_cpus(cpu_spec, ncpu, sel_cpus);
    if (nsel <= 0) {
        fprintf(stderr, " ERROR - No CPUs matched spec: %s\n", cpu_spec);
        return 2;
    }

    char path[MAX_PATH];
    snprintf(path, sizeof(path), "%s\\timeline.csv", out_dir);
    g_timeline = fopen(path, "w");
    if (g_timeline) {
        fprintf(g_timeline, "arm,phase,cpu,detail,qpc_start,qpc_end,qpc_freq,value\n");
    }

    /* 1. topology.csv */
    snprintf(path, sizeof(path), "%s\\topology.csv", out_dir);
    FILE *ft = fopen(path, "w");
    fprintf(ft, "arm,cpu,core_idx,llc_idx,eff_class,sched_class,parked,allocated,max_mhz,cur_mhz,mhz_limit,qos,priority,proc_qos_ok,proc_qos_err\n");
    for (int i = 0; i < ncpu; i++) {
        fprintf(ft, "%s,%d,%d,%d,%d,%d,%d,%d,%lu,%lu,%lu,%s,%s,%d,%lu\n",
                g_arm_name, g_topo[i].cpu, g_topo[i].core_idx, g_topo[i].llc_idx,
                g_topo[i].eff_class, g_topo[i].sched_class,
                g_topo[i].parked, g_topo[i].allocated,
                g_topo[i].max_mhz, g_topo[i].cur_mhz, g_topo[i].mhz_limit,
                qos_str, prio_str, proc_qos_ok, proc_qos_err);
    }
    fclose(ft);

    void **chase_buf = build_chase_4k();

    if (strcmp(mode, "qos") == 0) {
        /* Arm 5: QoS + workload-mix isolation (ALU vs L1D chase vs mixed load+branch+ALU) */
        snprintf(path, sizeof(path), "%s\\qos_mix.csv", out_dir);
        FILE *fq = fopen(path, "w");
        fprintf(fq, "arm,qos,priority,cpu,eff_class,sched_class,llc_idx,dep_ghz_400ms,chase_only_ns,chase_only_ghz,mixed_ns_per_iter,post_mixed_dep_ghz,cur_mhz_load,cpu_start,cpu_end\n");
        for (int idx = 0; idx < nsel; idx++) {
            int cpu = sel_cpus[idx];
            pin_current_thread(cpu);
            int c0 = (int)GetCurrentProcessorNumber();

            /* A: Pure ALU dependent spin (400ms warmup + 150ms measure) */
            Sleep(250);
            g_sink ^= dependent(120000000ULL);
            int64_t q0 = 0, q1 = 0;
            double dep_ghz = measure_dep_ghz(60000000ULL, &q0, &q1);
            record_timeline("qos_dep", cpu, qos_str, q0, q1, dep_ghz);

            /* B: Pure L1D pointer-chase (no ALU spin at all! 4.00 cycles/load -> exact physical GHz) */
            Sleep(250);
            g_sink ^= (uint64_t)(uintptr_t)chase(chase_buf[0], 35000000ULL); /* ~300ms warmup */
            double chase_ns = measure_chase_ns(chase_buf, 20000000ULL, &q0, &q1);
            double chase_ghz = 4.0 / chase_ns;
            record_timeline("qos_chase", cpu, qos_str, q0, q1, chase_ghz);

            /* C: Mixed load + branch + ALU warmup (~350ms) + measure + immediate 15ms dep clock probe */
            Sleep(250);
            g_sink ^= mixed_work(chase_buf[0], 30000000ULL);
            double mixed_ns = measure_mixed_ns(chase_buf, 15000000ULL, &q0, &q1);
            record_timeline("qos_mixed", cpu, qos_str, q0, q1, mixed_ns);
            double post_mixed_ghz = measure_dep_ghz(6000000ULL, &q0, &q1);
            record_timeline("qos_post_mixed_dep", cpu, qos_str, q0, q1, post_mixed_ghz);

            ULONG cur_mhz = get_cpu_current_mhz(cpu, ncpu);
            int c1 = (int)GetCurrentProcessorNumber();

            fprintf(fq, "%s,%s,%s,%d,%d,%d,%d,%.4f,%.4f,%.4f,%.4f,%.4f,%lu,%d,%d\n",
                    g_arm_name, qos_str, prio_str, cpu,
                    g_topo[cpu].eff_class, g_topo[cpu].sched_class, g_topo[cpu].llc_idx,
                    dep_ghz, chase_ns, chase_ghz, mixed_ns, post_mixed_ghz, cur_mhz, c0, c1);
            fflush(fq);
        }
        fclose(fq);
        _aligned_free(chase_buf);
        if (g_timeline) fclose(g_timeline);
        printf("core_freq_sweep qos complete: arm=%s qos=%s prio=%s nsel=%d (sink=%llu)\n",
               g_arm_name, qos_str, prio_str, nsel, (unsigned long long)g_sink);
        return 0;
    }

    int is_quick = (strcmp(mode, "quick") == 0);

    /* 2. solo_sweep.csv: 100ms / 400ms / 1500ms sustained durations + chase4k clock verification */
    snprintf(path, sizeof(path), "%s\\solo_sweep.csv", out_dir);
    FILE *fs = fopen(path, "w");
    fprintf(fs, "arm,cpu,eff_class,sched_class,llc_idx,parked_init,ghz_100ms,ghz_400ms_med,ghz_400ms_min,ghz_400ms_max,ghz_1500ms,chase4k_ns,chase4k_cycles,mixed_ns_per_iter,cur_mhz_load,cpu_start,cpu_end,qpc_start,qpc_end\n");

    for (int idx = 0; idx < nsel; idx++) {
        int cpu = sel_cpus[idx];
        pin_current_thread(cpu);
        Sleep(150);
        int c0 = (int)GetCurrentProcessorNumber();
        int64_t cpu_q0 = now_qpc();

        /* ~100ms warmup -> sample */
        g_sink ^= dependent(35000000ULL);
        int64_t q0 = 0, q1 = 0;
        double ghz_100 = measure_dep_ghz(25000000ULL, &q0, &q1);
        record_timeline("solo_100ms", cpu, "dep", q0, q1, ghz_100);

        /* Additional ~250ms warmup -> total ~400ms -> 3 samples of ~120ms */
        g_sink ^= dependent(85000000ULL);
        double samples[3];
        for (int s = 0; s < 3; s++) {
            samples[s] = measure_dep_ghz(55000000ULL, &q0, &q1);
            if (s == 1) record_timeline("solo_400ms", cpu, "dep", q0, q1, samples[s]);
        }
        qsort(samples, 3, sizeof(double), cmp_double);
        double g_mn = samples[0], g_med = samples[1], g_mx = samples[2];

        /* Long sustained check (~1.5s total continuous load on full mode; skip on quick) */
        double ghz_1500 = g_med;
        if (!is_quick) {
            g_sink ^= dependent(260000000ULL); /* ~650ms extra -> total ~1.5s */
            ghz_1500 = measure_dep_ghz(60000000ULL, &q0, &q1);
            record_timeline("solo_1500ms", cpu, "dep", q0, q1, ghz_1500);
        }

        ULONG cur_mhz = get_cpu_current_mhz(cpu, ncpu);
        double chase_ns = measure_chase_ns(chase_buf, 12000000ULL, &q0, &q1);
        double chase_cyc = chase_ns * g_med;
        double mixed_ns = measure_mixed_ns(chase_buf, 8000000ULL, &q0, &q1);
        int64_t cpu_q1 = now_qpc();
        int c1 = (int)GetCurrentProcessorNumber();

        fprintf(fs, "%s,%d,%d,%d,%d,%d,%.4f,%.4f,%.4f,%.4f,%.4f,%.4f,%.2f,%.4f,%lu,%d,%d,%lld,%lld\n",
                g_arm_name, cpu, g_topo[cpu].eff_class, g_topo[cpu].sched_class, g_topo[cpu].llc_idx,
                g_topo[cpu].parked, ghz_100, g_med, g_mn, g_mx, ghz_1500,
                chase_ns, chase_cyc, mixed_ns, cur_mhz, c0, c1,
                (long long)cpu_q0, (long long)cpu_q1);
        fflush(fs);
    }
    fclose(fs);
    _aligned_free(chase_buf);

    /* 3. dvfs_ramp.csv: high-resolution ~1ms cold-wake slices (0-50ms) on representative tiers */
    int ramp_cpus[64];
    int nramp = is_quick ? nsel : select_cpus("reps", ncpu, ramp_cpus);
    if (is_quick) {
        for (int i = 0; i < nsel; i++) ramp_cpus[i] = sel_cpus[i];
    }
    snprintf(path, sizeof(path), "%s\\dvfs_ramp.csv", out_dir);
    FILE *fr = fopen(path, "w");
    fprintf(fr, "arm,cpu,sched_class,llc_idx,slice,t_ms,dt_ms,ghz,qpc_start,qpc_end\n");
    for (int ri = 0; ri < nramp; ri++) {
        int cpu = ramp_cpus[ri];
        pin_current_thread(cpu);
        Sleep(600); /* allow core to settle to true idle floor */
        int64_t q_origin = now_qpc();
        for (int sl = 0; sl < 50; sl++) {
            int64_t q0 = now_qpc();
            g_sink ^= dependent(450000ULL); /* 3.6M ops -> ~0.9ms @ 4.0GHz, ~2.6ms @ 1.38GHz */
            int64_t q1 = now_qpc();
            double dt_ns = qpc_to_ns(q1 - q0);
            double ghz = (8.0 * 450000.0) / dt_ns;
            double t_ms = qpc_to_ns(q1 - q_origin) / 1e6;
            fprintf(fr, "%s,%d,%d,%d,%d,%.3f,%.3f,%.4f,%lld,%lld\n",
                    g_arm_name, cpu, g_topo[cpu].sched_class, g_topo[cpu].llc_idx,
                    sl + 1, t_ms, dt_ns / 1e6, ghz, (long long)q0, (long long)q1);
        }
        int64_t q_end = now_qpc();
        record_timeline("dvfs_ramp_1ms", cpu, "50_slices", q_origin, q_end, 0.0);
        fflush(fr);
    }
    fclose(fr);

    /* 4. multicore_droop.csv */
    snprintf(path, sizeof(path), "%s\\multicore_droop.csv", out_dir);
    FILE *fm = fopen(path, "w");
    fprintf(fm, "arm,test,n_threads,cpus,per_cpu_ghz,mean_ghz,min_ghz,max_ghz,qpc_start,qpc_end\n");

    int pcpus[64];
    int np = select_cpus("pcores", ncpu, pcpus);
    if (np >= 2) {
        double res[64] = {0};
        int64_t q0 = 0, q1 = 0;

        /* All P-cores simultaneously */
        Sleep(250);
        run_multicore_group(pcpus, np, 120000000ULL, 140000000ULL, res, &q0, &q1);
        write_mc_row(fm, "all_pcores", pcpus, np, res, q0, q1);

        if (!is_quick) {
            /* Split by LLC cluster to test cluster-level vs per-core rails */
            int llcs[8], nllc = 0;
            for (int i = 0; i < np; i++) {
                int l = g_topo[pcpus[i]].llc_idx;
                int seen = 0;
                for (int j = 0; j < nllc; j++) if (llcs[j] == l) seen = 1;
                if (!seen && nllc < 8) llcs[nllc++] = l;
            }
            if (nllc > 1) {
                for (int li = 0; li < nllc; li++) {
                    int grp[64], ng = 0;
                    for (int i = 0; i < np; i++) {
                        if (g_topo[pcpus[i]].llc_idx == llcs[li]) grp[ng++] = pcpus[i];
                    }
                    if (ng >= 2) {
                        char tname[32];
                        snprintf(tname, sizeof(tname), "cluster_llc%d", llcs[li]);
                        Sleep(200);
                        run_multicore_group(grp, ng, 100000000ULL, 120000000ULL, res, &q0, &q1);
                        write_mc_row(fm, tname, grp, ng, res, q0, q1);
                    }
                }
            }

            /* Pairwise: top sched_class P-core with lowest & mid sched_class P-cores */
            int top_c = pcpus[0], mid_c = pcpus[0], low_c = pcpus[0];
            for (int i = 1; i < np; i++) {
                int c = pcpus[i];
                if (g_topo[c].sched_class > g_topo[top_c].sched_class ||
                    (g_topo[c].sched_class == g_topo[top_c].sched_class && c > top_c)) top_c = c;
                if (g_topo[c].sched_class < g_topo[low_c].sched_class ||
                    (g_topo[c].sched_class == g_topo[low_c].sched_class && c < low_c)) low_c = c;
            }
            mid_c = pcpus[np / 2];
            for (int i = 0; i < np; i++) {
                int c = pcpus[i];
                if (c != top_c && g_topo[c].llc_idx == g_topo[top_c].llc_idx &&
                    g_topo[c].sched_class < g_topo[top_c].sched_class) {
                    mid_c = c;
                    break;
                }
            }
            if (mid_c != top_c) {
                int pair[2] = {top_c, mid_c};
                char tname[32];
                snprintf(tname, sizeof(tname), "pair_%d_%d", top_c, mid_c);
                Sleep(200);
                run_multicore_group(pair, 2, 100000000ULL, 120000000ULL, res, &q0, &q1);
                write_mc_row(fm, tname, pair, 2, res, q0, q1);
            }
            if (low_c != top_c && low_c != mid_c) {
                int pair[2] = {top_c, low_c};
                char tname[32];
                snprintf(tname, sizeof(tname), "pair_%d_%d", top_c, low_c);
                Sleep(200);
                run_multicore_group(pair, 2, 100000000ULL, 120000000ULL, res, &q0, &q1);
                write_mc_row(fm, tname, pair, 2, res, q0, q1);
            }
        }
    }
    fclose(fm);

    if (g_timeline) fclose(g_timeline);
    printf("core_freq_sweep complete: arm=%s mode=%s nsel=%d/%d (sink=%llu)\n",
           g_arm_name, mode, nsel, ncpu, (unsigned long long)g_sink);
    return 0;
}
