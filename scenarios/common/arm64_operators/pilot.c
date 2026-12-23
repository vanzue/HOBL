// One native thread. The only functions between the body markers are the
// optional counter reads and a frozen pilot.S/pilot.asm leaf. No Java or JIT.
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stddef.h>

static void check(int ok, const char *s) {
    if (!ok) { fprintf(stderr," ERROR - %s\n",s); exit(2); }
}
static uint64_t pid, tid, num, den;
#ifdef _WIN32
#define _WIN32_WINNT 0x0A00
#include <windows.h>
#include <bcrypt.h>
static void init(int smoke) {
    LARGE_INTEGER hz;
    check(QueryPerformanceFrequency(&hz),"QPC frequency");
    num=1000000000; den=hz.QuadPart; pid=GetCurrentProcessId(); tid=GetCurrentThreadId();
    if (!smoke) {
        check(GetActiveProcessorGroupCount()==1 && GetActiveProcessorCount(0)==20,"Expected 20 cores");
        check(SetThreadAffinityMask(GetCurrentThread(),(DWORD_PTR)1<<19)!=0,"Cannot pin CPU19");
    }
}
static uint64_t tick(void) { LARGE_INTEGER q; check(QueryPerformanceCounter(&q),"QPC"); return q.QuadPart; }
static uint64_t utc(void) {
    FILETIME t; GetSystemTimePreciseAsFileTime(&t);
    uint64_t f=((uint64_t)t.dwHighDateTime<<32)|t.dwLowDateTime;
    return (f-UINT64_C(116444736000000000))*100;
}
static int ac(void) { SYSTEM_POWER_STATUS p;return GetSystemPowerStatus(&p) && p.ACLineStatus==1; }
static int core(void) { return (int)GetCurrentProcessorNumber(); }
static void park(void) { Sleep(25); }
static void counts(uint64_t v[2]) { v[0]=v[1]=0; } // Use CSwitch extensions only.
#define LEAD 65536u
#else
#include <CoreFoundation/CoreFoundation.h>
#include <IOKit/ps/IOPowerSources.h>
#include <IOKit/ps/IOPSKeys.h>
#include <CommonCrypto/CommonDigest.h>
#include <dlfcn.h>
#include <mach/mach_time.h>
#include <pthread.h>
#include <pthread/qos.h>
#include <time.h>
#include <unistd.h>
static int (*read_self)(uint32_t,void *,size_t);
static void init(int smoke) {
    mach_timebase_info_data_t info;
    check(mach_timebase_info(&info)==KERN_SUCCESS && !pthread_threadid_np(NULL,&tid),"Mach clock/TID");
    num=info.numer;den=info.denom;pid=getpid();
    if(!smoke) {
        check(!pthread_set_qos_class_self_np(QOS_CLASS_USER_INTERACTIVE,0),"Cannot request QoS");
        read_self=(int (*)(uint32_t,void *,size_t))dlsym(RTLD_DEFAULT,"thread_selfcounts");
        check(read_self!=NULL,"Thread counter interface unavailable");
    }
}
static uint64_t tick(void) { return mach_absolute_time(); }
static uint64_t utc(void) { return clock_gettime_nsec_np(CLOCK_REALTIME); }
static int ac(void) {
    CFTypeRef info=IOPSCopyPowerSourcesInfo(); if (!info) return 0;
    CFStringRef type=IOPSGetProvidingPowerSourceType(info);
    int ok=type && CFEqual(type,CFSTR(kIOPSACPowerValue)); CFRelease(info);return ok;
}
static int core(void) { return -1; } // Resolve Mach residency offline, not from frequency.
static void park(void) { usleep(25000); }
static void counts(uint64_t v[2]) { check(!read_self(1,v,2*sizeof(*v)),"Thread counter read failed"); }
#define LEAD 6291456u
#endif
static void digest(char out[65],const void *p,unsigned n) {
    unsigned char hash[32];
#ifdef _WIN32
    check(BCryptHash(BCRYPT_SHA256_ALG_HANDLE,NULL,0,(PUCHAR)p,n,hash,32)==0,"SHA256");
#else
    check(CC_SHA256(p,n,hash)!=NULL,"SHA256");
#endif
    for(unsigned i=0;i<32;i++)snprintf(out+2*i,3,"%02x",hash[i]);
}

typedef void Kernel(uint64_t,uint64_t *,const void *);
#define CASES(X) \
 X(add1,1,1048579) X(add8,8,6291459) X(idx1,1,262147) X(idx8,8,2097155) \
 X(load_feedback,0,4194307) X(load_duplicate,0,4194307) X(load_bypass,0,4194307) \
 X(add2,2,0) X(add4,4,0) X(idx2,2,0) X(idx4,4,0)
#define DECL(fn,k,n) extern Kernel fn; extern const unsigned char fn##_end[];
CASES(DECL)
typedef struct { const char *name; Kernel *fn; const unsigned char *end; unsigned lanes,base; } Case;
#define ROW(fn,k,n) {#fn,fn,fn##_end,k,n},
static const Case cases[]={CASES(ROW)};
typedef struct { uint32_t encoded,tag_index,pad; uint16_t tag,pad2; } Node;
_Static_assert(sizeof(Node)==16 && offsetof(Node,tag)==12,"node layout");
static uint32_t order[1024],labels[256];
static void perm(uint32_t *p,unsigned n,uint32_t seed) {
    for(unsigned i=0;i<n;i++)p[i]=i;
    for(unsigned i=n-1;i;i--){
        seed^=seed<<13;seed^=seed>>17;seed^=seed<<5;
        unsigned j=seed%(i+1);uint32_t tmp=p[i];p[i]=p[j];p[j]=tmp;
    }
}
static void setup(const Case *c,void *memory,uint64_t n,uint64_t *s,uint64_t *want) {
    unsigned k=c->lanes;memset(memory,0,4096);memset(s,0,8*sizeof(*s));
    if(k) {
        perm(order,1024,1);
        uint32_t *table=memory;
        for(unsigned i=0;i<1024;i++)table[order[i]]=order[(i+k)%1024];
        for(unsigned i=0;i<8;i++)s[i]=want[i]=order[i];
        for(unsigned i=0;i<k;i++)want[i]=(c->name[0]=='a') ? s[i]+64*n/k : order[(64*n+i)%1024];
    } else {
        perm(order,256,1);perm(labels,256,18);Node *nodes=memory;
        for(unsigned i=0;i<256;i++){
            unsigned u=order[i];nodes[u].encoded=order[(i+1)%256]^(u&1);
            nodes[u].tag_index=labels[u];nodes[labels[u]].tag=(uint16_t)(u&1);
        }
        for(unsigned i=0;i<256;i++)check(nodes[nodes[i].tag_index].tag==(i&1),"label identity");
        s[0]=order[0];memcpy(want,s,8*sizeof(*s));want[0]=order[n%256];want[1]=128*(n/256);
        for(unsigned i=0;i<n%256;i++)want[1]+=order[i]&1;
    }
}
static void sample(FILE *out,void *memory,const Case *c,int block,int pos,unsigned scale) {
    int smoke=block==0;uintptr_t pc=(uintptr_t)c->fn,len=(uintptr_t)c->end-pc;
    check(!(pc&63) && len==(c->lanes?348:120),"Loaded kernel alignment/length");
    uint64_t n=smoke?521:(uint64_t)c->base*scale;
    uint64_t ops=c->lanes?64*n:n,model=n?(c->lanes?66*n+21:12*n+18):0;
    char code[65],input[65];uint64_t state[8],want[8],scratch[8];
    setup(c,memory,n,state,want);memcpy(scratch,state,sizeof(state));
    digest(code,(const void*)pc,(unsigned)len);digest(input,memory,4096);
    uint64_t a[2]={0},b[2]={0},first[2]={0},last[2]={0};
    int pre_ac=ac();check(smoke||pre_ac,"AC required");
    uint64_t pre_utc=utc(),pre=tick();
    if(!smoke)park();
    int c0=core();uint64_t start_utc=utc(),start=tick();
    if(!smoke){
        counts(first);
        // Fixed work inside each wake-to-park interval. Do not sleep between this and the body.
        uint64_t hot[8]={0};add1(LEAD,hot,NULL);
        c->fn(4096,scratch,memory);
    }
    uint64_t body_start=tick();if(!smoke)counts(a);
    if(n)c->fn(n,state,memory);
    if(!smoke)counts(b);
    uint64_t body_end=tick();if(!smoke)counts(last);
    uint64_t end=tick(),end_utc=utc();int c1=core();
    if(!smoke)park();
    uint64_t post=tick(),post_utc=utc();int post_ac=ac();check(smoke||post_ac,"AC disconnected");
#ifdef _WIN32
    check(smoke||(c0==19 && c1==19),"CPU19 affinity not observed");
#endif
    check(!memcmp(state,want,sizeof(state)),"Incorrect output vector");
    uint64_t checksum=0;for(unsigned i=0;i<8;i++)checksum=checksum*33+state[i];
    const char *phase=smoke?"smoke":scale==0?"empty":scale==1?"N":scale==2?"2N":"4N";
    fprintf(out,"%d,%d,%s,pilot,%s,%s,%u,%u,%"PRIu64",%"PRIu64",%"PRIu64",%"PRIu64",%s,%s,%"PRIxPTR",%"PRIuPTR",%"PRIxPTR",%d,%d,%d,%d",
            block,pos,phase,c->name,c->name,c->lanes,c->name[0]=='a'?0:4096,n,ops,model,checksum,input,code,pc,len,(uintptr_t)memory,pre_ac,post_ac,c0,c1);
    uint64_t times[]={pid,tid,num,den,pre,start,end,post,pre_utc,start_utc,end_utc,post_utc,body_start,body_end,smoke?0:LEAD};
    for(unsigned i=0;i<sizeof(times)/sizeof(times[0]);i++)fprintf(out,",%"PRIu64,times[i]);
    if(!smoke && last[0]>first[0] && last[1]>first[1]) {
        check(b[0]>=a[0] && b[1]>=a[1],"Nonmonotone self count");
        fprintf(out,",%"PRIu64",%"PRIu64",%"PRIu64",%"PRIu64"\n",last[0]-first[0],last[1]-first[1],b[0]-a[0],b[1]-a[1]);
    } else fputs(",,,,\n",out);
    check(!fflush(out)&&!ferror(out),"Cannot persist window");
}
// Mac ADD qualification. Keep both functions and all three sizes in one
// continuous burst. Nothing between samples allocates, sleeps or logs.
#if defined(__APPLE__) || defined(TEST_ADD_BURST)
typedef struct {
    const Case *op;
    uint64_t state[8],want[8],n,begin,end,before[2],after[2];
    unsigned scale;
    char code[65],input[65];
} Mark;
static void burst(FILE *out,void *memory,int block,int rep) {
    const unsigned scales[]={0,1,2,4};
    int reverse=(rep+block-1)%2,full=(rep==4);
    Mark points[8]={0};
    for(int i=0;i<8;i++) {
        Mark *m=points+i;
        int pos=reverse?7-i:i;
        const Case *c=&cases[pos/4];
        uintptr_t pc=(uintptr_t)c->fn,len=(uintptr_t)c->end-pc;
        check(!(pc&63) && len==348,"ADD assembly alignment/length");
        m->op=c;m->scale=scales[pos%4];
        m->n=m->scale*(full?c->base:(c->lanes==1?65539u:393219u));
        setup(c,memory,m->n,m->state,m->want);
        digest(m->code,(const void*)pc,(unsigned)len);digest(m->input,memory,4096);
    }
    int pre_ac=ac();check(pre_ac,"AC required");
    uint64_t pre_utc=utc(),pre=tick(),first[2],last[2],hot[8]={0};
    park();
    uint64_t start_utc=utc(),start=tick();counts(first);
    add1(LEAD,hot,NULL);add8(786435,hot,NULL);
    for(int i=0;i<8;i++) {
        Mark *m=points+i;
        m->begin=tick();counts(m->before);
        if(m->n)m->op->fn(m->n,m->state,NULL);
        counts(m->after);m->end=tick();
    }
    counts(last);uint64_t end=tick(),end_utc=utc();
    park();
    uint64_t post=tick(),post_utc=utc();int post_ac=ac();check(post_ac,"AC disconnected");
    check(last[0]>first[0] && last[1]>first[1],"Missing burst counters");
    for(int i=0;i<8;i++) {
        Mark *m=points+i;
        check(!memcmp(m->state,m->want,sizeof(m->state)),"ADD output mismatch");
        check(m->before[0]<=m->after[0] && m->before[1]<=m->after[1],"Counter regression");
        uint64_t sum=0;for(unsigned j=0;j<8;j++)sum=sum*33+m->state[j];
        unsigned scale=m->scale;
        const char *phase=scale==0?"empty":scale==1?"N":scale==2?"2N":"4N";
        fprintf(out,"%d,%d,%s,burst,%s,%s,%u,0,%"PRIu64",%"PRIu64",%"PRIu64",%"PRIu64",%s,%s,%"PRIxPTR",348,%"PRIxPTR",%d,%d,-1,-1",
                block,rep*8+i,phase,m->op->name,m->op->name,m->op->lanes,m->n,64*m->n,m->n?66*m->n+21:0,
                sum,m->input,m->code,(uintptr_t)m->op->fn,(uintptr_t)memory,pre_ac,post_ac);
        uint64_t times[]={pid,tid,num,den,pre,start,end,post,pre_utc,start_utc,end_utc,post_utc,m->begin,m->end,LEAD,
                          last[0]-first[0],last[1]-first[1],m->after[0]-m->before[0],m->after[1]-m->before[1]};
        for(unsigned j=0;j<sizeof(times)/sizeof(times[0]);j++)fprintf(out,",%"PRIu64,times[j]);
        fputc('\n',out);
    }
    check(!fflush(out)&&!ferror(out),"Cannot persist burst");
}
#endif
int main(int argc,char **argv) {
    check(argc==4,"operators smoke|pilot|burst 0|1|2 NEW.csv");
    int smoke=!strcmp(argv[1],"smoke"),continuous=0;
#if defined(__APPLE__) || defined(TEST_ADD_BURST)
    continuous=!strcmp(argv[1],"burst");
#endif
    check((smoke&&!strcmp(argv[2],"0"))||((continuous||!strcmp(argv[1],"pilot"))&&(!strcmp(argv[2],"1")||!strcmp(argv[2],"2"))),"Wrong mode");
    int block=argv[2][0]-'0';init(smoke);
    void *raw=malloc(4096+16383);check(raw!=NULL,"Allocation");
    void *mem=(void*)(((uintptr_t)raw+16383)&~(uintptr_t)16383);
    FILE *out=NULL;
#ifdef _WIN32
    check(!fopen_s(&out,argv[3],"wx"),"Need new CSV");
#else
    out=fopen(argv[3],"wx");check(out!=NULL,"Need new CSV");
#endif
    fputs("block,position,phase,suite,id,kernel,lanes,data_bytes,iterations,operations,model_instructions,checksum,input_sha256,code_sha256,pc,code_bytes,buffer,ac_before,ac_after,start_core,end_core,pid,kernel_tid,ns_num,ns_den,pre_tick,start_tick,end_tick,post_tick,pre_utc_ns,start_utc_ns,end_utc_ns,post_utc_ns,body_start,body_end,lead_iterations,self_instructions,self_cycles,body_instructions,body_cycles\n",out);
    if(smoke){for(int i=0;i<11;i++)sample(out,mem,cases+i,0,i,1);}
#if defined(__APPLE__) || defined(TEST_ADD_BURST)
    else if(continuous){for(int i=0;i<5;i++)burst(out,mem,block,i);}
#endif
    else {
        const unsigned scales[]={0,1,2,4};
        for(int pos=0;pos<7;pos++)for(int phase=0;phase<4;phase++)
            sample(out,mem,cases+(block==1?pos:6-pos),block,pos,scales[block==1?phase:3-phase]);
    }
    check(!fclose(out),"Output close");free(raw);return 0;
}
