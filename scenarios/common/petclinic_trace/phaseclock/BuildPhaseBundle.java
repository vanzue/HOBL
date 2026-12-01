import java.nio.file.*;
import java.util.spi.ToolProvider;

class BuildPhaseBundle {
    static void run(String name, String... args) {
        if (ToolProvider.findFirst(name).orElseThrow().run(System.out, System.err, args) != 0)
            throw new IllegalStateException(name + " failed");
    }

    public static void main(String[] args) throws Exception {
        Path src = Path.of(args[0]), repo = Path.of(args[1]), out = Path.of(args[2]);
        Path asm = repo.resolve("org/ow2/asm/asm/9.8/asm-9.8.jar");
        if (!Files.isRegularFile(asm)) throw new IllegalStateException("Missing offline ASM: " + asm);
        Files.createDirectory(out);
        Path classes = Files.createDirectory(out.resolve("classes"));
        run("javac", "-classpath", asm.toString(), "-d", classes.toString(),
            src.resolve("PhaseAgent.java").toString(), src.resolve("PhaseHook.java").toString(),
            src.resolve("ReadPhases.java").toString());
        run("jar", "cf", out.resolve("phase-hook.jar").toString(), "-C", classes.toString(), "hobl");
        var files = new java.util.ArrayList<>(java.util.List.of("cfm", out.resolve("phase-agent.jar").toString(),
            src.resolve("agent.mf").toString()));
        try (var agents = Files.newDirectoryStream(classes, "PhaseAgent*.class")) {
            for (var file : agents) files.addAll(java.util.List.of("-C", classes.toString(), file.getFileName().toString()));
        }
        run("jar", files.toArray(String[]::new));
        Files.copy(asm, out.resolve("asm.jar"));
    }
}
