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
        try (var arena = Arena.ofConfined()) {
            var linker = Linker.nativeLinker();
            var fn = linker.downcallHandle(linker.defaultLookup().find("pthread_threadid_np").orElseThrow(),
                FunctionDescriptor.of(ValueLayout.JAVA_INT, ValueLayout.ADDRESS, ValueLayout.ADDRESS));
            var id = arena.allocate(ValueLayout.JAVA_LONG);
            if ((int)fn.invokeExact(MemorySegment.NULL, id) != 0 || id.get(ValueLayout.JAVA_LONG, 0) <= 0)
                throw new IllegalStateException("Missing Darwin kernel thread ID");
            return "mac_tid=" + id.get(ValueLayout.JAVA_LONG, 0);
        } catch (Throwable t) {
            throw new IllegalStateException("Cannot identify Hibernate caller for Instruments", t);
        }
    }
    private static int evictOtherThreads(int pid, int mainTid, long otherMask, java.util.Set<Integer> evicted) {
        int count = 0;
        try (var arena = Arena.ofConfined()) {
            var linker = Linker.nativeLinker();
            var k32 = SymbolLookup.libraryLookup("kernel32.dll", arena);
            var snapFn = linker.downcallHandle(k32.find("CreateToolhelp32Snapshot").orElseThrow(),
                FunctionDescriptor.of(ValueLayout.ADDRESS, ValueLayout.JAVA_INT, ValueLayout.JAVA_INT));
            var firstFn = linker.downcallHandle(k32.find("Thread32First").orElseThrow(),
                FunctionDescriptor.of(ValueLayout.JAVA_INT, ValueLayout.ADDRESS, ValueLayout.ADDRESS));
            var nextFn = linker.downcallHandle(k32.find("Thread32Next").orElseThrow(),
                FunctionDescriptor.of(ValueLayout.JAVA_INT, ValueLayout.ADDRESS, ValueLayout.ADDRESS));
            var openFn = linker.downcallHandle(k32.find("OpenThread").orElseThrow(),
                FunctionDescriptor.of(ValueLayout.ADDRESS, ValueLayout.JAVA_INT, ValueLayout.JAVA_INT, ValueLayout.JAVA_INT));
            var setAff = linker.downcallHandle(k32.find("SetThreadAffinityMask").orElseThrow(),
                FunctionDescriptor.of(ValueLayout.JAVA_LONG, ValueLayout.ADDRESS, ValueLayout.JAVA_LONG));
            var closeFn = linker.downcallHandle(k32.find("CloseHandle").orElseThrow(),
                FunctionDescriptor.of(ValueLayout.JAVA_INT, ValueLayout.ADDRESS));
            MemorySegment snap = (MemorySegment) snapFn.invokeExact(0x00000004, 0);
            if (snap.address() == -1L || snap.address() == 0L) return 0;
            try {
                MemorySegment entry = arena.allocate(28);
                entry.set(ValueLayout.JAVA_INT, 0, 28);
                int ok = (int) firstFn.invokeExact(snap, entry);
                while (ok != 0) {
                    int tid = entry.get(ValueLayout.JAVA_INT, 8);
                    int ownerPid = entry.get(ValueLayout.JAVA_INT, 12);
                    if (ownerPid == pid && tid != mainTid && !evicted.contains(tid)) {
                        MemorySegment h = (MemorySegment) openFn.invokeExact(0x0060, 0, tid);
                        if (h.address() != 0L) {
                            try {
                                long prev = (long) setAff.invokeExact(h, otherMask);
                                if (prev != 0L) {
                                    evicted.add(tid);
                                    count++;
                                }
                            } finally {
                                int ignored = (int) closeFn.invokeExact(h);
                            }
                        }
                    }
                    entry.set(ValueLayout.JAVA_INT, 0, 28);
                    ok = (int) nextFn.invokeExact(snap, entry);
                }
            } finally {
                int ignored = (int) closeFn.invokeExact(snap);
            }
        } catch (Throwable ignored) {
        }
        return count;
    }

    // Pin the current OS thread (Maven/javac calling thread) to one logical core on Windows,
    // and optionally evict all other threads of this JVM off that core for exclusive residency.
    public static void pinWindowsCore(int core, boolean exclusive, Path outFile) {
        if (core < 0 || core >= 64) throw new IllegalArgumentException("Invalid Windows core index: " + core);
        try (var arena = Arena.ofConfined()) {
            var linker = Linker.nativeLinker();
            var k32 = SymbolLookup.libraryLookup("kernel32.dll", arena);
            var getProc = linker.downcallHandle(k32.find("GetCurrentProcess").orElseThrow(),
                FunctionDescriptor.of(ValueLayout.ADDRESS));
            var getPid = linker.downcallHandle(k32.find("GetCurrentProcessId").orElseThrow(),
                FunctionDescriptor.of(ValueLayout.JAVA_INT));
            var getProcAff = linker.downcallHandle(k32.find("GetProcessAffinityMask").orElseThrow(),
                FunctionDescriptor.of(ValueLayout.JAVA_INT, ValueLayout.ADDRESS, ValueLayout.ADDRESS, ValueLayout.ADDRESS));
            var getThread = linker.downcallHandle(k32.find("GetCurrentThread").orElseThrow(),
                FunctionDescriptor.of(ValueLayout.ADDRESS));
            var getTid = linker.downcallHandle(k32.find("GetCurrentThreadId").orElseThrow(),
                FunctionDescriptor.of(ValueLayout.JAVA_INT));
            var getCpu = linker.downcallHandle(k32.find("GetCurrentProcessorNumber").orElseThrow(),
                FunctionDescriptor.of(ValueLayout.JAVA_INT));
            var setAff = linker.downcallHandle(k32.find("SetThreadAffinityMask").orElseThrow(),
                FunctionDescriptor.of(ValueLayout.JAVA_LONG, ValueLayout.ADDRESS, ValueLayout.JAVA_LONG));
            var setPrio = linker.downcallHandle(k32.find("SetThreadPriority").orElseThrow(),
                FunctionDescriptor.of(ValueLayout.JAVA_INT, ValueLayout.ADDRESS, ValueLayout.JAVA_INT));
            long mask = 1L << core;
            int pid = (int) getPid.invokeExact();
            int tid = (int) getTid.invokeExact();
            int cpuBefore = (int) getCpu.invokeExact();
            MemorySegment procHandle = (MemorySegment) getProc.invokeExact();
            MemorySegment procMaskPtr = arena.allocate(ValueLayout.JAVA_LONG);
            MemorySegment sysMaskPtr = arena.allocate(ValueLayout.JAVA_LONG);
            if ((int) getProcAff.invokeExact(procHandle, procMaskPtr, sysMaskPtr) == 0)
                throw new IllegalStateException("GetProcessAffinityMask failed");
            long procMask = procMaskPtr.get(ValueLayout.JAVA_LONG, 0);
            MemorySegment handle = (MemorySegment) getThread.invokeExact();
            long prevMask = (long) setAff.invokeExact(handle, mask);
            if (prevMask == 0L) throw new IllegalStateException("SetThreadAffinityMask failed for core " + core);
            boolean prioOk = false;
            long otherMask = 0L;
            int initialEvicted = 0;
            if (exclusive) {
                prioOk = ((int) setPrio.invokeExact(handle, 2)) != 0; // THREAD_PRIORITY_HIGHEST
                otherMask = procMask & ~mask;
                if (otherMask == 0L) throw new IllegalStateException("No other cores available for exclusive pin on core " + core);
                final var evicted = java.util.concurrent.ConcurrentHashMap.<Integer>newKeySet();
                initialEvicted = evictOtherThreads(pid, tid, otherMask, evicted);
                final long guardMask = otherMask;
                Thread guard = new Thread(() -> {
                    while (true) {
                        evictOtherThreads(pid, tid, guardMask, evicted);
                        try { Thread.sleep(25); } catch (InterruptedException e) { return; }
                    }
                }, "hobl-core-guard");
                guard.setDaemon(true);
                guard.start();
            }
            int cpuAfter = (int) getCpu.invokeExact();
            String report = String.format(
                "requested_core=%d%nexclusive=%s%nos_tid=%d%njava_thread=%s%nprocess_mask=0x%x%nprevious_mask=0x%x%nnew_mask=0x%x%nother_mask=0x%x%nmain_priority_ok=%s%ninitial_other_threads_evicted=%d%ncpu_before=%d%ncpu_after=%d%n",
                core, exclusive, Integer.toUnsignedLong(tid), Thread.currentThread().getName(),
                procMask, prevMask, mask, otherMask, prioOk, initialEvicted, cpuBefore, cpuAfter);
            java.nio.file.Files.writeString(outFile, report);
        } catch (Throwable t) {
            throw new IllegalStateException("Cannot pin calling thread to Windows core " + core, t);
        }
    }
    public static void leave(boolean failed) {
        var e = states.get().stack.pop(); e.end();
        e.threadCpu = cpu.getCurrentThreadCpuTime() - e.threadCpu;
        e.failed = failed; e.commit();
        if (mapped && e.operation.startsWith("org.hibernate.boot.internal.SessionFactoryBuilderImpl::build(")) mapClock("after-build");
    }
}
