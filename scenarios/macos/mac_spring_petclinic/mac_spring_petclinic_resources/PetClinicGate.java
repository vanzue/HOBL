// Copyright (c) Microsoft. All rights reserved.
// Licensed under the MIT license. See LICENSE file in the project root for full license information.

import java.lang.foreign.Arena;
import java.lang.foreign.FunctionDescriptor;
import java.lang.foreign.Linker;
import java.lang.foreign.MemorySegment;
import java.lang.foreign.ValueLayout;
import java.lang.instrument.Instrumentation;
import java.nio.file.Files;
import java.nio.file.Path;

// Diagnostic only. Wait before main, without transforming Maven or application classes.
public class PetClinicGate {
    public static void premain(String role, Instrumentation instrumentation) throws Throwable {
        String command = System.getProperty("sun.java.command", "");
        if (role.equals("replay")) {
            if (!command.startsWith("H1Replay run ")) throw new IllegalStateException("Unexpected H1 command");
        } else if (role.equals("package")) {
            if (!command.startsWith("org.codehaus.plexus.classworlds.launcher.Launcher ")) return;
        } else if (!command.contains("surefirebooter-") &&
                !command.startsWith("org.apache.maven.surefire.booter.ForkedBooter ")) {
            return;
        }
        Path gate = Path.of(System.getenv("HOBL_PETCLINIC_GATE"));
        // Instruments uses a kernel thread ID, not HotSpot's task-local Mach port.
        try (var arena = Arena.ofConfined()) {
            var linker = Linker.nativeLinker();
            var threadId = linker.downcallHandle(linker.defaultLookup().find("pthread_threadid_np").orElseThrow(),
                    FunctionDescriptor.of(ValueLayout.JAVA_INT, ValueLayout.ADDRESS, ValueLayout.ADDRESS));
            var id = arena.allocate(ValueLayout.JAVA_LONG);
            if ((int) threadId.invokeExact(MemorySegment.NULL, id) != 0 || id.get(ValueLayout.JAVA_LONG, 0) <= 0)
                throw new IllegalStateException("Missing Darwin thread ID");
            Files.createFile(gate.resolve(role + "-" + ProcessHandle.current().pid() + "-"
                    + Thread.currentThread().threadId() + "-" + id.get(ValueLayout.JAVA_LONG, 0)));
        }
        long deadline = System.nanoTime() + 120_000_000_000L;
        while (!Files.exists(gate.resolve("ready"))) {
            if (Files.exists(gate.resolve("abort")) || System.nanoTime() >= deadline)
                throw new IllegalStateException("Instruments did not attach to " + role);
            Thread.sleep(25);
        }
    }
}
