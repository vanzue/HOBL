// Copyright (c) Microsoft. Licensed under the MIT license.
// Diagnostic fork only. The two read-only taps bracket the stock, non-retransformable JaCoCo transformer.
import java.lang.instrument.*;
import java.nio.file.*;
import java.security.*;
import java.util.*;
import java.util.concurrent.atomic.AtomicInteger;

public final class H1Watch {
    private static final class Entry {
        byte[] in, out;
        int index, duplicates;
        long time, tid;
        boolean app, main, source;
    }
    private static final class Tap implements ClassFileTransformer {
        final Map<String,Entry> wanted;
        final boolean after;
        final AtomicInteger sequence = new AtomicInteger();
        Tap(Map<String,Entry> wanted, boolean after) { this.wanted=wanted; this.after=after; }
        @Override public byte[] transform(ClassLoader loader, String name, Class<?> previous,
                                         ProtectionDomain domain, byte[] bytes) {
            if (previous!=null || name==null) return null;
            Entry e=wanted.get(name);
            if(e==null) return null;
            synchronized(e) {
                if (after) {
                    if(e.out!=null) e.duplicates++;
                    else e.out=bytes.clone();
                } else if (e.in!=null) e.duplicates++;
                else {
                    e.index=sequence.incrementAndGet();e.time=System.currentTimeMillis();
                    e.tid=Thread.currentThread().threadId();e.main="main".equals(Thread.currentThread().getName());
                    e.app=loader==ClassLoader.getSystemClassLoader();
                    e.source=domain!=null && domain.getCodeSource()!=null && domain.getCodeSource().getLocation()!=null;
                    e.in=bytes.clone();
                }
            }
            return null;
        }
    }
    public static void premain(String args, Instrumentation inst) throws Exception {
        String cmd=System.getProperty("sun.java.command", "");
        if (!cmd.contains("surefirebooter-") && !cmd.startsWith("org.apache.maven.surefire.booter.ForkedBooter ")) return;
        if(!inst.isRetransformClassesSupported()) throw new IllegalStateException("Missing post-transform observer support");
        Path dir=Path.of(args);
        Map<String,Entry> wanted=new LinkedHashMap<>();
        for(String line:Files.readAllLines(dir.resolve("s14.tsv"))) {
            String name=line.split("\t")[1].replace('.','/');
            if(wanted.put(name,new Entry())!=null) throw new IllegalStateException("Repeated S14 class");
        }
        if(wanted.size()!=1188) throw new IllegalStateException("Unexpected S14 size");
        Map<String,Entry> prefix=new LinkedHashMap<>();
        if(Files.isRegularFile(dir.resolve("prefix.tsv"))){
            for(String line:Files.readAllLines(dir.resolve("prefix.tsv"))){
                String name=line.split("\t")[1].replace('.','/');
                if(wanted.containsKey(name)||prefix.put(name,new Entry())!=null)throw new IllegalStateException("Overlapping prefix");
            }
            if(prefix.size()!=5495)throw new IllegalStateException("Wrong prefix count");
        }
        Tap before=new Tap(wanted,false),after=new Tap(wanted,true);
        Runtime.getRuntime().addShutdownHook(new Thread(()->{
            try {
                var hash=MessageDigest.getInstance("SHA-256");var hex=HexFormat.of();
                for(var group:List.of(wanted,prefix)){
                if(group.isEmpty())continue;
                var data=new ArrayList<String>();data.add("name\tinput\toutput\tbytes\torder\tutc_ms\ttid\tmain\tapp\tsource\tduplicates\tpid");
                for(var item:group.entrySet()) {
                    Entry e=item.getValue();
                    synchronized(e) {
                        data.add(String.join("\t",item.getKey().replace('/','.'),
                            e.in==null?"missing":hex.formatHex(hash.digest(e.in)),
                            e.out==null?"missing":hex.formatHex(hash.digest(e.out)),
                            ""+(e.out==null?0:e.out.length),""+e.index,""+e.time,""+e.tid,
                            ""+e.main,""+e.app,""+e.source,""+e.duplicates,""+ProcessHandle.current().pid()));
                    }
                }
                Files.write(dir.resolve(group==wanted?"observed.tsv":"prefix-observed.tsv"),data,StandardOpenOption.CREATE_NEW);
                }
            } catch(Exception ex) {ex.printStackTrace();}
        },"H1-evidence"));
        if(!prefix.isEmpty()){
            inst.addTransformer(new Tap(prefix,false),false);
            inst.addTransformer(new Tap(prefix,true),true);
        }
        inst.addTransformer(before,false);
        // The JVM invokes the retransformation-capable group after all incapable ones.
        // Neither tap initiates a retransform or changes any class.
        inst.addTransformer(after,true);
    }
}
