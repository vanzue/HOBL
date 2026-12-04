package hobl.phase;

import java.lang.management.ManagementFactory;
import java.lang.management.ThreadMXBean;
import java.lang.foreign.*;
import java.util.ArrayDeque;
import java.util.concurrent.atomic.AtomicBoolean;
import java.nio.file.Path;
import jdk.jfr.*;

public final class PhaseHook {
    @Name("hobl.Phase") @Label("PetClinic phase") @StackTrace(false)
    public static final class Span extends Event {
        public String operation, role, item;
        public long id, parent;
        @Timespan(Timespan.NANOSECONDS) public long threadCpu;
        public boolean failed;
    }

    @Name("hobl.ClockAnchor") @StackTrace(false)
    public static final class Anchor extends Event {
        public String role, boundary;
        public long pid, parentPid, epochMillis, monotonicNs, vmStartMillis, premainNs;
    }

    @Name("hobl.CodeMapClock") @StackTrace(false)
    public static final class MapClock extends Event {
        public long nativeNs, pid;
        public String boundary;
    }
    private static boolean mapped;
    private static native void startCodeMap(String path);
    private static native long mapNanos();
    public static void enableCodeMap(Path dir) {
        System.load(dir.resolve(System.mapLibraryName("hobl_jitmap")).toAbsolutePath().toString());
        startCodeMap(dir.resolve("jit-map.tsv").toAbsolutePath().toString());
        mapped = true;
        mapClock("ready");
    }
    public static String contextItem(Class<?> test, Class<?>[] config, String[] profiles) {
        var names = new java.util.StringJoiner(",");
        for (var c : config) names.add(c.getName());
        return test.getName() + "|classes=" + names + "|profiles=" + String.join(",", profiles);
    }
    private static void mapClock(String boundary) {
        var e = new MapClock();
        e.boundary = boundary; e.pid = ProcessHandle.current().pid();
        e.begin(); e.nativeNs = mapNanos(); e.end(); e.commit();
    }

    private static final ThreadMXBean cpu = ManagementFactory.getThreadMXBean();
    private static String role;
    private static long premainNs;
    private static final AtomicBoolean first = new AtomicBoolean(true);
    private static final class State {
        long sequence;
        boolean callerIdentified;
        final ArrayDeque<Span> stack = new ArrayDeque<>();
    }
    private static final ThreadLocal<State> states = ThreadLocal.withInitial(State::new);

    public static void init(String processRole) {
        role = processRole;
        premainNs = System.nanoTime();
        if (!cpu.isCurrentThreadCpuTimeSupported()) throw new IllegalStateException("Thread CPU unavailable");
        if (!cpu.isThreadCpuTimeEnabled()) cpu.setThreadCpuTimeEnabled(true);
        anchor("premain");
        Runtime.getRuntime().addShutdownHook(new Thread(() -> anchor("shutdown")));
    }
    private static void anchor(String boundary) {
        var e = new Anchor();
        e.role = role; e.boundary = boundary;
        var p = ProcessHandle.current();
        e.pid = p.pid(); e.parentPid = p.parent().map(ProcessHandle::pid).orElse(-1L); e.premainNs = premainNs;
        e.vmStartMillis = ManagementFactory.getRuntimeMXBean().getStartTime();
        e.epochMillis = System.currentTimeMillis(); e.monotonicNs = System.nanoTime();
        e.commit();
    }
    public static void enter(String op, String item) {
        if (first.get() && first.compareAndSet(true,false)) anchor("first-instrumented-entry");
        if (op.contains("::main(")) anchor(op);
        if (mapped && op.startsWith("org.hibernate.boot.internal.SessionFactoryBuilderImpl::build(")) mapClock("before-build");
        var s = states.get(); var e = new Span();
        e.role = role; e.operation = op; e.item = item; e.id = ++s.sequence;
        e.parent = s.stack.isEmpty() ? 0 : s.stack.peek().id;
        s.stack.push(e); e.threadCpu = cpu.getCurrentThreadCpuTime(); e.begin();
    }
    // Darwin's Instruments TID is not the task-local Mach port used by HotSpot.
    public static String macKernelTid() {
        return "mac_tid=" + kernelThreadId();
    }
    public static void identifyParentCaller() {
        var s = states.get();
        if (s.callerIdentified) return;
        var thread = Thread.currentThread();
        if (thread.isVirtual()) throw new IllegalStateException("Expected a Maven platform thread");
        var gate = Path.of(System.getenv("HOBL_PARENT_PMU_GATE"));
        try {
            java.nio.file.Files.createFile(gate.resolve("caller-" + ProcessHandle.current().pid() + "-"
                    + thread.threadId() + "-" + kernelThreadId()));
        } catch (java.io.IOException e) {
            throw new IllegalStateException("Cannot save Maven caller identity", e);
        }
        s.callerIdentified = true;
    }
    private static long kernelThreadId() {
        try (var arena = Arena.ofConfined()) {
            var linker = Linker.nativeLinker();
            var fn = linker.downcallHandle(linker.defaultLookup().find("pthread_threadid_np").orElseThrow(),
                FunctionDescriptor.of(ValueLayout.JAVA_INT, ValueLayout.ADDRESS, ValueLayout.ADDRESS));
            var id = arena.allocate(ValueLayout.JAVA_LONG);
            if ((int)fn.invokeExact(MemorySegment.NULL, id) != 0 || id.get(ValueLayout.JAVA_LONG, 0) <= 0)
                throw new IllegalStateException("Missing Darwin kernel thread ID");
            return id.get(ValueLayout.JAVA_LONG, 0);
        } catch (Throwable t) {
            throw new IllegalStateException("Cannot identify caller for Instruments", t);
        }
    }
    public static void leave(boolean failed) {
        var e = states.get().stack.pop(); e.end();
        e.threadCpu = cpu.getCurrentThreadCpuTime() - e.threadCpu;
        e.failed = failed; e.commit();
        if (mapped && e.operation.startsWith("org.hibernate.boot.internal.SessionFactoryBuilderImpl::build(")) mapClock("after-build");
    }
}
