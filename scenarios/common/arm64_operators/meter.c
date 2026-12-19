#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "fixture.h"

static void require(int ok, const char *message) {
    if (!ok) { fprintf(stderr, " ERROR - %s\n", message); exit(2); }
}

static uint64_t pid, tid, num, den;
#ifdef _WIN32
#define _WIN32_WINNT 0x0A00
#include <windows.h>
#include <bcrypt.h>
static void clocks(void) {
    LARGE_INTEGER hz;
    require(QueryPerformanceFrequency(&hz), "Missing QPC frequency");
    num = 1000000000; den = hz.QuadPart;
    pid = GetCurrentProcessId(); tid = GetCurrentThreadId();
}
static uint64_t tick(void) {
    LARGE_INTEGER v;
    require(QueryPerformanceCounter(&v), "QPC unavailable");
    return v.QuadPart;
}
static uint64_t ft(FILETIME t) { return ((uint64_t)t.dwHighDateTime << 32) | t.dwLowDateTime; }
static uint64_t utc(void) {
    FILETIME t;
    GetSystemTimePreciseAsFileTime(&t);
    return (ft(t) - UINT64_C(116444736000000000))*100;
}
static uint64_t cpu(void) {
    FILETIME c,e,k,u;
    require(GetThreadTimes(GetCurrentThread(), &c,&e,&k,&u), "Thread clock unavailable");
    return (ft(k)+ft(u))*100;
}
static int core(void) {
    PROCESSOR_NUMBER p;
    GetCurrentProcessorNumberEx(&p);
    return 64*p.Group + p.Number;
}
static int ac(void) {
    SYSTEM_POWER_STATUS v;
    return GetSystemPowerStatus(&v) && v.ACLineStatus == 1;
}
static void park(void) { Sleep(25); }
static int counts(uint64_t *v) { (void)v; return 0; }  // External CSwitch PMC snapshots only.
#else
#include <CommonCrypto/CommonDigest.h>
#include <CoreFoundation/CoreFoundation.h>
#include <IOKit/ps/IOPowerSources.h>
#include <IOKit/ps/IOPSKeys.h>
#include <dlfcn.h>
#include <mach/mach_time.h>
#include <pthread.h>
#include <time.h>
#include <unistd.h>
static int (*selfcounts)(uint32_t, void *, size_t);
static void clocks(void) {
    mach_timebase_info_data_t t;
    require(mach_timebase_info(&t) == KERN_SUCCESS && !pthread_threadid_np(NULL, &tid), "Mach clock/TID");
    num = t.numer; den = t.denom; pid = getpid();
    selfcounts = (int (*)(uint32_t, void *, size_t))dlsym(RTLD_DEFAULT, "thread_selfcounts");
}
static uint64_t tick(void) { return mach_absolute_time(); }
static uint64_t utc(void) { return clock_gettime_nsec_np(CLOCK_REALTIME); }
static uint64_t cpu(void) { return clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID); }
static int core(void) { return -1; }  // Resolve from the same Instruments recording, never from GHz.
static int ac(void) {
    CFTypeRef info = IOPSCopyPowerSourcesInfo();
    if (!info) return 0;
    CFStringRef type = IOPSGetProvidingPowerSourceType(info);
    int ok = type && CFEqual(type, CFSTR(kIOPSACPowerValue));
    CFRelease(info);
    return ok;
}
static void park(void) { usleep(25000); }
static int counts(uint64_t *v) { return selfcounts && !selfcounts(1, v, 2*sizeof(*v)); }
#endif

static void digest(char out[65], const void *data, unsigned n) {
    unsigned char hash[32];
#ifdef _WIN32
    require(BCryptHash(BCRYPT_SHA256_ALG_HANDLE, NULL, 0, (PUCHAR)data, n, hash, 32) == 0, "SHA256");
#else
    require(CC_SHA256(data, n, hash) != NULL, "SHA256");
#endif
    for (unsigned i = 0; i < 32; i++) snprintf(out+2*i, 3, "%02x", hash[i]);
}

typedef uint64_t Kernel(uintptr_t, uintptr_t, uintptr_t, uintptr_t);
enum Kind { REF, PROBE, ADD, SEL, PTR, IDX, PRED, MIX, CODE };
#define CASES(X) \
    X(ref,    lookup, lookup_ref, REF,   0, 90444) \
    X(aa,     lookup, probe_aa,   PROBE, 0, 90444) \
    X(a,      lookup, probe_a,    PROBE, 0, 90444) \
    X(c,      lookup, probe_c,    PROBE, 0, 90444) \
    X(b,      lookup, probe_b,    PROBE, 0, 90444) \
    X(d,      lookup, probe_d,    PROBE, 0, 90444) \
    X(add1,   loads,  add1,       ADD,   1, 0) \
    X(add8,   loads,  add8,       ADD,   8, 0) \
    X(ptr1,   loads,  ptr1,       PTR,   1, 4096) \
    X(ptr8,   loads,  ptr8,       PTR,   8, 4096) \
    X(ptr2,   loads,  ptr2,       PTR,   2, 4096) \
    X(ptr4,   loads,  ptr4,       PTR,   4, 4096) \
    X(idx1,   loads,  idx1,       IDX,   1, 4096) \
    X(idx8,   loads,  idx8,       IDX,   8, 4096) \
    X(idx2,   loads,  idx2,       IDX,   2, 4096) \
    X(idx4,   loads,  idx4,       IDX,   4, 4096) \
    X(sel1,   loads,  sel1,       SEL,   1, 0) \
    X(sel8,   loads,  sel8,       SEL,   8, 0) \
    X(small1, spread, ptr1,       PTR,   1, 4096) \
    X(small8, spread, ptr8,       PTR,   8, 4096) \
    X(large1, spread, ptr1,       PTR,   1, 262144) \
    X(large8, spread, ptr8,       PTR,   8, 262144) \
    X(bp,     branch, branch_op,  PRED,  0, 15872) \
    X(bm,     branch, branch_op,  MIX,   0, 15872) \
    X(sp,     branch, select_op,  PRED,  0, 15872) \
    X(sm,     branch, select_op,  MIX,   0, 15872) \
    X(i4,     front,  code4,      CODE,  0, 0) \
    X(i256,   front,  code256,    CODE,  0, 0) \
    X(i32,    front,  code32,     CODE,  0, 0) \
    X(i128,   front,  code128,    CODE,  0, 0) \
    X(i64,    front,  code64,     CODE,  0, 0) \
    X(i512,   front,  code512,    CODE,  0, 0)

#define DECL(id,s,f,t,k,b) extern Kernel f; extern const unsigned char f##_end[];
CASES(DECL)
typedef struct {
    const char *id, *suite, *name;
    Kernel *fn;
    const unsigned char *end;
    enum Kind kind;
    unsigned lanes, bytes;
} Case;
#define ROW(id,s,f,t,k,b) {#id,#s,#f,f,f##_end,t,k,b},
static const Case cases[] = { CASES(ROW) };
#define LENGTH(a) (sizeof(a)/sizeof((a)[0]))
static uint8_t *memory;
static uint32_t perm[262144/8];
static uint64_t state[8], expected[8];

static uint32_t draw(uint32_t *x) {
    *x ^= *x << 13; *x ^= *x >> 17; *x ^= *x << 5;
    return *x;
}

static uint64_t node(enum Kind kind, uint32_t i) {
    return kind == PTR ? (uintptr_t)(memory + 8*i) : 2*i;
}

typedef struct {
    uintptr_t args[4];
    uint64_t n, ops, instructions, result;
    char input[65];
} Work;

static Work setup(const Case *c, unsigned scale, int smoke) {
    Work v = {0};
    uint32_t seed = 0x253a7f11;
    unsigned k = c->lanes;
    if (c->kind == PROBE || c->kind == REF) {
        uint32_t *q = (uint32_t *)(memory + 98304);
        memcpy(memory, arena_words, sizeof(arena_words));
        memset(memory + sizeof(arena_words), 0, 98304 - sizeof(arena_words));
        memcpy(q, original_queries, sizeof(original_queries));
        for (unsigned i=0; i<16; i++) {
            if (c->kind == PROBE) q[8*i+3] = rank_bias[i];
            uint64_t want = c->kind == REF ? 0 : expected_bound[i];
            require(c->fn((uintptr_t)memory, (uintptr_t)(q+8*i), 1, 1) == want, "Wrong individual bound");
            v.result += want;
        }
        digest(v.input, memory, 98304+sizeof(original_queries));
        v.n = scale * (smoke ? 65 : 65536);
        v.args[0]=(uintptr_t)memory; v.args[1]=(uintptr_t)q; v.args[2]=16; v.args[3]=v.n;
        v.ops = 124*v.n;
        v.instructions = 3 + (c->kind == REF ? 2132 : 2396)*v.n;
        v.result *= v.n;
    } else if (k) {
        v.n = scale * (smoke ? 4099 : 4194321);
        v.ops = 8*v.n;
        v.instructions = 11 + (c->kind == SEL ? 18 : 10)*v.n;
        v.args[0]=v.n; v.args[1]=(uintptr_t)state; v.args[2]=(uintptr_t)memory;
        for (unsigned j=0; j<8; j++) state[j]=expected[j]=1;
        if (c->bytes) {
            unsigned n = c->bytes/8;
            uint64_t *ring = (uint64_t *)memory;
            for (unsigned i=0; i<n; i++) {
                unsigned j=draw(&seed)%(i+1);
                if (j!=i) perm[i]=perm[j];
                perm[j]=i;
            }
            // Interleaved chains advance k places. Every lane count issues the same
            // program-order sequence perm[0], perm[1], ... at the very same addresses.
            for (unsigned i=0; i<n; i++) ring[perm[i]]=node(c->kind,perm[(i+k)%n]);
            for (unsigned j=0; j<k; j++) {
                state[j]=node(c->kind,perm[j]);
                expected[j]=node(c->kind,perm[(v.ops+j)%n]);
                uint64_t p=state[j];
                for (unsigned i=j; i<n; i+=k) {
                    require(p == node(c->kind,perm[i]), "Wrong address permutation");
                    p=ring[perm[i]];
                }
                require(p==state[j], "Chain does not close");
            }
            digest(v.input,perm,n*sizeof(*perm));
        } else {
            digest(v.input,state,sizeof(state));
            for (unsigned j=0; j<k; j++) expected[j] += c->kind==SEL ? (v.ops/k)%2 : v.ops/k;
        }
    } else if (c->kind == CODE) {
        v.args[0]=v.n=scale * (smoke ? 129 : 131072);
        v.result=v.ops=1021*v.n;
        v.instructions=25+1023*v.n;
        digest(v.input,&v.n,sizeof(v.n));
    } else {
        v.args[0]=v.n=scale * (smoke ? 3 : 1024);
        v.args[1]=(uintptr_t)memory; v.args[2]=c->bytes;
        for (unsigned i=0; i<c->bytes; i++) {
            uint8_t b=(uint8_t)loop_bits[i%LENGTH(loop_bits)];
            unsigned j=c->kind==MIX ? draw(&seed)%(i+1) : i;
            if (j!=i) memory[i]=memory[j];
            memory[j]=b;
        }
        digest(v.input,memory,c->bytes);
        v.ops=v.n*c->bytes;
        v.result=v.n*128*(108+3*16);
        v.instructions=5+4*v.n+8*v.ops;
    }
    if (!scale) v.instructions=0;
    return v;
}

static uint64_t verify(const Case *c, const Work *v, uint64_t result) {
    require(result == v->result, "Wrong kernel output");
    if (c->lanes) {
        for (unsigned j=0; j<8; j++) {
            require(state[j] == expected[j], "Wrong final register");
            uint64_t x=state[j];
            if (j<c->lanes && c->kind==PTR) x=(x-(uintptr_t)memory)/8;
            if (j<c->lanes && c->kind==IDX) x/=2;
            result=result*33+x;
        }
    }
    return result;
}

static uint64_t invoke(const Case *c, const Work *v) {
    return c->fn(v->args[0],v->args[1],v->args[2],v->args[3]);
}

static void sample(FILE *out, const Case *c, int block, int pos, unsigned scale) {
    int smoke = block==0;
    uintptr_t pc = (uintptr_t)c->fn, len = (uintptr_t)c->end - pc;
    require(!(pc & 63) && len && len < 600000, "Invalid code range");
    char code[65];
    digest(code,(const void *)pc,(unsigned)len);
    Work v = setup(c,scale,smoke);
    int before=ac();
    require(smoke || before, "AC power required");
    uint64_t a[2], b[2], pre_utc=utc(), pre=tick();
    if (!smoke) park();
    uint64_t cpu0=cpu();
    int start_core=core();
    uint64_t start_utc=utc(), start=tick();
    int counted=counts(a);
    uint64_t result=scale ? invoke(c,&v) : 0;
    counted = counted && counts(b) && b[0]>=a[0] && b[1]>=a[1];
    uint64_t end=tick(), end_utc=utc();
    int end_core=core();
    uint64_t cpu1=cpu();
    if (!smoke) park();
    uint64_t post=tick(), post_utc=utc();
    int after=ac();
    require(smoke || after, "AC disconnected");
    require(end>=start && cpu1>=cpu0 && (!scale || end>start), "Invalid time");
    uint64_t checksum = scale ? verify(c,&v,result) : 0;
    const char *phase=scale==2 ? "measure" : scale ? "half" : "empty";
    fprintf(out,"%d,%d,%s,%s,%s,%s,%u,%u,%"PRIu64",%"PRIu64",%"PRIu64",%"PRIu64",%s,%s,%"
            PRIxPTR",%"PRIuPTR",%"PRIxPTR",%d,%d,%d,%d",block,pos,phase,c->suite,c->id,c->name,
            c->lanes,c->bytes,v.n,v.ops,v.instructions,checksum,v.input,code,pc,len,(uintptr_t)memory,
            before,after,start_core,end_core);
    uint64_t t[]={pid,tid,num,den,pre,start,end,post,pre_utc,start_utc,end_utc,post_utc,cpu1-cpu0};
    for (unsigned j=0; j<LENGTH(t); j++) fprintf(out,",%"PRIu64,t[j]);
    if (counted) fprintf(out,",%"PRIu64",%"PRIu64"\n",b[0]-a[0],b[1]-a[1]);
    else fputs(",,\n",out);
    require(!fflush(out) && !ferror(out), "Could not write window");
}

int main(int argc, char **argv) {
    require(argc==4, "operators smoke|lookup|loads|spread|branch|front BLOCK NEW.csv");
    char *end;
    long block=strtol(argv[2],&end,10);
    int smoke=!strcmp(argv[1],"smoke");
    require(*argv[2] && !*end && (smoke ? block==0 : (block>=1 && block<=12)), "Wrong block number");
    const Case *list[LENGTH(cases)];
    int count=0;
    for (unsigned j=0; j<LENGTH(cases); j++)
        if (smoke || !strcmp(cases[j].suite,argv[1])) list[count++]=cases+j;
    require(count>0,"Unknown suite");
    clocks();
    void *raw=malloc(262144+16383);
    require(raw!=NULL,"Allocation failed");
    memory=(uint8_t *)(((uintptr_t)raw+16383) & ~(uintptr_t)16383);
#ifdef _WIN32
    FILE *out=NULL;
    require(!fopen_s(&out,argv[3],"wx"),"A new, writable output path is required");
#else
    FILE *out=fopen(argv[3],"wx");
    require(out!=NULL,"A new, writable output path is required");
#endif
    fputs("block,position,phase,suite,id,kernel,lanes,data_bytes,iterations,operations,model_instructions,"
          "checksum,input_sha256,code_sha256,pc,code_bytes,buffer,ac_before,ac_after,start_core,end_core,"
          "pid,kernel_tid,ns_num,ns_den,pre_tick,start_tick,end_tick,post_tick,pre_utc_ns,start_utc_ns,"
          "end_utc_ns,post_utc_ns,thread_cpu_ns,self_instructions,self_cycles\n",out);
    for (int j=0; j<count; j++) {
        Work warm=setup(list[j],1,1);
        verify(list[j],&warm,invoke(list[j],&warm));
    }
    for (unsigned phase=0; phase<=2; phase++) {
        for (int j=0; j<count; j++) {
            int pair=block ? ((int)block-1)/2 : 0;
            int index=(j+pair)%count;
            if (block && !(block%2)) index=(count-1-j+pair)%count;
            sample(out,list[index],(int)block,j,phase);
        }
    }
    require(!fclose(out), "Could not close result file");
    free(raw);
    return 0;
}
