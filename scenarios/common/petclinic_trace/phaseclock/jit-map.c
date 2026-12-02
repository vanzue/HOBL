/* Copyright (c) Microsoft. Licensed under the MIT license. */
#include <jni.h>
#include <jvmti.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#ifdef _WIN32
#include <windows.h>
#else
#include <time.h>
#include <unistd.h>
#endif

static FILE *output;
static jrawMonitorID lock;
static unsigned long pid;
static int failed;

JNIEXPORT jlong JNICALL Java_hobl_phase_PhaseHook_mapNanos(JNIEnv *env, jclass cls) {
#ifdef _WIN32
    LARGE_INTEGER t, f;
    QueryPerformanceCounter(&t);
    QueryPerformanceFrequency(&f);
    return t.QuadPart / f.QuadPart * 1000000000 + t.QuadPart % f.QuadPart * 1000000000 / f.QuadPart;
#else
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (jlong)t.tv_sec * 1000000000 + t.tv_nsec;
#endif
}

static void record(jvmtiEnv *j, const char *event, const void *address, jint size, jmethodID method,
                   const char *owner, const char *name, const char *sig) {
    (*j)->RawMonitorEnter(j, lock);
    if (output && fprintf(output, "%lld\t%lu\t%s\t%llx\t%d\t%llx\t%s%s%s\n",
            (long long)Java_hobl_phase_PhaseHook_mapNanos(NULL, NULL), pid, event,
            (unsigned long long)(uintptr_t)address, size, (unsigned long long)(uintptr_t)method,
            owner, name, sig) < 0) failed = 1;
    (*j)->RawMonitorExit(j, lock);
}

static void JNICALL load(jvmtiEnv *j, jmethodID m, jint size, const void *addr,
                         jint count, const jvmtiAddrLocationMap *map, const void *inline_info) {
    jclass cls = NULL;
    char *owner = NULL, *name = NULL, *sig = NULL;
    if ((*j)->GetMethodDeclaringClass(j,m,&cls) == JVMTI_ERROR_NONE &&
            (*j)->GetClassSignature(j,cls,&owner,NULL) == JVMTI_ERROR_NONE &&
            (*j)->GetMethodName(j,m,&name,&sig,NULL) == JVMTI_ERROR_NONE)
        record(j,"load",addr,size,m,owner,name,sig);
    else
        record(j,"unknown",addr,size,m,"","","");
    if (owner) (*j)->Deallocate(j,(unsigned char *)owner);
    if (name) (*j)->Deallocate(j,(unsigned char *)name);
    if (sig) (*j)->Deallocate(j,(unsigned char *)sig);
}

static void JNICALL unload(jvmtiEnv *j, jmethodID m, const void *addr) {
    record(j,"unload",addr,0,m,"","","");
}

static void JNICALL dynamic(jvmtiEnv *j, const char *name, const void *addr, jint size) {
    record(j,"stub",addr,size,NULL,"",name ? name : "", "");
}

static void JNICALL finish(jvmtiEnv *j, JNIEnv *env) {
    (*j)->RawMonitorEnter(j,lock);
    if (output) {
        record(j,failed ? "error" : "end",NULL,0,NULL,"","","");
        fclose(output);
        output = NULL;
    }
    (*j)->RawMonitorExit(j,lock);
}

JNIEXPORT void JNICALL Java_hobl_phase_PhaseHook_startCodeMap(JNIEnv *env, jclass cls, jstring path) {
    JavaVM *vm = NULL;
    jvmtiEnv *j = NULL;
    jvmtiCapabilities caps = {0};
    jvmtiEventCallbacks callbacks = {0};
    const jvmtiEvent events[] = {JVMTI_EVENT_VM_DEATH, JVMTI_EVENT_COMPILED_METHOD_LOAD,
                                 JVMTI_EVENT_COMPILED_METHOD_UNLOAD, JVMTI_EVENT_DYNAMIC_CODE_GENERATED};
    if ((*env)->GetJavaVM(env,&vm) != JNI_OK ||
            (*vm)->GetEnv(vm,(void **)&j,JVMTI_VERSION_1_2) != JNI_OK) goto error;
    caps.can_generate_compiled_method_load_events = 1;
    if ((*j)->AddCapabilities(j,&caps) || (*j)->CreateRawMonitor(j,"hobl-code-map",&lock)) goto error;
#ifdef _WIN32
    const jchar *p = (*env)->GetStringChars(env,path,NULL);
    if (!p) return;
    /* JNI strings are not required to be NUL-terminated. */
    jsize n = (*env)->GetStringLength(env,path);
    WCHAR *w = (WCHAR *)HeapAlloc(GetProcessHeap(),HEAP_ZERO_MEMORY,(n+1)*sizeof(WCHAR));
    if (w) {
        memcpy(w,p,n*sizeof(WCHAR)); output = _wfopen(w,L"wbx");
        HeapFree(GetProcessHeap(),0,w);
    }
    (*env)->ReleaseStringChars(env,path,p);
    pid = GetCurrentProcessId();
#else
    const char *p = (*env)->GetStringUTFChars(env,path,NULL);
    if (!p) return;
    output = fopen(p,"wbx");
    (*env)->ReleaseStringUTFChars(env,path,p);
    pid = (unsigned long)getpid();
#endif
    if (!output) goto error;
    setvbuf(output,NULL,_IOFBF,1024*1024);
    fputs("native_ns\tpid\tevent\taddress_hex\tsize\tmethod_id_hex\tsymbol\n",output);
    callbacks.CompiledMethodLoad = load; callbacks.CompiledMethodUnload = unload;
    callbacks.DynamicCodeGenerated = dynamic; callbacks.VMDeath = finish;
    if ((*j)->SetEventCallbacks(j,&callbacks,sizeof(callbacks))) goto error;
    for (unsigned i=0; i<sizeof(events)/sizeof(*events); ++i)
        if ((*j)->SetEventNotificationMode(j,JVMTI_ENABLE,events[i],NULL)) goto error;
    /* premain runs after some code has been generated. Snapshot that live code as well. */
    if ((*j)->GenerateEvents(j,JVMTI_EVENT_COMPILED_METHOD_LOAD) ||
            (*j)->GenerateEvents(j,JVMTI_EVENT_DYNAMIC_CODE_GENERATED)) goto error;
    return;
error:
    (*env)->ThrowNew(env,(*env)->FindClass(env,"java/lang/IllegalStateException"),
                     "Cannot establish timestamped Surefire JVMTI code map");
}
