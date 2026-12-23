// Copyright (c) Microsoft. Licensed under the MIT license.
// A shared, ordered subset of real pre-Hibernate transformations. No target is in this prefix.
import java.io.*;
import java.nio.file.*;
import java.security.*;
import java.util.*;
import java.util.zip.ZipFile;
import jdk.jfr.*;
import org.jacoco.agent.rt.internal_0d33b58.CoverageTransformer;

final class H1Prefix {
    static final int COUNT=5495;
    static final String RECIPE="d852c4b13103533e58b567a2776474ee3a03e5831de624c7e2f9dc2d4f378852";
    record Input(String name,byte[] bytes) {}
    final Input[] inputs=new Input[COUNT];
    final MessageDigest digest=MessageDigest.getInstance("SHA-256");
    final String expected;
    long start,end,size;
    int done;
    @Name("hobl.H1Prefix") @Enabled(true) @StackTrace(false) @Threshold("0 ns")
    static final class EventPrefix extends Event {public int classes;public long pid;}
    static void check(boolean ok,String reason){if(!ok)throw new IllegalStateException(reason);}
    static String hex(MessageDigest d){return HexFormat.of().formatHex(d.digest());}
    static void prepare(Path dir,Path repo,boolean observe)throws Exception{
        String recipe=Files.readString(dir.resolve("prefix.tsv")).replace("\r\n","\n");
        check(H1Replay.sha(recipe.getBytes(java.nio.charset.StandardCharsets.UTF_8)).equals(RECIPE),"Prefix recipe");
        var names=new HashSet<String>();
        for(String line:H1Replay.recipe(dir).lines().toList())names.add(line.split("\t")[1]);
        var seen=observe?Files.readAllLines(dir.resolve("prefix-observed.tsv")):List.<String>of();
        check(!observe||seen.size()==COUNT+1,"Missing prefix observations");
        var reference=new StringBuilder();var jars=new HashMap<String,ZipFile>();var tx=H1Replay.transformer();
        var digest=MessageDigest.getInstance("SHA-256");long total=0;int n=0;
        var bad=new ArrayList<String>();
        try(var out=new DataOutputStream(new BufferedOutputStream(Files.newOutputStream(dir.resolve("prefix.bin"),StandardOpenOption.CREATE_NEW)))){
            for(String line:recipe.lines().toList()){
                String[] f=line.split("\t");n++;
                check(f.length==8 && Integer.parseInt(f[0])==n && names.add(f[1]),"Duplicated or target class in prefix");
                if(!jars.containsKey(f[2])){
                    Path file=repo.resolve(f[2]);check(H1Replay.sha(Files.readAllBytes(file)).equals(f[3]),"Prefix archive: "+f[2]);
                    jars.put(f[2],new ZipFile(file.toFile()));
                }
                var jar=jars.get(f[2]);byte[] raw;
                try(var stream=jar.getInputStream(jar.getEntry(f[4]))){raw=stream.readAllBytes();}
                check(raw.length==Integer.parseInt(f[6])&&H1Replay.sha(raw).equals(f[5]),"Prefix entry: "+f[1]);
                String key=f[1].replace('.','/');
                var result=tx.transform(H1Replay.class.getClassLoader(),key,null,H1Replay.class.getProtectionDomain(),raw);
                check(result!=null&&!Arrays.equals(result,raw),"Prefix skipped: "+key);
                String row=String.join("\t",f[1],f[5],H1Replay.sha(result),Integer.toString(result.length));
                reference.append(row).append('\n');digest.update(result);
                if(observe){
                    var x=seen.get(n).split("\t");
                    if(x.length!=12 || !seen.get(n).startsWith(row+"\t") || !x[7].equals("true") || !x[8].equals("true") || !x[9].equals("true") || !x[10].equals("0"))bad.add(f[1]);
                }
                out.writeUTF(key);out.writeInt(raw.length);out.write(raw);total+=raw.length;
            }
        }finally{for(var jar:jars.values())jar.close();}
        check(n==COUNT && total==28540009 && jars.size()==88,"Prefix volume");
        Files.writeString(dir.resolve("prefix-reference.tsv"),reference,StandardOpenOption.CREATE_NEW);
        Files.write(dir.resolve("prefix-mismatches.txt"),bad,StandardOpenOption.CREATE_NEW);
        var hashes=List.of(H1Replay.sha(Files.readAllBytes(dir.resolve("prefix-reference.tsv"))),hex(digest),H1Replay.sha(Files.readAllBytes(dir.resolve("prefix.bin"))));
        Files.write(dir.resolve("prefix-actual.sha"),hashes,StandardOpenOption.CREATE_NEW);
        check(bad.isEmpty(),"Live prefix mismatches: "+bad.size());
        check(hashes.equals(Files.readAllLines(dir.resolve("prefix.sha"))),"Unexpected prefix reference");
    }
    H1Prefix(Path dir)throws Exception{
        var contract=Files.readAllLines(dir.resolve("prefix.sha"));expected=contract.get(1);
        byte[] bytes=Files.readAllBytes(dir.resolve("prefix.bin"));
        check(H1Replay.sha(bytes).equals(contract.get(2)),"Prefix data changed");
        try(var in=new DataInputStream(new ByteArrayInputStream(bytes))){
            for(int i=0;i<COUNT;i++)inputs[i]=new Input(in.readUTF(),H1Replay.bytes(in));
            check(in.read()==-1,"Extra prefix entries");
        }
    }
    void apply(CoverageTransformer tx,ClassLoader loader,ProtectionDomain domain,boolean trace)throws Exception{
        var event=trace?new EventPrefix():null;
        if(trace){event.classes=COUNT;event.pid=ProcessHandle.current().pid();check(event.isEnabled(),"Missing prefix event");event.begin();}
        start=System.nanoTime();
        for(Input i:inputs){
            byte[] result=tx.transform(loader,i.name,null,domain,i.bytes);
            check(result!=null,"Prefix filter changed");digest.update(result);size+=result.length;done++;
        }
        end=System.nanoTime();if(trace){event.end();event.commit();}
        check(done==COUNT && hex(digest).equals(expected),"Prefix output drift");
    }
    void receipt(Path out,boolean active,long target)throws IOException{
        check(active?(done==COUNT && end>start && end<target):(done==0 && size==0),"Prefix state mismatch");
        H1Replay.write(out.resolve("prefix-run.tsv"),"pid\tactive\tcount\toutput_bytes\toutput_sha\tstart_ns\tend_ns\ttarget_start_ns\n"+
            String.join("\t",""+ProcessHandle.current().pid(),""+active,""+done,""+size,active?expected:"-",""+start,""+end,""+target));
        java.lang.ref.Reference.reachabilityFence(inputs);
    }
}
