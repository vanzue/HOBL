// Copyright (c) Microsoft. All rights reserved.
// Licensed under the MIT license. See LICENSE file in the project root for full license information.

import java.io.File;
import java.io.OutputStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.security.DigestInputStream;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;
import javax.xml.XMLConstants;
import javax.xml.parsers.DocumentBuilderFactory;
import javax.xml.xpath.XPathFactory;
import jdk.jfr.consumer.RecordedEvent;
import jdk.jfr.consumer.RecordedMethod;
import jdk.jfr.consumer.RecordingFile;

// Never loaded in a workload JVM. Scored rounds call this only after both timers and the report.
public class MavenAbc {
    private static final String SCORE_ORDER = "A" + "ABCCABBCA" + "ACBBACCBA";
    private static final String S = "org.apache.maven.plugins:maven-surefire-plugin:3.6.1:test@default-test";
    private static final String J = "org.jacoco:jacoco-maven-plugin:0.8.16:prepare-agent@default";
    private static final String LAUNCHER = "org.codehaus.plexus.classworlds.launcher.Launcher -o -Dmaven.repo.local=";
    private static final Path TARGET = Path.of("target").toAbsolutePath().normalize();
    private static final List<String> FULL = List.of(
            "enforcer:3.6.3:enforce@enforce-java", "spring-javaformat:0.0.48:validate@default",
            "checkstyle:3.6.0:check@nohttp-checkstyle-validation", "jacoco:0.8.16:prepare-agent@default",
            "git-commit-id:9.2.0:revision@default", "spring-boot:4.2.0:build-info@default",
            "resources:3.5.0:resources@default-resources", "compiler:3.16.0:compile@default-compile",
            "resources:3.5.0:testResources@default-testResources", "compiler:3.16.0:testCompile@default-testCompile",
            "surefire:3.6.1:test@default-test");
    private static final List<String> MATCH = List.of("abc-classes.tsv", "abc-classpath.tsv", "abc-config.tsv",
            "workload.txt", "suite-order.txt", "test-order.tsv", "discovery-order.txt", "abc-starts.txt");

    private static void require(boolean ok, String error) {
        if (!ok) throw new IllegalStateException(" ERROR - Maven ABC: " + error);
    }

    private static String hash(Path file) throws Exception {
        var digest = MessageDigest.getInstance("SHA-256");
        try (var in = new DigestInputStream(Files.newInputStream(file), digest)) {
            in.transferTo(OutputStream.nullOutputStream());
        }
        return HexFormat.of().formatHex(digest.digest());
    }

    private static void write(Path file, List<String> lines) throws Exception {
        Files.writeString(file, String.join("\n", lines) + "\n", StandardOpenOption.CREATE_NEW);
    }

    private static String relative(Path root, Path file) {
        return root.relativize(file).toString().replace(File.separatorChar, '/');
    }

    // Fingerprint what the fork can consume, not the entire changing target directory.
    private static void snapshot(Path dir, boolean before) throws Exception {
        var inputs = new ArrayList<String>();
        for (String name : List.of("classes", "test-classes")) {
            try (var tree = Files.walk(TARGET.resolve(name))) {
                for (Path file : tree.sorted().toList()) {
                    require(!Files.isSymbolicLink(file), "Linked output: " + file);
                    if (Files.isRegularFile(file)) inputs.add(relative(TARGET, file) + "\t" + hash(file));
                }
            }
        }
        for (String path : List.of("classes/git.properties", "classes/META-INF/build-info.properties")) {
            require(Files.isRegularFile(TARGET.resolve(path)), "Missing " + path);
        }
        var jars = new ArrayList<String>();
        try (var files = Files.list(TARGET)) {
            for (Path file : files.sorted().toList()) {
                if (file.getFileName().toString().matches(".*\\.jar(\\.original)?")) {
                    jars.add(file.getFileName() + "\t" + hash(file));
                }
            }
        }
        require(!jars.isEmpty() && !inputs.isEmpty(), "Missing package outputs");
        if (isScore(dir)) {
            // Only final inputs can be attested without interrupting the two commands.
            write(dir.resolve("abc-classes.tsv"), inputs);
            write(dir.resolve("abc-jars.tsv"), jars);
        } else if (before) {
            require(!Files.exists(TARGET.resolve("jacoco.exec")) && !Files.exists(TARGET.resolve("surefire-reports")),
                    "Stale test outputs after package");
            write(dir.resolve("abc-classes.tsv"), inputs);
            write(dir.resolve("abc-jars.tsv"), jars);
        } else {
            write(dir.resolve("abc-after.tsv"), inputs);
            write(dir.resolve("abc-jars-after.tsv"), jars);
            require(inputs.equals(Files.readAllLines(dir.resolve("abc-classes.tsv")))
                    && jars.equals(Files.readAllLines(dir.resolve("abc-jars.tsv"))), "Second command changed package inputs");
            require(Files.size(TARGET.resolve("jacoco.exec")) > 0, "Missing fresh coverage");
            write(dir.resolve("abc-exec.sha"), List.of(hash(TARGET.resolve("jacoco.exec"))));
        }
    }

    private static String log(Path file) throws Exception {
        String text = Files.readString(file).replaceAll("\u001b\\[[;\\d]*m", "");
        require(text.contains("BUILD SUCCESS") && !text.contains("BUILD FAILURE"), "Failed command: " + file);
        return text;
    }

    private static List<String> goals(String log) {
        return Pattern.compile("(?m)^\\[INFO] --- (\\S+) \\(([^)]+)\\) @ spring-petclinic ---$").matcher(log)
                .results().map(m -> m.group(1) + "@" + m.group(2)).toList();
    }

    private static boolean isScore(Path dir) {
        return dir.getFileName().toString().matches("paired-M(0[0-9]|1[0-8])");
    }

    private static int scoreIndex(Path dir) {
        require(isScore(dir), "Invalid score label");
        return Integer.parseInt(dir.getFileName().toString().substring("paired-M".length()));
    }

    private static String arm(Path dir) {
        if (isScore(dir)) return String.valueOf(SCORE_ORDER.charAt(scoreIndex(dir)));
        return switch (dir.getFileName().toString()) {
            case "paired-L1" -> "A";
            case "paired-L2" -> "B";
            case "paired-L3" -> "C";
            default -> throw new IllegalArgumentException("Unexpected Maven ABC round");
        };
    }

    private static String second(String arm) {
        return switch (arm) {
            case "A" -> "test";
            case "B" -> "process-test-classes " + S;
            case "C" -> J + " " + S;
            default -> throw new IllegalArgumentException(arm);
        };
    }

    private static void checkGoals(Path dir, String arm, long forkPid) throws Exception {
        String build = log(dir.resolve("maven-package.log")), test = log(dir.resolve("maven-test.log"));
        var pack = new ArrayList<>(FULL);
        pack.addAll(List.of("jacoco:0.8.16:report@report", "jar:3.5.1:jar@default-jar", "spring-boot:4.2.0:repackage@repackage"));
        require(goals(build).equals(pack) && build.contains("Tests are skipped.")
                && build.contains("Compiling 30 source files") && build.contains("Compiling 20 source files"), "Unexpected package");
        boolean direct = arm.equals("C");
        require(goals(test).equals(direct ? List.of(FULL.get(3), FULL.getLast()) : FULL)
                && test.lines().filter(s -> s.contains("Nothing to compile")).count() == (direct ? 0 : 2)
                && test.contains("Using auto detected provider org.apache.maven.surefire.junitplatform.JUnitPlatformProvider")
                && !test.contains("HOBL SUITE ORDER"), "Unexpected second command: " + arm);
        var starts = Pattern.compile("(?m)\\b" + forkPid + " --- \\[\\s*main].* : Started (\\w+) in [\\d.]+ seconds \\(process running for ").matcher(test)
                .results().map(m -> m.group(1)).toList();
        require(starts.size() == 9 && Set.copyOf(starts).size() == 9, "Expected nine starts from this fork");
        write(dir.resolve("abc-starts.txt"), starts);
        write(dir.resolve("abc-goals.txt"), goals(test));
    }

    private static void classpath(Path dir, Path repo, List<String> suites) throws Exception {
        var factory = DocumentBuilderFactory.newInstance();
        factory.setAttribute(XMLConstants.ACCESS_EXTERNAL_DTD, "");
        factory.setFeature("http://apache.org/xml/features/disallow-doctype-decl", true);
        var parser = factory.newDocumentBuilder();
        var xpath = XPathFactory.newInstance().newXPath();
        var paths = new HashSet<String>();
        for (String suite : suites) {
            var report = parser.parse(TARGET.resolve("surefire-reports/TEST-" + suite + ".xml").toFile());
            String cp = xpath.evaluate("/testsuite/properties/property[@name='surefire.test.class.path']/@value", report);
            require(cp.equals(xpath.evaluate("/testsuite/properties/property[@name='java.class.path']/@value", report)),
                    "Unexpected test classpath for " + suite);
            paths.add(cp);
        }
        require(paths.size() == 1, "Inconsistent suite classpaths");
        var cp = paths.iterator().next().split(Pattern.quote(File.pathSeparator), -1);
        require(cp.length > 2 && Path.of(cp[0]).equals(TARGET.resolve("test-classes"))
                && Path.of(cp[1]).equals(TARGET.resolve("classes")), "Unexpected classpath roots");
        // Record the ordered relative identities, not all the environment from Surefire XML.
        var rows = new ArrayList<>(List.of("app\ttest-classes", "app\tclasses"));
        for (int i = 2; i < cp.length; i++) {
            Path jar = Path.of(cp[i]).normalize();
            require(jar.startsWith(repo) && jar.toString().endsWith(".jar") && Files.isRegularFile(jar), "Unexpected dependency path");
            rows.add("repo\t" + relative(repo, jar) + "\t" + hash(jar));
        }
        write(dir.resolve("abc-classpath.tsv"), rows);
    }

    private static long recordings(Path dir, Path repo, String arm, List<String> suites) throws Exception {
        var roles = new HashSet<String>();
        var rows = new ArrayList<>(List.of("role\tpid\tjava_tid\tjfr_os_tid\tclass_loads\tjavac_windows\tfile"));
        var config = new ArrayList<String>();
        long fork = 0, attach = 0;
        try (var files = Files.newDirectoryStream(dir, "*.jfr")) {
            for (Path file : files) {
                String command = null, flags = null, collector = null;
                int count = 0, javac = 0, maven = 0, loads = 0;
                long pid = 0, tid = 0, osTid = 0;
                Map<String, Instant> first = new HashMap<>();
                RecordedEvent discovery = null;
                try (var recording = new RecordingFile(file)) {
                    while (recording.hasMoreEvents()) {
                        var e = recording.readEvent();
                        switch (e.getEventType().getName()) {
                            case "jdk.DataLoss" -> throw new IllegalStateException("Data loss: " + file);
                            case "jdk.JVMInformation" -> {
                                require(command == null && e.getString("jvmVersion").contains(System.getProperty("java.runtime.version")), "JVM version or identity");
                                pid = e.getLong("pid");
                                command = e.getString("javaArguments");
                                flags = e.getString("jvmArguments");
                            }
                            case "jdk.CompilerConfiguration" -> {
                                count = e.getInt("threadCount");
                                require(count == 12 && e.getBoolean("tieredCompilation") && e.getBoolean("dynamicCompilerThreadCount"), "Expected default compiler configuration");
                            }
                            case "jdk.GCConfiguration" -> {
                                require("G1New".equals(e.getString("youngCollector")) && "G1Old".equals(e.getString("oldCollector")), "Expected G1");
                                collector = "G1\t" + e.getInt("parallelGCThreads") + "\t" + e.getInt("concurrentGCThreads");
                            }
                            case "jdk.MethodTrace" -> {
                                var method = e.<RecordedMethod>getValue("method");
                                String id = method.getType().getName() + "." + method.getName();
                                if (id.equals("com.sun.tools.javac.main.JavaCompiler.compile")) javac++;
                                if (id.equals("org.apache.maven.DefaultMaven.execute")) maven++;
                            }
                            case "org.junit.EngineDiscovery" -> {
                                if ("main".equals(e.getThread().getJavaName()) && (discovery == null || e.getStartTime().isBefore(discovery.getStartTime()))) discovery = e;
                            }
                            case "jdk.ClassLoad" -> {
                                loads++;
                                String name = e.getClass("loadedClass").getName();
                                require(!name.equals("hobl.order.PetClinicOrder"), "Unexpected order hook");
                                var t = e.getThread();
                                if (t == null || !"main".equals(t.getJavaName())) continue;
                                tid = t.getJavaThreadId();
                                osTid = t.getOSThreadId();
                                if (suites.contains(name)) first.merge(name, e.getStartTime(), (a, b) -> a.isBefore(b) ? a : b);
                            }
                        }
                    }
                }
                require(command != null && collector != null && count == 12 && pid > 0 && osTid > 0 && tid > 0, "Incomplete JVM proof: " + file);
                String role;
                if (command.equals(LAUNCHER + repo + " -DskipTests package")) role = "package";
                else if (command.equals(LAUNCHER + repo + " " + second(arm))) role = "test";
                else if (command.contains("surefirebooter-") || command.startsWith("org.apache.maven.surefire.booter.ForkedBooter ")) {
                    role = "fork";
                    fork = pid;
                    final RecordedEvent engine = discovery;
                    var order = first.entrySet().stream().sorted(Map.Entry.comparingByValue()).map(Map.Entry::getKey).toList();
                    require(engine != null && "SUCCESSFUL".equals(engine.getString("result")) && "[engine:junit-jupiter]".equals(engine.getString("uniqueId"))
                            && order.equals(suites) && first.values().stream().distinct().count() == 18
                            && first.values().stream().allMatch(t -> !t.isBefore(engine.getStartTime()) && t.isBefore(engine.getEndTime())), "Unexpected discovery order");
                    write(dir.resolve("discovery-order.txt"), order);
                } else {
                    String[] fields = command.split("\\s+");
                    require(fields.length == 5 && fields[0].equals("net.bytebuddy.agent.Attacher") && fields[1].equals("com.sun.tools.attach.VirtualMachine")
                            && fields[3].endsWith("byte-buddy-agent-1.18.17.jar") && fields[4].equals("false"), "Unrecognized JVM command: " + file);
                    role = "attach";
                    attach = Long.parseLong(fields[2]);
                }
                require(roles.add(role) && file.getFileName().toString().equals((role.equals("package") ? "build-" : "test-") + pid + ".jfr"), "Mixed JVM identity");
                var options = List.of(flags.split("\\s+"));
                require(options.stream().noneMatch(s -> (s.startsWith("-XX:") && !s.startsWith("-XX:StartFlightRecording="))
                        || s.startsWith("-Xms") || s.startsWith("-Xmx") || s.startsWith("-Xint")), "Unexpected VM overrides");
                if (File.separatorChar == '\\') {
                    for (String key : List.of("user.home", "java.io.tmpdir")) {
                        require(options.contains("-D" + key + "=" + System.getProperty(key)), "Lost " + key);
                    }
                }
                var agents = options.stream().filter(s -> s.startsWith("-javaagent:")).map(s -> s.replace("\\\\", "\\")).toList();
                String expectedAgent = "-javaagent:" + repo.resolve("org/jacoco/org.jacoco.agent/0.8.16/org.jacoco.agent-0.8.16-runtime.jar")
                        + "=destfile=" + TARGET.resolve("jacoco.exec");
                require(agents.equals(role.equals("fork") ? List.of(expectedAgent) : List.of()), "Unexpected coverage scope or extra agent");
                require(maven == (role.equals("package") || role.equals("test") ? 1 : 0) && javac == (role.equals("package") ? 2 : 0), "Unexpected Maven/javac invocations");
                rows.add(role + "\t" + pid + "\t" + tid + "\t" + osTid + "\t" + loads + "\t" + javac + "\t" + file.getFileName());
                config.add(role + "\t" + count + "\t" + collector);
            }
        }
        require(roles.equals(Set.of("package", "test", "fork", "attach")) && attach == fork, "Missing JVM or wrong attachment target");
        write(dir.resolve("jvm-roles.tsv"), rows);
        write(dir.resolve("abc-config.tsv"), config.stream().sorted().toList());
        return fork;
    }

    private static List<String> receipt(Path dir) throws Exception {
        var rows = new ArrayList<>(List.of(arm(dir)));
        try (var files = Files.list(dir)) {
            for (Path p : files.sorted().toList()) {
                String name = p.getFileName().toString();
                if (name.startsWith("abc-") || name.endsWith(".jfr") || MATCH.contains(name) || name.equals("jacoco.xml")
                        || name.equals("jacoco.exec") || name.equals("jvm-roles.tsv") || name.equals("maven-test.log") || name.equals("maven-package.log")
                        || (isScore(dir) && (name.equals("phase-times.tsv") || name.equals("surefire.xml")))) {
                    if (!name.equals("abc-verified.txt") && !name.equals("abc-scored.txt")) rows.add(name + "\t" + hash(p));
                }
            }
        }
        return rows;
    }

    private static void verify(Path dir, Path repo) throws Exception {
        String arm = arm(dir);
        boolean win = File.separatorChar == '\\';
        String expected = win ? "edd4736da25521c978989f726d047866c593e580bd32b249b288e54ee7e2906a"
                              : "2bd90d24f9bb4d62b3eb447fe0cc53dc1ee5730efbad4e5b557e29ae07192980";
        require(hash(dir.resolve("test-order.tsv")).equals(expected), "Non-native execution or unexpected cases");
        var suites = Files.readAllLines(dir.resolve("suite-order.txt"));
        boolean score = isScore(dir);
        long fork;
        if (score) {
            try (var files = Files.newDirectoryStream(dir, "*.jfr")) {
                require(!files.iterator().hasNext(), "Unexpected recording in score");
            }
            var common = List.of("-o", "-Dmaven.repo.local=" + repo);
            var pack = new ArrayList<>(common);
            pack.addAll(List.of("-DskipTests", "package"));
            var goals = new ArrayList<>(common);
            goals.addAll(List.of(second(arm).split(" ")));
            require(Files.readAllLines(dir.resolve("abc-package-argv.txt")).equals(pack)
                    && Files.readAllLines(dir.resolve("abc-test-argv.txt")).equals(goals), "Score command mismatch");
            var pids = Pattern.compile("\\b(\\d+) --- \\[\\s*main].* : Started \\w+ in ").matcher(log(dir.resolve("maven-test.log")))
                    .results().map(m -> m.group(1)).distinct().toList();
            require(pids.size() == 1, "Expected starts from a single test process");
            fork = Long.parseLong(pids.getFirst());
            snapshot(dir, false);
        } else {
            fork = recordings(dir, repo, arm, suites);
            require(Files.readAllLines(dir.resolve("abc-exec.sha")).equals(List.of(hash(dir.resolve("jacoco.exec")))), "Changed coverage session");
        }
        checkGoals(dir, arm, fork);
        classpath(dir, repo, suites);
        var factory = DocumentBuilderFactory.newInstance();
        factory.setAttribute(XMLConstants.ACCESS_EXTERNAL_DTD, "");
        factory.setFeature("http://apache.org/xml/features/nonvalidating/load-external-dtd", false);
        var parser = factory.newDocumentBuilder();
        var current = parser.parse(dir.resolve("jacoco.xml").toFile());
        require(current.getElementsByTagName("class").getLength() == 25 && current.getElementsByTagName("sessioninfo").getLength() == 1, "Coverage shape");
        current.getDocumentElement().removeChild(current.getElementsByTagName("sessioninfo").item(0));
        String proof = score ? "abc-scored.txt" : "abc-verified.txt";
        int previous = score ? scoreIndex(dir) : "ABC".indexOf(arm);
        // Score checks the immediate predecessor only: constant work per measured round, transitive equality.
        for (int i = score ? Math.max(1, previous) : 1; i <= previous; i++) {
            String label = score ? String.format(java.util.Locale.ROOT, "paired-M%02d", i - 1) : "paired-L" + i;
            Path prev = dir.resolveSibling(label);
            require(receipt(prev).equals(Files.readAllLines(prev.resolve(proof))), "Invalid previous ABC receipt");
            for (String name : MATCH) {
                if (score && (name.equals("discovery-order.txt") || name.equals("abc-config.tsv"))) continue;
                require(Files.mismatch(prev.resolve(name), dir.resolve(name)) == -1, "ABC input changed: " + name);
            }
            var old = parser.parse(prev.resolve("jacoco.xml").toFile());
            old.getDocumentElement().removeChild(old.getElementsByTagName("sessioninfo").item(0));
            require(current.getDocumentElement().isEqualNode(old.getDocumentElement()), "Application coverage changed");
        }
        write(dir.resolve(proof), receipt(dir));
    }

    public static void main(String[] args) throws Exception {
        require(args.length == 3, "Expected stage, results directory and repository");
        Path dir = Path.of(args[1]), repo = Path.of(args[2]).toAbsolutePath().normalize();
        arm(dir);
        require(isScore(dir) == args[0].equals("score"), "Score and qualification cannot be mixed");
        switch (args[0]) {
            case "package" -> snapshot(dir, true);
            case "test" -> snapshot(dir, false);
            case "verify", "score" -> verify(dir, repo);
            default -> throw new IllegalArgumentException("Unknown verification stage");
        }
    }
}
