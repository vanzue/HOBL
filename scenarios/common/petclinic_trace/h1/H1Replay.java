// Copyright (c) Microsoft. Licensed under the MIT license.
// H1: byte processing only. The output classes are never defined or executed.
import java.io.*;
import java.lang.foreign.*;
import java.lang.invoke.MethodHandle;
import java.lang.management.ManagementFactory;
import java.nio.file.*;
import java.security.*;
import java.time.Instant;
import java.util.*;
import java.util.zip.Inflater;
import jdk.jfr.*;
import org.jacoco.agent.rt.internal_0d33b58.CoverageTransformer;
import org.jacoco.agent.rt.internal_0d33b58.core.runtime.AgentOptions;
import org.jacoco.agent.rt.internal_0d33b58.core.runtime.InjectedClassRuntime;

public class H1Replay {
    static final String AGENT="org/jacoco/org.jacoco.agent/0.8.16/org.jacoco.agent-0.8.16-runtime.jar";
    static final String AGENT_SHA="37ae2f374ad77e85c59c6e5b46565226c3ac3cb460ac19de0bcb844ac2f43e33";
    static final String RECIPE_SHA="6f309045e98ff1b8f4cadb75f4865ced5a260d7978e048895f81859202be8e22";
    static final int COUNT=1188;
    record Item(String name,byte[] compressed,byte[] plain,byte[] expected) {}
    static void require(boolean ok,String reason){if(!ok)throw new IllegalStateException(reason);}
    static String sha(byte[] bytes) throws Exception {return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes));}
    static void write(Path p,String s)throws IOException{Files.writeString(p,s+"\n",StandardOpenOption.CREATE_NEW);}
    static String recipe(Path dir)throws Exception{
        String text=Files.readString(dir.resolve("s14.tsv")).replace("\r\n","\n");
        require(sha(text.getBytes(java.nio.charset.StandardCharsets.UTF_8)).equals(RECIPE_SHA),"S14 manifest changed");return text;
    }
    static CoverageTransformer transformer() {
        // Same shipped runtime accessor as stock PreMain on JDK 25. No startup/coverage execution in the replay.
        return new CoverageTransformer(new InjectedClassRuntime(Object.class,"$JaCoCo"),new AgentOptions(),
                error->{throw new IllegalStateException(error);});
    }
    static byte[] inflate(Inflater z,byte[] compressed,int size) throws Exception {
        byte[] out=new byte[size];z.reset();z.setInput(compressed);
        int used=z.inflate(out);
        require(used==size && z.finished() && z.getRemaining()==0,"Invalid raw DEFLATE entry");return out;
    }
    static void prepare(Path dir,Path repo,boolean observe)throws Exception {
        require(sha(Files.readAllBytes(repo.resolve(AGENT))).equals(AGENT_SHA),"Wrong agent JAR");
        var source=recipe(dir).lines().toList();require(source.size()==COUNT,"Wrong count");
        List<String> actual=observe?Files.readAllLines(dir.resolve("observed.tsv")):List.of();
        require(!observe||actual.size()==COUNT+1,"Missing fork records");
        var ref=new StringBuilder();var bad=new ArrayList<String>();var archives=new HashMap<String,byte[]>();
        var transform=transformer();var z=new Inflater(true);int total=0;
        try(var data=new DataOutputStream(new BufferedOutputStream(Files.newOutputStream(dir.resolve("state.bin"),StandardOpenOption.CREATE_NEW)))) {
            for(int i=0;i<COUNT;i++){
                var f=source.get(i).split("\t");require(f.length==10 && Integer.parseInt(f[0])==i+1,"Input order");
                if(!archives.containsKey(f[2])){
                    byte[] jar=Files.readAllBytes(repo.resolve(f[2]));require(sha(jar).equals(f[3]),"Wrong JAR "+f[2]);archives.put(f[2],jar);
                }
                int start=Integer.parseInt(f[4]);byte[] packed=Arrays.copyOfRange(archives.get(f[2]),start,start+Integer.parseInt(f[5]));
                byte[] raw=inflate(z,packed,Integer.parseInt(f[7]));
                require(sha(packed).equals(f[6])&&sha(raw).equals(f[8]),"Wrong entry "+f[1]);total+=raw.length;
                String name=f[1].replace('.','/');byte[] result=transform.transform(H1Replay.class.getClassLoader(),name,null,H1Replay.class.getProtectionDomain(),raw);
                require(result!=null && !Arrays.equals(result,raw),"Skipped class "+name);
                String hash=sha(result);
                ref.append(f[1]).append('\t').append(f[8]).append('\t').append(hash).append('\t').append(result.length).append('\n');
                if(observe){
                    var obs=actual.get(i+1).split("\t");
                    if(obs.length!=12||!obs[0].equals(f[1])||!obs[1].equals(f[8])||!obs[2].equals(hash)||!obs[3].equals(""+result.length)
                        ||!obs[8].equals("true")||!obs[9].equals("true")||!obs[10].equals("0"))bad.add(f[1]);
                }
                data.writeUTF(name);for(byte[] a:new byte[][]{packed,raw,result}){data.writeInt(a.length);data.write(a);}
            }
        } finally {z.end();}
        Files.writeString(dir.resolve("reference.tsv"),ref,StandardOpenOption.CREATE_NEW);
        Files.write(dir.resolve("mismatches.txt"),bad,StandardOpenOption.CREATE_NEW);
        require(bad.isEmpty(),"Observer mismatch count="+bad.size());
        require(total==8608544 && archives.size()==7,"S14 volume mismatch");
        String contract=sha(ref.toString().getBytes(java.nio.charset.StandardCharsets.UTF_8));
        require(contract.equals(Files.readString(dir.resolve("expected.sha")).trim()),"Unexpected reference hash: "+contract);
        write(dir.resolve("state.sha"),sha(Files.readAllBytes(dir.resolve("state.bin"))));
        System.out.println("H1 REFERENCE OK count="+COUNT+" observer="+observe+" contract="+contract);
    }
    static byte[] bytes(DataInputStream in)throws IOException{
        int length=in.readInt();require(length>0 && length<4_000_000,"Invalid array");byte[] b=new byte[length];in.readFully(b);return b;
    }
    static Item[] load(Path dir)throws Exception{
        byte[] file=Files.readAllBytes(dir.resolve("state.bin"));require(sha(file).equals(Files.readString(dir.resolve("state.sha")).trim()),"State drift");
        Item[] data=new Item[COUNT];try(var in=new DataInputStream(new ByteArrayInputStream(file))){
            for(int i=0;i<COUNT;i++)data[i]=new Item(in.readUTF(),bytes(in),bytes(in),bytes(in));
            require(in.read()==-1,"Extra input");
        }return data;
    }
    @Name("hobl.H1Batch") @Enabled(true) @StackTrace(false) @Threshold("0 ns")
    public static class Batch extends Event {public String arm; public int classes; public long pid;}
    static final class Counters {
        private final MethodHandle fn;private final MemorySegment buf;
        Counters(){var linker=Linker.nativeLinker();fn=linker.downcallHandle(linker.defaultLookup().find("thread_selfcounts").orElseThrow(),
            FunctionDescriptor.of(ValueLayout.JAVA_INT,ValueLayout.JAVA_INT,ValueLayout.ADDRESS,ValueLayout.JAVA_LONG));
            buf=Arena.global().allocate(16,8);}
        void read(long[] dest)throws Throwable{
            if ((int)fn.invokeExact(1,buf,16L)!=0)throw new IllegalStateException("Cannot read thread counts");
            dest[0]=buf.get(ValueLayout.JAVA_LONG,0);dest[1]=buf.get(ValueLayout.JAVA_LONG,8);
        }
    }
    // On Windows Instant.now() can repeat an entire 17-point burst. Use the precise
    // UTC API only for state diagnostics, not for the monotonic interval or scores.
    static final class PreciseUtc {
        final MethodHandle fn;
        final MemorySegment value=Arena.global().allocate(8,8);
        PreciseUtc(){
            var lib=Path.of(System.getenv("SystemRoot"),"System32","kernel32.dll");
            var sym=SymbolLookup.libraryLookup(lib,Arena.global()).find("GetSystemTimePreciseAsFileTime").orElseThrow();
            fn=Linker.nativeLinker().downcallHandle(sym,FunctionDescriptor.ofVoid(ValueLayout.ADDRESS));
        }
        long read()throws Throwable{
            fn.invokeExact(value);return (value.get(ValueLayout.JAVA_LONG,0)-116444736000000000L)*100L;
        }
    }
    static long utc(){Instant now=Instant.now();return now.getEpochSecond()*1_000_000_000L+now.getNano();}
    // Bracket wall time with the same monotonic clock as the loop. Only sample
    // outside both guard sleeps. Offline: QPC/ETL on Windows, XRRun/UTC on Mac.
    static void anchors(long[] sample,PreciseUtc precise)throws Throwable {
        for (int i=0;i<sample.length;i+=3) {
            sample[i]=System.nanoTime();
            sample[i+1]=precise==null?utc():precise.read();
            sample[i+2]=System.nanoTime();
        }
    }
    static void writeAnchors(Path out,long[] first,long[] last)throws IOException {
        var lines=new StringBuilder("side\tleft_ns\tutc_ns\tright_ns");
        for(long[] s:new long[][]{first,last})for(int i=0;i<s.length;i+=3)
            lines.append('\n').append(s==first?"before":"after").append('\t').append(s[i])
                 .append('\t').append(s[i+1]).append('\t').append(s[i+2]);
        write(out.resolve("clock.tsv"),lines.toString());
    }
    static void run(Path dir,Path out,String arm,boolean trace)throws Throwable{
        boolean state=Files.isRegularFile(dir.resolve("prefix.tsv"));
        var allowed=state?Set.of("B","D","P","T","Dp","Tp","smoke"):Set.of("A","B","C","D","Dp","smoke");
        require(allowed.contains(arm),"Unexpected arm");
        boolean prior=arm.equals("P")||arm.startsWith("T");
        boolean smoke=arm.equals("smoke"),zip=state||smoke||arm.equals("B")||arm.startsWith("D"),live=smoke||arm.equals("C")||arm.startsWith("D")||arm.startsWith("T");
        var inputs=load(dir);var transform=transformer();var z=new Inflater(true);
        ClassLoader loader=H1Replay.class.getClassLoader();ProtectionDomain domain=H1Replay.class.getProtectionDomain();
        int from=smoke?525:0,limit=smoke?549:COUNT;
        byte[][] plain=new byte[COUNT][],result=new byte[COUNT][];
        var mx=ManagementFactory.getThreadMXBean();require(mx.isCurrentThreadCpuTimeSupported()&&mx.isThreadCpuTimeEnabled(),"CPU clock unavailable");
        var mac=trace&&System.getProperty("os.name").startsWith("Mac")?new Counters():null;
        long[] before=new long[2],after=new long[2];
        long[] first=new long[3*17],last=new long[3*17];
        var precise=state&&trace&&System.getProperty("os.name").startsWith("Windows")?new PreciseUtc():null;
        var event=trace?new Batch():null;long pid=ProcessHandle.current().pid();
        if(trace){event.arm=arm;event.classes=limit-from;event.pid=pid;require(event.isEnabled(),"JFR batch event disabled");}
        // Link/initialize measurement helpers, never the workload, before the first guard.
        // Prime the JFR sleep commit as well as the native counter call site.
        for(int i=0;i<64;i++) {
            if(mac!=null)mac.read(before);
            if(precise!=null)precise.read();
            require(mx.getCurrentThreadCpuTime()>=0,"CPU clock failed");
            if(trace){event.begin();event.end();}
        }
        H1Prefix prefix=state?new H1Prefix(dir):null;
        if(trace){Thread.sleep(2);Thread.sleep(2);}
        if(prior)prefix.apply(transform,loader,domain,trace);
        if(trace)anchors(first,precise);
        long pre=System.nanoTime();if(trace||state)Thread.sleep(35);
        long start=System.nanoTime();if(trace)event.begin();
        long cpu=mx.getCurrentThreadCpuTime();if(mac!=null)mac.read(before);
        long t0=System.nanoTime();
        for(int i=from;i<limit;i++){
            Item item=inputs[i];
            plain[i]=zip?inflate(z,item.compressed,item.plain.length):item.plain.clone();
            result[i]=live?transform.transform(loader,item.name,null,domain,plain[i]):item.expected.clone();
        }
        long t1=System.nanoTime();
        if(mac!=null)mac.read(after);cpu=mx.getCurrentThreadCpuTime()-cpu;
        if(trace)event.end();long end=System.nanoTime();
        if(trace)Thread.sleep(35);long post=System.nanoTime();
        long wall=t1-t0;
        if(trace){anchors(last,precise);event.commit();writeAnchors(out,first,last);}
        z.end();
        if(state)prefix.receipt(out,prior,t0);
        require(pre<=start && start<=t0 && t0<t1 && t1<=end && end<=post,"Clock order");
        var hash=MessageDigest.getInstance("SHA-256");int n=0,bytes=0;
        for(int i=from;i<limit;i++){
            require(Arrays.equals(inputs[i].plain,plain[i])&&Arrays.equals(inputs[i].expected,result[i]),"Output mismatch: "+i);
            n+=plain[i].length;bytes+=result[i].length;hash.update(result[i]);
        }
        require(wall>0 && cpu>=0 && (smoke?n==92374:n==8608544),"Work validation");
        String receipt="arm\ttrace\tpid\tjava_tid\tcount\tbytes\toutput_bytes\toutput_sha\twall_ns\tcpu_ns\tmono_pre_ns\tmono_start_ns\tloop_start_ns\tloop_end_ns\tmono_end_ns\tmono_post_ns\tself_i\tself_c\truntime\tvendor\tarch\n"+
            String.join("\t",arm,""+trace,""+pid,""+Thread.currentThread().threadId(),""+(limit-from),""+n,""+bytes,HexFormat.of().formatHex(hash.digest()),
                ""+wall,""+cpu,""+pre,""+start,""+t0,""+t1,""+end,""+post,mac==null?"":""+(after[0]-before[0]),mac==null?"":""+(after[1]-before[1]),
                System.getProperty("java.runtime.version"),System.getProperty("java.vendor"),System.getProperty("os.arch"));
        write(out.resolve("batch.tsv"),receipt);System.out.println("H1 VERIFIED "+arm+" classes="+(limit-from));
    }
    public static void main(String[] args)throws Throwable{
        Path dir=Path.of(args[1]);
        if(args[0].equals("prepare")){
            prepare(dir,Path.of(args[2]),Boolean.parseBoolean(args[3]));
            if(Files.isRegularFile(dir.resolve("prefix.tsv")))H1Prefix.prepare(dir,Path.of(args[2]),Boolean.parseBoolean(args[3]));
        }
        else if(args[0].equals("run"))run(dir,Path.of(args[2]),args[3],Boolean.parseBoolean(args[4]));
        else throw new IllegalArgumentException("Unexpected command");
    }
}
