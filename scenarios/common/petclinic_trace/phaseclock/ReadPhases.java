import java.nio.file.*;
import java.util.*;
import jdk.jfr.consumer.*;

class ReadPhases {
    public static void main(String[] args) throws Exception {
        Set<String> seen = new HashSet<>();
        boolean anchor = false;
        System.out.println("role\tpid\tjava_tid\tos_tid\tid\tparent\toperation\tstart_utc\twall_ns\tthread_cpu_ns\tfailed\titem");
        long pid = -1;
        var source = Path.of(args[0]);
        try (var f = new RecordingFile(source)) {
            while (f.hasMoreEvents()) {
                var e = f.readEvent(); String type = e.getEventType().getName();
                if (type.equals("hobl.ClockAnchor")) {
                    if (!args[1].equals(e.getString("role"))) throw new IllegalStateException("wrong JVM");
                    anchor |= e.getString("boundary").equals("first-instrumented-entry");
                    pid = e.getLong("pid");
                }
            }
        }
        if (!anchor) throw new IllegalStateException("Missing first-entry clock anchor");
        long namedIO = 0;
        try (var f = new RecordingFile(source);
             var io = Files.newBufferedWriter(source.resolveSibling(args[1] + "-file-io.tsv"))) {
            io.write("role\tpid\tos_tid\tevent\tstart_utc\twall_ns\tbytes\tpath\n");
            while (f.hasMoreEvents()) {
                var e = f.readEvent();
                var name = e.getEventType().getName();
                if (name.equals("jdk.FileRead") || name.equals("jdk.FileWrite")) {
                    var path = e.getString("path");
                    if (path != null && !path.isBlank()) {
                        io.write(String.join("\t", args[1], Long.toString(pid), Long.toString(e.getThread().getOSThreadId()),
                            name, e.getStartTime().toString(), Long.toString(e.getDuration().toNanos()),
                            Long.toString(e.getLong(name.equals("jdk.FileRead") ? "bytesRead" : "bytesWritten")),
                            path.replace('\t',' ').replace('\n',' ').replace('\r',' ')) + "\n");
                        namedIO++;
                    }
                    continue;
                }
                if (!name.equals("hobl.Phase")) continue;
                var op = e.getString("operation"); var t = e.getThread();
                if (!args[1].equals(e.getString("role")) || e.getLong("threadCpu") < 0)
                    throw new IllegalStateException("Invalid span");
                seen.add(op.substring(0, op.indexOf('(')));
                System.out.printf("%s\t%d\t%d\t%d\t%d\t%d\t%s\t%s\t%d\t%d\t%b\t%s%n", args[1], pid,
                    t.getJavaThreadId(), t.getOSThreadId(), e.getLong("id"), e.getLong("parent"),
                    op, e.getStartTime(), e.getDuration().toNanos(), e.getLong("threadCpu"), e.getBoolean("failed"),
                    e.getString("item").replace('\t',' ').replace('\n',' ').replace('\r',' '));
            }
            if (namedIO == 0) throw new IllegalStateException("Missing named JVM file I/O for " + args[1]);
        }
        String[] required = switch (args[1]) {
            case "package" -> new String[]{"JavaCompiler::enterTrees","JavaCompiler::attribute","TypeEnter::complete",
                "ClassFinder::fillIn","JavacFileManager::list","AbstractCompilerMojo::execute"};
            case "test" -> new String[]{"ForkStarter::fork","DefaultBuildPluginManager::executeMojo"};
            case "fork" -> new String[]{"EngineDiscoveryOrchestrator::discover","TestMethodTestDescriptor::invokeTestMethod",
                "LocalContainerEntityManagerFactoryBean::afterPropertiesSet","ConfigurationClassParser::parse",
                "AbstractAutowireCapableBeanFactory::doCreateBean"};
            default -> throw new IllegalArgumentException(args[1]);
        };
        for (String name : required) if (seen.stream().noneMatch(n -> n.endsWith("." + name)))
            throw new IllegalStateException("Missing measured method: " + name);
        if (args.length >= 3 && Set.of("--hibernate", "--windows-pmu").contains(args[2])) {
            boolean attribution = args.length == 4 && args[3].equals("--attribution");
            exportHibernate(source, pid, attribution);
            if (args[2].equals("--windows-pmu")) exportWindowsClock(source, pid);
            if (attribution) exportMapClock(source, pid);
        }
    }

    static void exportMapClock(Path source, long pid) throws Exception {
        var clocks = new ArrayList<RecordedEvent>();
        var flags = new HashMap<String, String>();
        try (var f = new RecordingFile(source)) {
            while (f.hasMoreEvents()) {
                var e = f.readEvent();
                switch (e.getEventType().getName()) {
                    case "hobl.CodeMapClock" -> clocks.add(e);
                    case "jdk.BooleanFlag", "jdk.LongFlag" -> {
                        if ("Default".equals(e.getString("origin")))
                            flags.put(e.getString("name"), String.valueOf((Object)e.getValue("value")));
                    }
                }
            }
        }
        clocks.sort(Comparator.comparing(RecordedEvent::getStartTime));
        if (!clocks.stream().map(e -> e.getString("boundary")).toList().equals(
                List.of("ready", "before-build", "after-build", "before-build", "after-build"))
                || !"true".equals(flags.get("TieredCompilation")) || !"4".equals(flags.get("TieredStopAtLevel")))
            throw new IllegalStateException("Expected two mapped builds in a default-tiered fork");
        boolean load = false, end = false;
        try (var map = Files.newBufferedReader(source.resolveSibling("jit-map.tsv"))) {
            if (!"native_ns\tpid\tevent\taddress_hex\tsize\tmethod_id_hex\tsymbol".equals(map.readLine()))
                throw new IllegalStateException("Unexpected code map header");
            for (String line; (line = map.readLine()) != null;) {
                var r = line.split("\t", 7);
                if (r.length != 7 || Long.parseLong(r[1]) != pid || end || r[2].equals("error"))
                    throw new IllegalStateException("Invalid or mixed-PID code map");
                load |= r[2].equals("load");
                end = r[2].equals("end");
            }
        }
        if (!load || !end) throw new IllegalStateException("No compiled method loads or missing clean fork end");
        try (var out = Files.newBufferedWriter(source.resolveSibling("jit-clock.tsv"))) {
            out.write("pid\tos_tid\tboundary\tnative_ns\tbefore_utc\tafter_utc\n");
            for (var e : clocks) {
                if (e.getLong("pid") != pid) throw new IllegalStateException("Mixed code map PIDs");
                out.write(pid+"\t"+e.getThread().getOSThreadId()+"\t"+e.getString("boundary")+"\t"+
                        e.getLong("nativeNs")+"\t"+e.getStartTime()+"\t"+e.getEndTime()+"\n");
            }
        }
    }

    static void exportWindowsClock(Path source, long pid) throws Exception {
        var offsets = new LongSummaryStatistics();
        var flags = new HashMap<String, String>();
        var windows = new ArrayList<long[]>();
        boolean surefire = false;
        try (var f = new RecordingFile(source)) {
            while (f.hasMoreEvents()) {
                var e = f.readEvent();
                switch (e.getEventType().getName()) {
                    case "jdk.JVMInformation" -> surefire |= e.getLong("pid") == pid
                        && e.getString("javaArguments").contains("surefirebooter-");
                    case "jdk.BooleanFlag", "jdk.LongFlag" -> {
                        if ("Default".equals(e.getString("origin")))
                            flags.put(e.getString("name"), String.valueOf((Object)e.getValue("value")));
                    }
                    case "hobl.ClockAnchor" -> {
                        if (e.getLong("pid") != pid) throw new IllegalStateException("Mixed clock anchors");
                        offsets.accept(e.getLong("monotonicNs") / 100 - e.getLong("startTime"));
                    }
                    case "hobl.Phase" -> {
                        if ("fork".equals(e.getString("role")) && e.getString("operation")
                                .startsWith("org.hibernate.boot.internal.SessionFactoryBuilderImpl::build()"))
                            windows.add(new long[]{e.getLong("id"), e.getThread().getOSThreadId(),
                                e.getLong("startTime"), e.getLong("duration")});
                    }
                }
            }
        }
        if (!surefire || offsets.getCount() < 2 || !"true".equals(flags.get("TieredCompilation"))
                || !"4".equals(flags.get("TieredStopAtLevel")))
            throw new IllegalStateException("Expected a default-tiered Surefire fork with clock anchors");
        try (var out = Files.newBufferedWriter(source.resolveSibling("hibernate-qpc.tsv"))) {
            out.write("span_id\tos_tid\tstart_ticks\tduration_ticks\tmin_offset\tmax_offset\n");
            for (var w : windows)
                out.write(w[0]+"\t"+w[1]+"\t"+w[2]+"\t"+w[3]+"\t"+offsets.getMin()+"\t"+offsets.getMax()+"\n");
        }
    }

    record Window(long id, long tid, java.time.Instant start, java.time.Instant end, long cpu) {}

    static void exportHibernate(Path source, long pid, boolean attribution) throws Exception {
        var windows = new ArrayList<Window>();
        try (var f = new RecordingFile(source)) {
            while (f.hasMoreEvents()) {
                var e = f.readEvent();
                if (e.getEventType().getName().equals("hobl.Phase") && e.getString("role").equals("fork")
                    && e.getString("operation").startsWith("org.hibernate.boot.internal.SessionFactoryBuilderImpl::build()")) {
                    if (e.getBoolean("failed")) throw new IllegalStateException("Hibernate build failed");
                    windows.add(new Window(e.getLong("id"), e.getThread().getOSThreadId(), e.getStartTime(),
                        e.getEndTime(), e.getLong("threadCpu")));
                }
            }
        }
        if (windows.isEmpty()) throw new IllegalStateException("No Hibernate build window in fork recording");
        windows.sort(Comparator.comparing(Window::start));
        try (var out = Files.newBufferedWriter(source.resolveSibling("hibernate-windows.tsv"));
             var samples = Files.newBufferedWriter(source.resolveSibling("hibernate-samples.tsv"));
             var loads = attribution ? Files.newBufferedWriter(source.resolveSibling("hibernate-classloads.tsv")) : null;
             var jit = Files.newBufferedWriter(source.resolveSibling("fork-jit.tsv"));
             var f = new RecordingFile(source)) {
            out.write("pid\tos_tid\tspan_id\tstart_utc\tend_utc\twall_ns\tthread_cpu_ns\n");
            for (var w : windows)
                out.write(String.join("\t", ""+pid, ""+w.tid, ""+w.id, ""+w.start, ""+w.end,
                    ""+java.time.Duration.between(w.start,w.end).toNanos(), ""+w.cpu) + "\n");
            samples.write("os_tid\tspan_id\tutc\tevent\tstack_leaf_first\n");
            if (loads != null) loads.write("pid\tos_tid\tspan_id\tstart_utc\tend_utc\tloaded_class\n");
            boolean sawClassLoad = false;
            jit.write("start_utc\tend_utc\tevent\tcompile_id\tmethod\tlevel\tosr\tsucceeded\treason\n");
            while (f.hasMoreEvents()) {
                var e = f.readEvent();
                String type = e.getEventType().getName();
                if (type.equals("jdk.Compilation") || type.equals("jdk.Deoptimization")) {
                    var m = (RecordedMethod)e.getValue("method");
                    boolean compile = type.equals("jdk.Compilation");
                    jit.write(String.join("\t", ""+e.getStartTime(), ""+e.getEndTime(), type, ""+e.getInt("compileId"),
                        methodName(m), compile ? ""+e.getShort("compileLevel") : "",
                        compile ? ""+e.getBoolean("isOsr") : "", compile ? ""+e.getBoolean("succeded") : "",
                        compile ? "" : e.getString("reason")) + "\n");
                } else if (loads != null && type.equals("jdk.ClassLoad") && e.getThread() != null) {
                    sawClassLoad = true;
                    for (var w : windows) {
                        if (e.getThread().getOSThreadId() != w.tid || !e.getStartTime().isBefore(w.end)
                            || (e.getStartTime().isBefore(w.start) && !e.getEndTime().isAfter(w.start))) continue;
                        loads.write(pid+"\t"+w.tid+"\t"+w.id+"\t"+e.getStartTime()+"\t"+e.getEndTime()+"\t"+
                            e.getClass("loadedClass").getName()+"\n");
                    }
                } else if (type.equals("jdk.ExecutionSample") || type.equals("jdk.NativeMethodSample")) {
                    var thread = e.getThread("sampledThread");
                    if (thread == null) continue;
                    for (var w : windows) {
                        if (thread.getOSThreadId() != w.tid || e.getStartTime().isBefore(w.start)
                            || !e.getStartTime().isBefore(w.end)) continue;
                        var stack = new StringJoiner(" | ");
                        if (e.getStackTrace() != null) for (var frame : e.getStackTrace().getFrames())
                            stack.add(frame.getType() + ":" + methodName(frame.getMethod()));
                        samples.write(w.tid + "\t" + w.id + "\t" + e.getStartTime() + "\t" + type + "\t" + stack + "\n");
                    }
                }
            }
            if (loads != null && !sawClassLoad) throw new IllegalStateException("Missing fork class-load evidence");
        }
    }

    static String methodName(RecordedMethod m) {
        return m == null ? "<unknown>" : m.getType().getName() + "::" + m.getName() + m.getDescriptor();
    }
}
