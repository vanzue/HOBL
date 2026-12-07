#define _CRT_SECURE_NO_WARNINGS
#define WIN32_LEAN_AND_MEAN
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

static double now_ns(void) {
    LARGE_INTEGER c;
    QueryPerformanceCounter(&c);
    return (double)c.QuadPart * 1e9 / (double)g_qpf.QuadPart;
}

static int cmp_double(const void *a, const void *b) {
    double da = *(const double *)a, db = *(const double *)b;
    return (da < db) ? -1 : (da > db) ? 1 : 0;
}

static void pin_current_thread(int cpu) {
    DWORD_PTR mask = ((DWORD_PTR)1) << cpu;
    SetThreadAffinityMask(GetCurrentThread(), mask);
    SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_HIGHEST);
    Sleep(5);
}

static double measure_dep_ghz(uint64_t iters) {
    double t0 = now_ns();
    g_sink ^= dependent(iters);
    double dt = now_ns() - t0;
    return (8.0 * (double)iters) / dt; /* 8 chained 1-cycle ADD ops per iter -> GHz */
}

static double measure_indep_ns_per_iter(uint64_t iters) {
    double t0 = now_ns();
    g_sink ^= independent(iters);
    double dt = now_ns() - t0;
    return dt / (double)iters;
}

static void **build_chase_4k(void) {
    /* 4 KiB = 512 pointers (8 bytes each), stride-64B (8 pointers) = 64 cache lines */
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

static double measure_chase_ns(void **buf, uint64_t iters) {
    void *p = buf[0];
    double t0 = now_ns();
    p = chase(p, iters);
    double dt = now_ns() - t0;
    g_sink ^= (uint64_t)(uintptr_t)p;
    return dt / (8.0 * (double)iters);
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
    int total_threads;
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
    a->ghz = measure_dep_ghz(a->measure_iters);
    a->cpu_end = (int)GetCurrentProcessorNumber();
    return 0;
}

static void run_multicore_group(const int *cpus, int n, uint64_t warmup_iters, uint64_t measure_iters, double *out_ghz) {
    HANDLE threads[64];
    WorkerArg args[64];
    volatile LONG ready_cnt = 0;
    volatile LONG go_flag = 0;

    for (int i = 0; i < n; i++) {
        args[i].cpu = cpus[i];
        args[i].ready_cnt = &ready_cnt;
        args[i].go_flag = &go_flag;
        args[i].total_threads = n;
        args[i].warmup_iters = warmup_iters;
        args[i].measure_iters = measure_iters;
        args[i].ghz = 0.0;
        threads[i] = CreateThread(NULL, 0, mc_worker, &args[i], 0, NULL);
    }
    while (InterlockedCompareExchange(&ready_cnt, 0, 0) < n) {
        Sleep(1);
    }
    InterlockedExchange(&go_flag, 1);
    WaitForMultipleObjects((DWORD)n, threads, TRUE, INFINITE);
    for (int i = 0; i < n; i++) {
        CloseHandle(threads[i]);
        out_ghz[i] = args[i].ghz;
    }
}

static CpuInfo g_topo[64];

static int cmp_rank_desc(const void *a, const void *b) {
    int ca = *(const int *)a, cb = *(const int *)b;
    if (g_topo[ca].sched_class != g_topo[cb].sched_class)
        return g_topo[cb].sched_class - g_topo[ca].sched_class;
    if (g_topo[ca].eff_class != g_topo[cb].eff_class)
        return g_topo[cb].eff_class - g_topo[ca].eff_class;
    return cb - ca;
}

int main(int argc, char **argv) {
    if (argc < 2) {
        fprintf(stderr, "Usage: core_freq_sweep.exe <output_dir>\n");
        return 1;
    }
    const char *out_dir = argv[1];
    QueryPerformanceFrequency(&g_qpf);
    SetPriorityClass(GetCurrentProcess(), HIGH_PRIORITY_CLASS);

    int ncpu = query_topology(g_topo, 64);
    char path[MAX_PATH];

    /* 1. Write topology.csv */
    snprintf(path, sizeof(path), "%s\\topology.csv", out_dir);
    FILE *ft = fopen(path, "w");
    fprintf(ft, "cpu,core_idx,llc_idx,eff_class,sched_class,parked,allocated,max_mhz,cur_mhz,mhz_limit\n");
    for (int i = 0; i < ncpu; i++) {
        fprintf(ft, "%d,%d,%d,%d,%d,%d,%d,%lu,%lu,%lu\n",
                g_topo[i].cpu, g_topo[i].core_idx, g_topo[i].llc_idx,
                g_topo[i].eff_class, g_topo[i].sched_class,
                g_topo[i].parked, g_topo[i].allocated,
                g_topo[i].max_mhz, g_topo[i].cur_mhz, g_topo[i].mhz_limit);
    }
    fclose(ft);

    /* 2. Solo steady-state sweep across all logical CPUs */
    void **chase_buf = build_chase_4k();
    snprintf(path, sizeof(path), "%s\\solo_sweep.csv", out_dir);
    FILE *fs = fopen(path, "w");
    fprintf(fs, "cpu,eff_class,sched_class,llc_idx,solo_dep_ghz_med,solo_dep_ghz_max,solo_dep_ghz_min,dep_ns_per_op,indep_ns_per_iter,indep_ops_per_cycle,chase4k_ns,chase4k_cycles,cur_mhz_load,cpu_start,cpu_end\n");

    double solo_ghz[64] = {0};
    for (int cpu = 0; cpu < ncpu; cpu++) {
        pin_current_thread(cpu);
        int c0 = (int)GetCurrentProcessorNumber();
        /* Warmup ~400ms at ~3GHz -> 150M iters (1.2B ops) */
        g_sink ^= dependent(120000000ULL);
        double samples[5];
        for (int s = 0; s < 5; s++) {
            samples[s] = measure_dep_ghz(60000000ULL); /* ~120-200ms */
        }
        ULONG cur_mhz = get_cpu_current_mhz(cpu, ncpu);
        double indep_ns = measure_indep_ns_per_iter(80000000ULL);
        double chase_ns = measure_chase_ns(chase_buf, 20000000ULL);
        int c1 = (int)GetCurrentProcessorNumber();

        qsort(samples, 5, sizeof(double), cmp_double);
        double med = samples[2];
        double mn = samples[0];
        double mx = samples[4];
        solo_ghz[cpu] = med;
        double dep_ns_op = 1.0 / med;
        /* independent has 8 add ops per iter; ops/cycle = (8 / indep_ns) / med */
        double indep_opc = (8.0 / indep_ns) / med;
        double chase_cyc = chase_ns * med;

        fprintf(fs, "%d,%d,%d,%d,%.4f,%.4f,%.4f,%.4f,%.4f,%.3f,%.4f,%.2f,%lu,%d,%d\n",
                cpu, g_topo[cpu].eff_class, g_topo[cpu].sched_class, g_topo[cpu].llc_idx,
                med, mx, mn, dep_ns_op, indep_ns, indep_opc, chase_ns, chase_cyc, cur_mhz, c0, c1);
        fflush(fs);
    }
    fclose(fs);
    _aligned_free(chase_buf);

    /* 3. DVFS ramp-up curve on representative cores */
    int ramp_cpus[] = {0, 5, 6, 9, 10, 14, 15, 18, 19};
    int nramp = (int)(sizeof(ramp_cpus) / sizeof(ramp_cpus[0]));
    snprintf(path, sizeof(path), "%s\\dvfs_ramp.csv", out_dir);
    FILE *fr = fopen(path, "w");
    fprintf(fr, "cpu,slice,t_ms,ghz\n");
    for (int ri = 0; ri < nramp; ri++) {
        int cpu = ramp_cpus[ri];
        if (cpu >= ncpu) continue;
        pin_current_thread(cpu);
        Sleep(600); /* let core idle down */
        double t_origin = now_ns();
        for (int sl = 0; sl < 40; sl++) {
            double t_s = now_ns();
            g_sink ^= dependent(2000000ULL); /* 16M ops -> ~4-10ms */
            double t_e = now_ns();
            double ghz = (8.0 * 2000000.0) / (t_e - t_s);
            double t_ms = (t_e - t_origin) / 1e6;
            fprintf(fr, "%d,%d,%.2f,%.4f\n", cpu, sl + 1, t_ms, ghz);
        }
        fflush(fr);
    }
    fclose(fr);

    /* 4. Multi-core droop: pairwise with highest core + N-core scaling */
    snprintf(path, sizeof(path), "%s\\multicore_droop.csv", out_dir);
    FILE *fm = fopen(path, "w");
    fprintf(fm, "test,n_threads,cpus,per_cpu_ghz,top_core_ghz,mean_ghz,min_ghz,max_ghz\n");

    int top_cpu = ncpu - 1;
    int partners[] = {18, 17, 16, 15, 14, 10, 9, 6, 5, 0};
    int npart = (int)(sizeof(partners) / sizeof(partners[0]));
    for (int pi = 0; pi < npart; pi++) {
        int j = partners[pi];
        if (j >= ncpu || j == top_cpu) continue;
        int pair[2] = {top_cpu, j};
        double res[2] = {0};
        Sleep(200);
        run_multicore_group(pair, 2, 100000000ULL, 120000000ULL, res);
        fprintf(fm, "pair_%d_%d,2,\"%d;%d\",\"%.3f;%.3f\",%.4f,%.4f,%.4f,%.4f\n",
                top_cpu, j, top_cpu, j, res[0], res[1],
                res[0], (res[0] + res[1]) / 2.0,
                res[0] < res[1] ? res[0] : res[1],
                res[0] > res[1] ? res[0] : res[1]);
        fflush(fm);
    }

    int ranked[64];
    for (int i = 0; i < ncpu; i++) ranked[i] = i;
    qsort(ranked, (size_t)ncpu, sizeof(int), cmp_rank_desc);

    int counts[] = {1, 2, 3, 4, 6, 8, 10, 15, 20};
    int ncounts = (int)(sizeof(counts) / sizeof(counts[0]));
    for (int ci = 0; ci < ncounts; ci++) {
        int n = counts[ci];
        if (n > ncpu) continue;
        double res[64] = {0};
        Sleep(250);
        run_multicore_group(ranked, n, 120000000ULL, 150000000ULL, res);
        double sum = 0.0, mn = 1e9, mx = 0.0;
        for (int i = 0; i < n; i++) {
            sum += res[i];
            if (res[i] < mn) mn = res[i];
            if (res[i] > mx) mx = res[i];
        }
        fprintf(fm, "scale_%d,%d,\"", n, n);
        for (int i = 0; i < n; i++) fprintf(fm, "%s%d", i ? ";" : "", ranked[i]);
        fprintf(fm, "\",\"");
        for (int i = 0; i < n; i++) fprintf(fm, "%s%.3f", i ? ";" : "", res[i]);
        fprintf(fm, "\",%.4f,%.4f,%.4f,%.4f\n", res[0], sum / n, mn, mx);
        fflush(fm);
    }

    /* Also test all E-cores (eff_class == 0) together and all P-cores (eff_class > 0) together */
    int e_cpus[64], p_cpus[64], ne = 0, np = 0;
    for (int i = 0; i < ncpu; i++) {
        if (g_topo[i].eff_class == 0) e_cpus[ne++] = i;
        else p_cpus[np++] = i;
    }
    if (np > 0) {
        double res[64] = {0};
        Sleep(250);
        run_multicore_group(p_cpus, np, 120000000ULL, 150000000ULL, res);
        double sum = 0.0, mn = 1e9, mx = 0.0;
        for (int i = 0; i < np; i++) { sum += res[i]; if (res[i] < mn) mn = res[i]; if (res[i] > mx) mx = res[i]; }
        fprintf(fm, "all_pcores,%d,\"", np);
        for (int i = 0; i < np; i++) fprintf(fm, "%s%d", i ? ";" : "", p_cpus[i]);
        fprintf(fm, "\",\"");
        for (int i = 0; i < np; i++) fprintf(fm, "%s%.3f", i ? ";" : "", res[i]);
        fprintf(fm, "\",%.4f,%.4f,%.4f,%.4f\n", res[np - 1], sum / np, mn, mx);
    }
    if (ne > 0) {
        double res[64] = {0};
        Sleep(250);
        run_multicore_group(e_cpus, ne, 100000000ULL, 120000000ULL, res);
        double sum = 0.0, mn = 1e9, mx = 0.0;
        for (int i = 0; i < ne; i++) { sum += res[i]; if (res[i] < mn) mn = res[i]; if (res[i] > mx) mx = res[i]; }
        fprintf(fm, "all_ecores,%d,\"", ne);
        for (int i = 0; i < ne; i++) fprintf(fm, "%s%d", i ? ";" : "", e_cpus[i]);
        fprintf(fm, "\",\"");
        for (int i = 0; i < ne; i++) fprintf(fm, "%s%.3f", i ? ";" : "", res[i]);
        fprintf(fm, "\",%.4f,%.4f,%.4f,%.4f\n", res[ne - 1], sum / ne, mn, mx);
    }
    fclose(fm);

    printf("core_freq_sweep complete: ncpu=%d, out=%s (sink=%llu)\n", ncpu, out_dir, (unsigned long long)g_sink);
    return 0;
}
