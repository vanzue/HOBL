// Copyright (c) Microsoft. Licensed under the MIT license.
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#ifdef _WIN32
#include <windows.h>
static double cpu(void) {
    FILETIME creation, exit_time, kernel, user;
    if (!GetThreadTimes(GetCurrentThread(), &creation, &exit_time, &kernel, &user)) exit(2);
    return (((uint64_t)kernel.dwHighDateTime << 32 | kernel.dwLowDateTime)
          + ((uint64_t)user.dwHighDateTime << 32 | user.dwLowDateTime)) * 1e-7;
}
static double wall(void) {
    LARGE_INTEGER tick, freq;
    if (!QueryPerformanceCounter(&tick) || !QueryPerformanceFrequency(&freq)) exit(2);
    return (double)tick.QuadPart / freq.QuadPart;
}
#else
#include <time.h>
static double now(clockid_t clock) {
    struct timespec t;
    if (clock_gettime(clock, &t)) exit(2);
    return t.tv_sec + t.tv_nsec * 1e-9;
}
#define cpu() now(CLOCK_THREAD_CPUTIME_ID)
#define wall() now(CLOCK_MONOTONIC)
#endif
typedef struct Node { struct Node *next; } Node;
typedef uintptr_t (*Kernel)(uint64_t, Node *);
extern uintptr_t independent(uint64_t, Node *), dependent(uint64_t, Node *), chase(uint64_t, Node *);
extern const unsigned char independent_end[], dependent_end[], chase_end[];

static void bytes(Kernel start, const unsigned char *end) {
    uintptr_t p = (uintptr_t)start, n = (uintptr_t)end - p;
    if (!n || n > 512 || (p & 63)) exit(2);
    for (uintptr_t i = 0; i < n; ++i) printf("%02x", ((const unsigned char *)p)[i]);
}
// Insert each new node into one deterministic cycle, independent of virtual addresses.
static Node *ring(size_t n) {
    Node *a = malloc(n * sizeof(*a));
    if (!a) exit(2);
    uint32_t s = 0x253a7f11;
    a[0].next = a;
    for (size_t i = 1; i < n; ++i) {
        s ^= s << 13; s ^= s >> 17; s ^= s << 5;
        size_t j = s % i;
        a[i].next = a[j].next;
        a[j].next = &a[i];
    }
    return a;
}
int main(void) {
    const uint64_t alu = UINT64_C(1500000000);
    const uint64_t iterations[] = {alu, alu, (UINT64_C(1) << 30) + 257, (UINT64_C(1) << 26) + 257};
    const size_t sizes[] = {4096 / sizeof(Node), (128u << 20) / sizeof(Node)};
    Node *rings[] = {ring(sizes[0]), ring(sizes[1])};
    uintptr_t expected[] = {8 * alu, 8 * alu, 0, 0};
    const char *names[] = {"independent", "dependent", "chase4KiB", "chase128MiB"};
    Kernel kernels[] = {independent, dependent, chase, chase};
    const unsigned char *ends[] = {independent_end, dependent_end, chase_end, chase_end};
    for (int i = 0; i < 2; ++i) {
        Node *p = rings[i];
        for (size_t j = 0; j < sizes[i]; ++j) {
            if (j == 257) expected[i+2] = (uintptr_t)(p - rings[i]);
            p = p->next;
            if ((p == rings[i]) != (j + 1 == sizes[i])) return 2;
        }
    }
    puts("round,kernel,operations,checksum,cpu_s,wall_s,machine_code");
    for (int round = 0; round <= 8; ++round) {
        for (int pos = 0; pos < 4; ++pos) {
            int k = (pos + round) % 4;
            Node *base = k < 2 ? NULL : rings[k-2];
            double w = wall(), c = cpu();
            uintptr_t value = kernels[k](iterations[k], base);
            c = cpu() - c; w = wall() - w;
            if (base) value = (value - (uintptr_t)base) / sizeof(Node);
            if (value != expected[k] || c <= 0 || w <= 0) return 2;
            printf("%d,%s,%" PRIu64 ",%" PRIuPTR ",%.9f,%.9f,", round, names[k],
                   base ? iterations[k] : 8 * alu, value, c, w);
            bytes(kernels[k], ends[k]);
            puts(""); fflush(stdout);
        }
    }
    free(rings[0]); free(rings[1]);
    return 0;
}
