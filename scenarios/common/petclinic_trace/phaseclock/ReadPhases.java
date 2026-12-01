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
    }
}
