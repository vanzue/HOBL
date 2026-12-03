// Copyright (c) Microsoft. Licensed under the MIT license.
#include <windows.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

extern uint64_t counted_sum(uint64_t iterations);
extern const unsigned char counted_sum_end[];

enum { N = 4194304 };
typedef struct {
    HANDLE go, done, thread;
    DWORD cpu, tid;
    uint64_t n, result;
} Worker;

static void require(int ok, const char *why) {
    if (!ok) {
        fprintf(stderr, " ERROR - %s\n", why);
        ExitProcess(1);
    }
}

static int64_t tick(void) {
    LARGE_INTEGER t;
    require(QueryPerformanceCounter(&t), "QueryPerformanceCounter failed");
    return t.QuadPart;
}

static DWORD WINAPI run_worker(void *arg) {
    Worker *w = arg;
    require(SetThreadAffinityMask(GetCurrentThread(), (DWORD_PTR)1 << w->cpu) != 0, "Cannot pin worker");
    w->tid = GetCurrentThreadId();
    require(GetCurrentProcessorNumber() == w->cpu && counted_sum(16) == 136, "Worker warmup failed");
    require(SetEvent(w->done), "Cannot signal ready");
    for (;;) {
        require(WaitForSingleObject(w->go, INFINITE) == WAIT_OBJECT_0, "Worker wait failed");
        if (w->n == UINT64_MAX) return 0;
        w->result = counted_sum(w->n);
        require(SetEvent(w->done), "Cannot signal completion");
    }
}

static void await(HANDLE event) {
    require(WaitForSingleObject(event, 30000) == WAIT_OBJECT_0, "Worker timeout");
}

static uint64_t number(const wchar_t *arg) {
    wchar_t *end;
    uint64_t value = _wcstoui64(arg, &end, 10);
    require(*arg >= L'0' && *arg <= L'9' && *end == 0, "Invalid numeric argument");
    return value;
}

int wmain(int argc, wchar_t **argv) {
    require(argc == 5 && GetActiveProcessorGroupCount() == 1, "Expected blocks.csv, two distinct cores and trace QPC");
    LARGE_INTEGER freq;
    require(QueryPerformanceFrequency(&freq), "Missing QPC frequency");
    int64_t start = (int64_t)number(argv[4]);
    require(start > 0 && start <= tick(), "Invalid trace start");
    Worker workers[2] = {0};
    for (int j = 0; j < 2; ++j) {
        uint64_t cpu = number(argv[j+2]);
        require(cpu < 64 && cpu < GetActiveProcessorCount(0) && (!j || cpu != workers[0].cpu), "Invalid CPU");
        Worker *w = &workers[j];
        w->cpu = (DWORD)cpu;
        w->go = CreateEventW(NULL, FALSE, FALSE, NULL);
        w->done = CreateEventW(NULL, FALSE, FALSE, NULL);
        require(w->go && w->done, "Cannot create worker events");
        w->thread = CreateThread(NULL, 0, run_worker, w, 0, NULL);
        require(w->thread != NULL, "Cannot create worker");
        await(w->done);
    }
    const unsigned char *body = (const unsigned char *)(uintptr_t)&counted_sum;
    require((uintptr_t)counted_sum_end - (uintptr_t)body == 28, "Unexpected counted loop size");
    char hex[57];
    for (int k = 0; k < 28; ++k) sprintf_s(hex+2*k, sizeof(hex)-2*k, "%02x", (unsigned)body[k]);
    FILE *log = NULL;
    require(_wfopen_s(&log, argv[1], L"wx") == 0, "Cannot create new blocks.csv");
    fprintf(log, "phase,cpu,repetitions,pid,tid,start_qpc,end_qpc,frequency,result,order,kernel_hex\n");
    const char *labels[] = {"early", "rewake", "late"};
    const int delay[] = {0, 4, 25};
    Sleep(50);
    for (int p = 0; p < 3; ++p) {
        while (tick()-start < delay[p]*freq.QuadPart) Sleep(25);
        for (int reverse = 0; reverse < 2; ++reverse) {
            for (int j = 0; j < 2; ++j) {
                Worker *w = &workers[reverse ? 1-j : j];
                for (int k = 0; k < 3; ++k) {
                    uint64_t n = (uint64_t)(reverse ? 2-k : k) * N;
                    w->n = n;
                    int64_t a = tick();
                    require(SetEvent(w->go), "Cannot start block");
                    await(w->done);
                    // End on the controller, after the measured thread has parked.
                    Sleep(35);
                    int64_t b = tick();
                    require(w->result == n*(n+1)/2, "Wrong native result");
                    require(fprintf(log, "%s,%lu,%llu,%lu,%lu,%lld,%lld,%lld,%llu,%s,%s\n",
                            labels[p], w->cpu, n, GetCurrentProcessId(), w->tid, a, b, freq.QuadPart, w->result,
                            reverse ? "reverse" : "forward", hex) > 0 && fflush(log) == 0, "Cannot write block");
                }
            }
        }
    }
    for (int j = 0; j < 2; ++j) {
        Worker *w = &workers[j];
        w->n = UINT64_MAX;
        require(SetEvent(w->go), "Cannot end worker");
        await(w->thread);
        CloseHandle(w->thread);
        CloseHandle(w->go);
        CloseHandle(w->done);
    }
    return fclose(log) != 0;
}
