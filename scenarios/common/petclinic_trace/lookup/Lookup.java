// Copyright (c) Microsoft. Licensed under the MIT license.
import com.sun.management.HotSpotDiagnosticMXBean;
import java.io.*;
import java.lang.classfile.ClassFile;
import java.lang.management.ManagementFactory;
import java.lang.reflect.AccessFlag;
import java.nio.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.security.*;
import java.util.*;

public final class Lookup {
    static final String[] OWNERS = {"org.hibernate.internal.SessionFactoryImpl",
            "org.hibernate.metamodel.model.domain.internal.MappingMetamodelImpl",
            "org.hibernate.persister.entity.AbstractEntityPersister","org.hibernate.query.sqm.internal.SqmCriteriaNodeBuilder"};
    static final String[] SHAPES = {"hit","miss","overload"};
    static final String AGENT = "org.jacoco.agent-0.8.13-runtime.jar";
    static native byte[] kernel();
    static native long kernelAddress();
    static native long[] block(boolean jni,Class<?>[] cs,ByteBuffer arena,ByteBuffer qs,ByteBuffer ss,int passes);
    static void need(boolean b,String why) { if (!b) throw new IllegalStateException(why); }
    static String hash(byte[] b) throws Exception { return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(b)); }
    static void create(Path p,String text) throws IOException { Files.writeString(p,text,StandardOpenOption.CREATE_NEW); }
    static void prepare(Path src,Path repo,Path out,Path agent) throws Exception {
        need(agent.getFileName().toString().equals(AGENT) && hash(Files.readAllBytes(agent)).equals(
                "47e700ccb0fdb9e27c5241353f8161938f4e53c3561dd35e063c5fe88dc3349b"),"Unexpected JaCoCo agent");
        var cp=new ArrayList<>(List.of(out.resolve("classes").toString()));
        for (String line:Files.readAllLines(src.resolve("jars.tsv"))) {
            var f=line.split("\t"); var jar=repo.resolve(f[0]).toRealPath();
            need(hash(Files.readAllBytes(jar)).equals(f[1]),"Mismatched cache: "+jar); cp.add(jar.toString());
        }
        for (int i=0;i<9;i++) {
            Path dir=Files.createDirectory(out.resolve("fork-"+i));
            var opts=List.of("--enable-native-access=ALL-UNNAMED","-javaagent:"+agent+"=destfile="+dir.resolve("coverage.exec"),
                    "-cp",String.join(File.pathSeparator,cp),"Lookup","fork",out.toString(),""+i);
            StringBuilder buf=new StringBuilder();
            for (String v:opts) buf.append('"').append(v.replace("\\","\\\\").replace("\"","\\\"")).append("\"\n");
            create(dir.resolve("java.args"),buf.toString());
        }
    }
    record M(String name,String sig,int ni,int si,boolean eligible) {}
    record Q(int owner,int table,int len,int key,int signature,String name,String sig,int expected) {}
    static ByteBuffer alloc(int size) {
        var b=ByteBuffer.allocateDirect(size+32768).alignedSlice(16384);
        return b.limit(size).slice().order(ByteOrder.LITTLE_ENDIAN);
    }
    static byte[] bytes(ByteBuffer b) { byte[] v=new byte[b.capacity()]; b.duplicate().clear().get(v); return v; }
    static int cstr(ByteArrayOutputStream s,String v) {
        need(v.chars().allMatch(c->c>0 && c<128),"Non-ASCII fixture"); int n=s.size();
        s.writeBytes(v.getBytes(StandardCharsets.US_ASCII)); s.write(0); return n;
    }
    static int id(Map<String,Integer> ids,String s) { return ids.computeIfAbsent(s,k->ids.size()+1); }
    static void fork(Path out,int index) throws Exception {
        var opts=ManagementFactory.getRuntimeMXBean().getInputArguments();
        var flags=ManagementFactory.getPlatformMXBean(HotSpotDiagnosticMXBean.class);
        need(opts.stream().filter(s->s.startsWith("-javaagent:")).count()==1 && opts.stream().anyMatch(s->s.contains(AGENT+"=destfile="))
                && flags.getVMOption("TieredCompilation").getValue().equals("true")
                && flags.getVMOption("TieredStopAtLevel").getValue().equals("4"),"Wrong agents or JIT settings");
        Path dir=out.resolve("fork-"+index), lib=out.resolve(System.mapLibraryName("lookup"));
        System.load(lib.toRealPath().toString());
        var classes=new Class<?>[4]; var words=new ArrayList<Integer>(); var ids=new LinkedHashMap<String,Integer>();
        var sets=new ArrayList<List<Q>>(); for(String unused:SHAPES) sets.add(new ArrayList<>());
        for (int c=0;c<4;c++) {
            var cls=classes[c]=Class.forName(OWNERS[c]); var methods=new ArrayList<M>();
            need(cls.getSuperclass()==Object.class,"Wrong receiver superclass");
            try(var in=cls.getResourceAsStream("/"+OWNERS[c].replace('.','/')+".class")) {
                for(var m:ClassFile.of().parse(in.readAllBytes()).methods()) {
                    String n=m.methodName().stringValue(),s=m.methodType().stringValue(); id(ids,n);id(ids,s);
                    methods.add(new M(n,s,m.methodName().index(),m.methodType().index(),
                            !n.startsWith("<") && m.flags().has(AccessFlag.PUBLIC) && !m.flags().has(AccessFlag.STATIC)));
                }
            }
            int cp=words.size();
            for(int i=0;i<=methods.stream().mapToInt(m->Math.max(m.ni,m.si)).max().orElseThrow();i++) words.add(0);
            var addrs=new HashMap<M,Integer>(); var groups=new TreeMap<String,List<M>>();
            for(var m:methods) {
                words.set(cp+m.ni,id(ids,m.name));words.set(cp+m.si,id(ids,m.sig));
                int cm=words.size();words.add(cp);words.add(m.ni);words.add(m.si);
                addrs.put(m,words.size());words.add(cm);groups.computeIfAbsent(m.name,k->new ArrayList<>()).add(m);
            }
            methods.sort(Comparator.comparingInt((M m)->ids.get(m.name)).thenComparing(M::sig));
            int table=words.size();for(var m:methods)words.add(addrs.get(m));
            var hits=groups.values().stream().filter(g->g.size()==1 && g.get(0).eligible).limit(4).map(List::getFirst).toList();
            var ovs=groups.values().stream().map(g->g.stream().filter(M::eligible).sorted(Comparator.comparing(M::sig)).toList())
                    .filter(g->g.size()>=2).limit(2).flatMap(g->g.stream().limit(2)).toList();
            var miss=List.of("getClass","notify","notifyAll","wait").stream()
                    .map(n->new M(n,n.equals("getClass")?"()Ljava/lang/Class;":"()V",-1,-1,false)).toList();
            var choices=List.of(hits,miss,ovs);
            for (int k=0;k<3;k++) {
                need(choices.get(k).size()==4,"Incomplete shape for "+cls);
                for(var m:choices.get(k)) {
                    int slot=methods.indexOf(m)+1;
                    need(k==1 ? slot==0 && !groups.containsKey(m.name) : slot>0,"Invalid declared lookup shape");
                    sets.get(k).add(new Q(c,table,methods.size(),id(ids,m.name),id(ids,m.sig),m.name,m.sig,slot));
                }
            }
        }
        var arena=alloc(words.size()*4);for(int v:words) arena.putInt(v);
        var queries=new ByteBuffer[3];var strings=new ByteBuffer[3];var sums=new long[3];
        var keys=new StringBuilder("shape\towner\tname\tsignature\texpected_slot_plus_one\n");
        var layout=new ByteArrayOutputStream();layout.writeBytes(bytes(arena));
        for(int k=0;k<3;k++) {
            var entries=sets.get(k); Collections.shuffle(entries,new Random(0x484f424c));
            var text=new ByteArrayOutputStream();var q=queries[k]=alloc(16*32);
            for(var e:entries) {
                q.putInt(e.table).putInt(e.len).putInt(e.key).putInt(e.signature).putInt(e.owner)
                        .putInt(cstr(text,e.name)).putInt(cstr(text,e.sig)).putInt(e.expected);
                sums[k]+=e.expected;
                keys.append(SHAPES[k]+"\t"+OWNERS[e.owner]+"\t"+e.name+"\t"+e.sig+"\t"+e.expected+"\n");
            }
            strings[k]=alloc(text.size());strings[k].put(text.toByteArray());
            layout.writeBytes(bytes(q));layout.writeBytes(text.toByteArray());
        }
        create(dir.resolve("keys.tsv"),keys.toString());
        var img=Path.of(System.getProperty("java.home")).resolve(File.separatorChar=='\\'?"bin/server/jvm.dll":"lib/server/libjvm.dylib");
        String keysHash=hash(keys.toString().getBytes(StandardCharsets.UTF_8)),layoutHash=hash(layout.toByteArray()),kernelHash=hash(kernel());
        need(keysHash.equals("f037288fb62225237f0e75e8705f84390f7cdd35a5104b8ba36c81cea729746d") &&
                layoutHash.equals("1ddb12c39fa97fac3c443dda1849dbcac5a365efdd29d556438e6bd844a65def") &&
                kernelHash.equals("129d404911eb0a6d145a5bf2eb7dafdec5be99a23cba3b129bf6f9f08a163273"),"Different fixture or live reference code");
        create(dir.resolve("vm-arguments.txt"),String.join("\n",opts)+"\nTieredCompilation=true\nTieredStopAtLevel=4\n");
        create(dir.resolve("identity.tsv"),"fork\tpid\tjdk\tjvm_sha256\tkeys_sha256\tlayout_sha256\tkernel_sha256\tkernel_start\tkernel_bytes\n"+
                index+"\t"+ProcessHandle.current().pid()+"\t"+Runtime.version()+"\t"+hash(Files.readAllBytes(img))+"\t"+
                keysHash+"\t"+layoutHash+"\t"+kernelHash+"\t"+Long.toHexString(kernelAddress())+"\t"+kernel().length+"\n");
        int passes=Integer.parseInt(Files.readString(out.resolve("passes.txt")).strip());
        need(passes>0 && passes<=1048576,"Unbounded lookup count");
        try(var log=Files.newBufferedWriter(dir.resolve("blocks.tsv"),StandardOpenOption.CREATE_NEW)) {
            log.write("phase\tarm\tshape\trequests\tkernel_tid\tns_num\tns_den\tpre_utc_ns\tpre_tick\tstart_utc_ns\tstart_tick\tend_tick\tend_utc_ns\tpost_tick\tpost_utc_ns\tthread_cpu_ns\tresult\tself_instructions\tself_cycles\n");
            for(String phase:List.of("warmup","empty","half","measure")) for(int j=0;j<6;j++) {
                int ord=((index%2==0?j:5-j)+index/2)%6, k=ord/2;
                boolean jni=ord%2==0;
                if(phase.equals("half") && jni)continue;
                int n=phase.equals("empty")?0:phase.equals("warmup")?64:phase.equals("half")?passes/2:passes;
                var v=block(jni,classes,arena,queries[k],strings[k],n);
                need(v[12]==n*(jni?16L:sums[k]),"Incorrect result at "+phase+"/"+SHAPES[k]);
                log.write(phase+"\t"+(jni?"jni":"ref")+"\t"+SHAPES[k]+"\t"+16L*n);
                for(long value:v) log.write("\t"+value);
                log.newLine();log.flush();
            }
        }
    }
    public static void main(String[] args) throws Exception {
        need(System.getProperty("java.runtime.version").equals("25.0.5.0.2+1-LTS") &&
                System.getProperty("java.vendor").equals("Microsoft") && System.getProperty("os.arch").equals("aarch64"),
                "Use the pinned Microsoft ARM64 JDK");
        if(args[0].equals("prepare") && args.length==5) prepare(Path.of(args[1]),Path.of(args[2]),Path.of(args[3]),Path.of(args[4]));
        else if(args[0].equals("fork") && args.length==3) fork(Path.of(args[1]),Integer.parseInt(args[2]));
        else throw new IllegalArgumentException("Expected prepare SRC REPO OUTPUT AGENT or fork OUTPUT INDEX");
    }
}
