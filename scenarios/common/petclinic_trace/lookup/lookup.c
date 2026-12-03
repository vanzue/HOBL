// Copyright (c) Microsoft. Licensed under the MIT license.
#include <jni.h>
#include <stdint.h>
#ifdef _WIN32
#include <windows.h>
static int64_t tick(void) { LARGE_INTEGER v; QueryPerformanceCounter(&v); return v.QuadPart; }
static int64_t utc(void) {
    FILETIME t; GetSystemTimePreciseAsFileTime(&t);
    return (((int64_t)t.dwHighDateTime << 32 | t.dwLowDateTime) - INT64_C(116444736000000000)) * 100;
}
static int64_t cpu(void) {
    FILETIME c,e,k,u;
    if (!GetThreadTimes(GetCurrentThread(), &c,&e,&k,&u)) return -1;
    return ((((int64_t)k.dwHighDateTime + u.dwHighDateTime) << 32) + k.dwLowDateTime + (int64_t)u.dwLowDateTime)*100;
}
static void park(void) { Sleep(25); }
#else
#include <dlfcn.h>
#include <mach/mach_time.h>
#include <pthread.h>
#include <time.h>
#include <unistd.h>
static int64_t tick(void) { return mach_absolute_time(); }
static int64_t utc(void) { return clock_gettime_nsec_np(CLOCK_REALTIME); }
static int64_t cpu(void) {
    struct timespec v;
    return clock_gettime(CLOCK_THREAD_CPUTIME_ID,&v) ? -1 : (int64_t)v.tv_sec*1000000000+v.tv_nsec;
}
static void park(void) { usleep(25000); }
#endif

struct query { uint32_t table, length, key, sig, owner, name_at, sig_at, expected; };
extern int64_t lookup_ref(const uint32_t *, const struct query *, int, int);
extern const char lookup_ref_end[];
JNIEXPORT jlong JNICALL Java_Lookup_kernelAddress(JNIEnv *e, jclass type) { return (jlong)(uintptr_t)&lookup_ref; }
static void fail(JNIEnv *e, const char *why) {
    if (!(*e)->ExceptionCheck(e)) (*e)->ThrowNew(e,(*e)->FindClass(e,"java/lang/IllegalStateException"),why);
}
JNIEXPORT jbyteArray JNICALL Java_Lookup_kernel(JNIEnv *e, jclass type) {
    uintptr_t begin=(uintptr_t)&lookup_ref, end=(uintptr_t)lookup_ref_end;
    if (begin%64 || end<=begin || end-begin>1024) { fail(e,"Invalid loaded ARM64 reference"); return NULL; }
    jbyteArray r=(*e)->NewByteArray(e,(jsize)(end-begin));
    if (r) (*e)->SetByteArrayRegion(e,r,0,(jsize)(end-begin),(const jbyte*)begin);
    return r;
}
JNIEXPORT jlongArray JNICALL Java_Lookup_block(JNIEnv *e, jclass type, jboolean jni, jobjectArray classes,
        jobject arena, jobject queries, jobject strings, jint passes) {
    const uint32_t *a=(*e)->GetDirectBufferAddress(e,arena);
    const struct query *q=(*e)->GetDirectBufferAddress(e,queries);
    const char *s=(*e)->GetDirectBufferAddress(e,strings);
    enum { N=16 };
    if (!a || !q || !s || sizeof(*q)!=32 || (*e)->GetArrayLength(e,classes)!=4 ||
        (*e)->GetDirectBufferCapacity(e,queries)!=N*sizeof(*q) || passes<0) {
        fail(e,"Invalid query manifest"); return NULL;
    }
    jclass owners[4];
    jclass object=(*e)->FindClass(e,"java/lang/Object");
    jmethodID ids[N];
    for (int c=0;c<4;c++) owners[c]=(*e)->GetObjectArrayElement(e,classes,c);
    for (int i=0;i<N;i++) {
        if (q[i].owner>=4 || lookup_ref(a,q+i,1,1)!=q[i].expected) { fail(e,"Wrong class-local reference result"); return NULL; }
        jclass defining=q[i].expected ? owners[q[i].owner] : object;
        ids[i]=(*e)->GetMethodID(e,defining,s+q[i].name_at,s+q[i].sig_at);
        if (!ids[i] || (*e)->GetMethodID(e,owners[q[i].owner],s+q[i].name_at,s+q[i].sig_at)!=ids[i]) {
            fail(e,"Wrong resolved Hibernate/Object method"); return NULL;
        }
    }
    jlong v[15]={0};
    v[13]=v[14]=-1;
#ifdef _WIN32
    LARGE_INTEGER hz;
    if (!QueryPerformanceFrequency(&hz)) { fail(e,"No QPC"); return NULL; }
    v[0]=GetCurrentThreadId(); v[1]=1000000000; v[2]=hz.QuadPart;
#else
    uint64_t tid; mach_timebase_info_data_t tb;
    if (pthread_threadid_np(NULL,&tid) || mach_timebase_info(&tb)!=KERN_SUCCESS) { fail(e,"No Mach TID/timebase"); return NULL; }
    v[0]=tid; v[1]=tb.numer; v[2]=tb.denom;
    // Darwin resource_private.h: THSC_CPI=1, struct thsc_cpi { instructions, cycles }.
    int (*selfcounts)(uint32_t,void*,size_t)=(int(*)(uint32_t,void*,size_t))dlsym(RTLD_DEFAULT,"thread_selfcounts");
    uint64_t before[2],after[2];
#endif
    // Blocking on both sides permits whole switch intervals to enclose a known number of requests.
    v[3]=utc(); v[4]=tick(); park();
    int64_t c0=cpu();
    v[5]=utc(); v[6]=tick();
#ifndef _WIN32
    int counted=selfcounts && selfcounts(1,before,sizeof(before))==0;
#endif
    if (jni) {
        for (int p=0;p<passes;p++) for (int i=0;i<N;i++) {
            if ((*e)->GetMethodID(e,owners[q[i].owner],s+q[i].name_at,s+q[i].sig_at)!=ids[i]) {
                fail(e,"Method ID changed in measured block"); return NULL;
            }
        }
        v[12]=(int64_t)N*passes;
    } else if (passes) v[12]=lookup_ref(a,q,N,passes);
#ifndef _WIN32
    if (counted && !selfcounts(1,after,sizeof(after)) && after[0]>=before[0] && after[1]>=before[1] &&
        (!passes || (after[0]>before[0] && after[1]>before[1]))) {
        v[13]=after[0]-before[0]; v[14]=after[1]-before[1];
    }
#endif
    v[7]=tick(); v[8]=utc();
    int64_t c1=cpu(); park(); v[9]=tick(); v[10]=utc(); v[11]=c1-c0;
    if (c0<0 || c1<c0 || v[7]<v[6]) { fail(e,"Invalid thread clock"); return NULL; }
    jlongArray result=(*e)->NewLongArray(e,15);
    if (result) (*e)->SetLongArrayRegion(e,result,0,15,v);
    return result;
}
