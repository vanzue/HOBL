// Copyright (c) Microsoft. All rights reserved.
// Licensed under the MIT license. See LICENSE file in the project root for full license information.

import java.lang.foreign.Arena;
import java.lang.foreign.FunctionDescriptor;
import java.lang.foreign.Linker;
import java.lang.foreign.MemorySegment;
import java.lang.foreign.SymbolLookup;
import java.lang.foreign.ValueLayout;
import java.lang.instrument.Instrumentation;
import java.lang.invoke.MethodHandle;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.util.HashSet;
import java.util.Set;
import java.util.concurrent.atomic.AtomicInteger;

// Lightweight zero-trace Windows thread pinning agent for PetClinic scheduling studies.
// Pins the calling main OS thread exclusively to mainCore (with THREAD_PRIORITY_HIGHEST)
// and evicts all sibling OS threads of this JVM (existing and newly spawned) to otherMask
// using ntdll!NtGetNextThread (per-process enumeration, sub-millisecond, zero global snapshot).
public final class PetClinicPinAgent {
    private static final int THREAD_SET_QUERY = 0x0060; // THREAD_SET_INFORMATION | THREAD_QUERY_INFORMATION
    private static final int THREAD_PRIORITY_HIGHEST = 2;
    private static final long GUARD_INTERVAL_MS = 5L;

    private static final Linker LINKER = Linker.nativeLinker();
    private static final SymbolLookup K32 = SymbolLookup.libraryLookup("kernel32.dll", Arena.global());
    private static final SymbolLookup NTDLL = SymbolLookup.libraryLookup("ntdll.dll", Arena.global());

    private static final MethodHandle GET_CURRENT_PROCESS = downcall(K32, "GetCurrentProcess",
            FunctionDescriptor.of(ValueLayout.ADDRESS));
    private static final MethodHandle GET_CURRENT_PID = downcall(K32, "GetCurrentProcessId",
            FunctionDescriptor.of(ValueLayout.JAVA_INT));
    private static final MethodHandle GET_PROCESS_AFFINITY = downcall(K32, "GetProcessAffinityMask",
            FunctionDescriptor.of(ValueLayout.JAVA_INT, ValueLayout.ADDRESS, ValueLayout.ADDRESS, ValueLayout.ADDRESS));
    private static final MethodHandle GET_CURRENT_THREAD = downcall(K32, "GetCurrentThread",
            FunctionDescriptor.of(ValueLayout.ADDRESS));
    private static final MethodHandle GET_CURRENT_TID = downcall(K32, "GetCurrentThreadId",
            FunctionDescriptor.of(ValueLayout.JAVA_INT));
    private static final MethodHandle GET_THREAD_ID = downcall(K32, "GetThreadId",
            FunctionDescriptor.of(ValueLayout.JAVA_INT, ValueLayout.ADDRESS));
    private static final MethodHandle GET_CURRENT_CPU = downcall(K32, "GetCurrentProcessorNumber",
            FunctionDescriptor.of(ValueLayout.JAVA_INT));
    private static final MethodHandle SET_THREAD_AFFINITY = downcall(K32, "SetThreadAffinityMask",
            FunctionDescriptor.of(ValueLayout.JAVA_LONG, ValueLayout.ADDRESS, ValueLayout.JAVA_LONG));
    private static final MethodHandle SET_THREAD_PRIORITY = downcall(K32, "SetThreadPriority",
            FunctionDescriptor.of(ValueLayout.JAVA_INT, ValueLayout.ADDRESS, ValueLayout.JAVA_INT));
    private static final MethodHandle CLOSE_HANDLE = downcall(K32, "CloseHandle",
            FunctionDescriptor.of(ValueLayout.JAVA_INT, ValueLayout.ADDRESS));
    private static final MethodHandle NT_GET_NEXT_THREAD = downcall(NTDLL, "NtGetNextThread",
            FunctionDescriptor.of(ValueLayout.JAVA_INT,
                    ValueLayout.ADDRESS, ValueLayout.ADDRESS, ValueLayout.JAVA_INT,
                    ValueLayout.JAVA_INT, ValueLayout.JAVA_INT, ValueLayout.ADDRESS));

    private static MethodHandle downcall(SymbolLookup lib, String name, FunctionDescriptor desc) {
        return LINKER.downcallHandle(
                lib.find(name).orElseThrow(() -> new IllegalStateException("Missing native symbol: " + name)),
                desc);
    }

    private static int evictSiblingThreads(
            MemorySegment procHandle, int mainTid, long otherMask, MemorySegment nextHandlePtr, Set<Integer> evicted) {
        int count = 0;
        Set<Integer> alive = new HashSet<>();
        MemorySegment cur = MemorySegment.NULL;
        try {
            while (true) {
                int status = (int) NT_GET_NEXT_THREAD.invokeExact(
                        procHandle, cur, THREAD_SET_QUERY, 0, 0, nextHandlePtr);
                if (cur.address() != 0L) {
                    int ignored = (int) CLOSE_HANDLE.invokeExact(cur);
                    cur = MemorySegment.NULL;
                }
                if (status != 0) {
                    break;
                }
                cur = nextHandlePtr.get(ValueLayout.ADDRESS, 0);
                int tid = (int) GET_THREAD_ID.invokeExact(cur);
                if (tid != 0 && tid != mainTid) {
                    alive.add(tid);
                    if (!evicted.contains(tid)) {
                        long prev = (long) SET_THREAD_AFFINITY.invokeExact(cur, otherMask);
                        if (prev != 0L) {
                            evicted.add(tid);
                            count++;
                        }
                    }
                }
            }
            evicted.retainAll(alive);
        } catch (Throwable ignored) {
        } finally {
            if (cur.address() != 0L) {
                try {
                    int ignored = (int) CLOSE_HANDLE.invokeExact(cur);
                } catch (Throwable ignored) {
                }
            }
        }
        return count;
    }

    public static void premain(String agentArgs, Instrumentation inst) {
        if (agentArgs == null || agentArgs.isBlank()) {
            throw new IllegalArgumentException("PetClinicPinAgent requires args: <mainCore>:<otherMask>[:<evidenceDir>]");
        }
        String[] parts = agentArgs.split(":", 3);
        if (parts.length < 2) {
            throw new IllegalArgumentException("Invalid PetClinicPinAgent args: " + agentArgs);
        }
        int mainCore = Integer.parseInt(parts[0].trim());
        if (mainCore < 0 || mainCore >= 64) {
            throw new IllegalArgumentException("Invalid mainCore: " + mainCore);
        }
        String maskText = parts[1].trim();
        if (maskText.startsWith("0x") || maskText.startsWith("0X")) {
            maskText = maskText.substring(2);
        }
        long otherMask = Long.parseUnsignedLong(maskText, 16);
        long mainMask = 1L << mainCore;
        if (otherMask == 0L) {
            throw new IllegalArgumentException("otherMask must be non-zero");
        }
        if ((otherMask & mainMask) != 0L) {
            throw new IllegalArgumentException(
                    String.format("otherMask 0x%X must not overlap mainCore %d (0x%X)", otherMask, mainCore, mainMask));
        }
        Path evidenceDir = (parts.length == 3 && !parts[2].isBlank()) ? Path.of(parts[2].trim()) : null;

        try (var arena = Arena.ofConfined()) {
            int pid = (int) GET_CURRENT_PID.invokeExact();
            int mainTid = (int) GET_CURRENT_TID.invokeExact();
            int cpuBefore = (int) GET_CURRENT_CPU.invokeExact();
            MemorySegment procHandle = (MemorySegment) GET_CURRENT_PROCESS.invokeExact();
            MemorySegment procMaskPtr = arena.allocate(ValueLayout.JAVA_LONG);
            MemorySegment sysMaskPtr = arena.allocate(ValueLayout.JAVA_LONG);
            if ((int) GET_PROCESS_AFFINITY.invokeExact(procHandle, procMaskPtr, sysMaskPtr) == 0) {
                throw new IllegalStateException("GetProcessAffinityMask failed");
            }
            long procMask = procMaskPtr.get(ValueLayout.JAVA_LONG, 0);
            if ((procMask & mainMask) != mainMask) {
                throw new IllegalStateException(
                        String.format("mainCore %d (0x%X) is outside process affinity 0x%X", mainCore, mainMask, procMask));
            }
            if ((procMask & otherMask) != otherMask) {
                throw new IllegalStateException(
                        String.format("otherMask 0x%X is not a subset of process affinity 0x%X", otherMask, procMask));
            }

            MemorySegment mainThreadHandle = (MemorySegment) GET_CURRENT_THREAD.invokeExact();
            long prevMask = (long) SET_THREAD_AFFINITY.invokeExact(mainThreadHandle, mainMask);
            if (prevMask == 0L) {
                throw new IllegalStateException("SetThreadAffinityMask failed for mainCore " + mainCore);
            }
            boolean prioOk = ((int) SET_THREAD_PRIORITY.invokeExact(mainThreadHandle, THREAD_PRIORITY_HIGHEST)) != 0;
            if (!prioOk) {
                throw new IllegalStateException("SetThreadPriority(THREAD_PRIORITY_HIGHEST) failed for main thread");
            }

            Set<Integer> evicted = new HashSet<>();
            MemorySegment initNextPtr = arena.allocate(ValueLayout.ADDRESS);
            int initialEvicted = evictSiblingThreads(procHandle, mainTid, otherMask, initNextPtr, evicted);
            AtomicInteger totalEvicted = new AtomicInteger(initialEvicted);
            int cpuAfter = (int) GET_CURRENT_CPU.invokeExact();
            if (cpuAfter != mainCore) {
                throw new IllegalStateException("Expected main on core " + mainCore + ", observed core " + cpuAfter);
            }

            final long guardMask = otherMask;
            Thread guard = new Thread(() -> {
                try (var guardArena = Arena.ofConfined()) {
                    MemorySegment self = (MemorySegment) GET_CURRENT_THREAD.invokeExact();
                    long selfPrev = (long) SET_THREAD_AFFINITY.invokeExact(self, guardMask);
                    int selfTid = (int) GET_CURRENT_TID.invokeExact();
                    if (selfPrev != 0L) {
                        evicted.add(selfTid);
                    }
                    MemorySegment nextPtr = guardArena.allocate(ValueLayout.ADDRESS);
                    while (!Thread.currentThread().isInterrupted()) {
                        int added = evictSiblingThreads(procHandle, mainTid, guardMask, nextPtr, evicted);
                        if (added > 0) {
                            totalEvicted.addAndGet(added);
                        }
                        Thread.sleep(GUARD_INTERVAL_MS);
                    }
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                } catch (Throwable ignored) {
                }
            }, "hobl-pin-guard");
            guard.setDaemon(true);
            guard.start();

            if (evidenceDir != null) {
                Path outFile = evidenceDir.resolve("thread-pin-" + pid + ".txt");
                String cmd = System.getProperty("sun.java.command", "");
                String report = String.format(
                        "pid=%d%nmain_tid=%d%njava_thread=%s%nmain_core=%d%nmain_mask=0x%X%nother_mask=0x%X%n"
                                + "process_mask=0x%X%nprevious_mask=0x%X%nmain_priority_ok=%s%n"
                                + "initial_evicted=%d%ncpu_before=%d%ncpu_after=%d%navailable_processors=%d%ncommand=%s%n",
                        Integer.toUnsignedLong(pid), Integer.toUnsignedLong(mainTid),
                        Thread.currentThread().getName(), mainCore, mainMask, otherMask,
                        procMask, prevMask, prioOk, initialEvicted, cpuBefore, cpuAfter,
                        Runtime.getRuntime().availableProcessors(), cmd);
                Files.writeString(outFile, report);
                Runtime.getRuntime().addShutdownHook(new Thread(() -> {
                    try {
                        Files.writeString(outFile, "final_evicted=" + totalEvicted.get() + System.lineSeparator(),
                                StandardOpenOption.APPEND);
                    } catch (Throwable ignored) {
                    }
                }, "hobl-pin-report"));
            }
        } catch (RuntimeException e) {
            throw e;
        } catch (Throwable t) {
            throw new IllegalStateException("PetClinicPinAgent failed for args " + agentArgs, t);
        }
    }
}
