// Copyright (c) Microsoft. All rights reserved.
// Licensed under the MIT license. See LICENSE file in the project root for full license information.

import java.io.File;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.HashMap;
import java.util.Map;
import java.util.HexFormat;
import javax.tools.ToolProvider;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.regex.Pattern;
import javax.xml.XMLConstants;
import javax.xml.parsers.DocumentBuilderFactory;
import javax.xml.transform.TransformerFactory;
import javax.xml.transform.dom.DOMSource;
import javax.xml.transform.stream.StreamResult;
import javax.xml.xpath.XPathFactory;
import jdk.jfr.consumer.RecordedEvent;
import jdk.jfr.consumer.RecordingFile;
import org.w3c.dom.Element;

// Run in source-file mode on both DUTs, after the timers and native recorders have stopped.
public class PetClinicEvidence {
    private static final String REVISION = "1a87d2987d2cb7bd4247859db286b068cad1c40c";
    private static final String AGENT = "org.jacoco.agent-0.8.16-runtime.jar=destfile=";

    private static void require(boolean ok, String message) {
        if (!ok) throw new IllegalStateException(" ERROR - " + message);
    }

    private static void write(Path path, List<String> lines) throws Exception {
        Files.writeString(path, String.join("\n", lines) + "\n");
    }

    private static String log(Path path) throws Exception {
        return Files.readString(path).replaceAll("\u001b\\[[;\\d]*m", "");
    }

    private static String digest(Path file) throws Exception {
        return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(Files.readAllBytes(file)));
    }

    private static void validateArm(Path dir, String arm) {
        boolean mac = System.getProperty("os.name").startsWith("Mac");
        String name = dir.getFileName().toString();
        require(name.matches("paired-D[1-4]"), "Invalid order diagnostic label");
        int index = name.charAt(name.length() - 1) - '1';
        require(arm.equals((mac ? "BAAB" : "ABBA").substring(index, index + 1)), "Invalid order arm");
    }

    // The external helper is built before clean, outside both recorders and the application checkout.
    private static void prepareOrder(Path dir, String arm, Path repo, Path resources) throws Exception {
        validateArm(dir, arm);
        Path api = repo.resolve("org/junit/jupiter/junit-jupiter-api/6.1.3/junit-jupiter-api-6.1.3.jar");
        Path guard = repo.resolve("org/apiguardian/apiguardian-api/1.1.2/apiguardian-api-1.1.2.jar");
        require(digest(api).equals("555d6cf20fa1710884dd01b86cc5785397ba73e21ada2d4b784f5f1a14dcafc4")
                && digest(guard).equals("b509448ac506d607319f182537f0b35d71007582ec741832a1f111e5b5b70b38"), "Unexpected Jupiter toolchain");
        Path out = Files.createDirectory(dir.resolve("order-classes"));
        var table = Files.readString(resources.resolve("petclinic_order.tsv")).replace("\r\n", "\n");
        var tableFile = Files.writeString(out.resolve("petclinic_order.tsv"), table);
        require(digest(tableFile).equals("8e1148850c3b8e0f46c666d03078940d60230ba472a67aeced84a39621bb66a8"), "Invalid order table");
        int rc = ToolProvider.getSystemJavaCompiler().run(null, null, null, "--release", "17", "-proc:none",
                "-cp", api + File.pathSeparator + guard, "-d", out.toString(), resources.resolve("PetClinicOrder.java").toString());
        require(rc == 0, "Failed to compile suite controller");
        write(dir.resolve("order-intent.txt"), List.of(arm, digest(out.resolve("hobl/order/PetClinicOrder.class")), digest(tableFile)));
    }

    private static void checkSequence(Path dir, boolean a) throws Exception {
        String suiteHash = a ? "8f5b8e17f795afc1aae71eb59c581ced21678ad58f76dc73aa3be06371f49f46"
                             : "6ce08a7d662d313067c3e936c9ec40c4ef3674729984c89891a9d442810253d0";
        String testHash = a ? "edd4736da25521c978989f726d047866c593e580bd32b249b288e54ee7e2906a"
                            : "2bd90d24f9bb4d62b3eb447fe0cc53dc1ee5730efbad4e5b557e29ae07192980";
        require(suiteHash.equals(digest(dir.resolve("suite-order.txt"))) && testHash.equals(digest(dir.resolve("test-order.tsv"))),
                "Unexpected top-level order, intra-suite order, case or result");
    }

    private static void verifyOrder(Path dir, String arm, String test, long forkPid) throws Exception {
        validateArm(dir, arm);
        checkSequence(dir, arm.equals("A"));
        // Discovery and execution may each invoke the hook. They must all refer to this exact fork.
        var markers = test.lines().filter(line -> line.contains("HOBL SUITE ORDER ")).toList();
        String marker = "HOBL SUITE ORDER " + arm + " pid=" + forkPid + " suites=18";
        require(!markers.isEmpty() && markers.stream().allMatch(line -> line.strip().equals(marker)), "Missing or mixed order markers");
        require(test.lines().filter(line -> line.matches(".* Started \\w+ in [\\d.]+ seconds .*process running for .*" )).count() == 9,
                "Expected nine Spring application starts");
        Path out = dir.resolve("order-classes");
        var expected = List.of(arm, digest(out.resolve("hobl/order/PetClinicOrder.class")), digest(out.resolve("petclinic_order.tsv")));
        require(Files.readAllLines(dir.resolve("order-intent.txt")).equals(expected), "Order helper changed during test");
        // Delete only the two just-verified generated files in the new per-round results directory.
        Files.delete(out.resolve("hobl/order/PetClinicOrder.class"));
        Files.delete(out.resolve("petclinic_order.tsv"));
        Files.delete(out.resolve("hobl/order"));
        Files.delete(out.resolve("hobl"));
        Files.delete(out);
        write(dir.resolve("order-verified.txt"), List.of(arm, String.valueOf(forkPid), String.valueOf(markers.size()),
                digest(dir.resolve("suite-order.txt")), digest(dir.resolve("test-order.tsv"))));
    }

    // Derive the expectation from the fixed round, never from the observed VM arguments.
    private static String j4Arm(Path dir) {
        return switch (dir.getFileName().toString()) {
            case "paired-Q1", "paired-R1", "paired-R2", "paired-R5" -> "auto";
            case "paired-Q2", "paired-R3", "paired-R4" -> "j4";
            default -> null;
        };
    }

    private static final class CompilerProof {
        int count, c1, c2, limited;
        String arguments, command, version, collector, heap, mode;
        final Set<Long> workers = new HashSet<>();
        final Map<String, Instant> loaded = new HashMap<>();
        RecordedEvent discovery;

        void observe(RecordedEvent e, Set<String> suites) {
            switch (e.getEventType().getName()) {
                case "jdk.JVMInformation" -> {
                    arguments = e.getString("jvmArguments");
                    command = e.getString("javaArguments");
                    version = e.getString("jvmVersion");
                }
                case "jdk.CompilerConfiguration" -> {
                    int n = e.getInt("threadCount");
                    require(e.getBoolean("tieredCompilation") && e.getBoolean("dynamicCompilerThreadCount")
                            && (count == 0 || count == n), "Unexpected compiler configuration");
                    count = n;
                }
                case "jdk.GCConfiguration" -> {
                    require("G1New".equals(e.getString("youngCollector")) && "G1Old".equals(e.getString("oldCollector")), "Expected G1");
                    collector = "G1\t" + e.getInt("parallelGCThreads") + "\t" + e.getInt("concurrentGCThreads");
                }
                case "jdk.GCHeapConfiguration" -> {
                    heap = e.getLong("initialSize") + "\t" + e.getLong("maxSize")
                            + "\t" + e.getBoolean("usesCompressedOops") + "\t" + e.getLong("objectAlignment");
                    Object raw = e.getValue("compressedOopsMode");
                    mode = raw instanceof jdk.jfr.consumer.RecordedObject value ? value.getString("mode") : (String) raw;
                }
                case "jdk.Compilation" -> {
                    if (!e.getBoolean("succeded")) break;
                    String compiler = e.getString("compiler");
                    if ("c1".equals(compiler)) {
                        c1++;
                        if (e.getShort("compileLevel") == 2) limited++;
                    } else if ("c2".equals(compiler)) c2++;
                    else break;
                    workers.add(e.getThread().getId());
                }
                case "org.junit.EngineDiscovery" -> {
                    if ("main".equals(e.getThread().getJavaName()) && (discovery == null || e.getStartTime().isBefore(discovery.getStartTime()))) {
                        discovery = e;
                    }
                }
                case "jdk.ClassLoad" -> {
                    String name = e.getClass("loadedClass").getName();
                    if (suites.contains(name) && "main".equals(e.getThread().getJavaName())) {
                        loaded.merge(name, e.getStartTime(), (a, b) -> a.isBefore(b) ? a : b);
                    }
                }
            }
        }

        void verify(Path dir, String role, long pid, List<String> configs, List<String> activity) throws Exception {
            boolean j4 = "j4".equals(j4Arm(dir));
            require(version != null && version.contains(System.getProperty("java.runtime.version"))
                    && collector != null && heap != null && c1 > 0 && c2 > 0, "Missing J4 JVM proof: " + role);
            var flags = Pattern.compile("\\S+").matcher(arguments).results().map(m -> m.group()).toList();
            var overrides = flags.stream().filter(s -> s.startsWith("-XX:") && !s.startsWith("-XX:StartFlightRecording=")).toList();
            require(overrides.equals(j4 ? List.of("-XX:CICompilerCount=4") : List.of()) && (j4 ? count == 4 : count > 4),
                    "Compiler request/configuration mismatch: " + role);
            require(flags.stream().noneMatch(s -> s.startsWith("-Xms") || s.startsWith("-Xmx") || s.startsWith("-Xint"))
                    && flags.stream().filter(s -> s.startsWith("-javaagent:")).count() == (role.equals("fork") ? 1 : 0),
                    "Unexpected heap, interpreter or agent option: " + role);
            if (System.getProperty("os.name").startsWith("Windows")) {
                for (String key : List.of("user.home", "java.io.tmpdir")) {
                    require(flags.contains("-D" + key + "=" + System.getProperty(key)), "Missing volume option: " + key);
                }
            }
            if (role.equals("attach")) {
                require(flags.contains("-Dnet.bytebuddy.agent.attacher.dump="), "Missing Byte Buddy attacher option");
            } else if (!role.equals("fork")) {
                require(command.contains(" -o ") && command.contains("-Dmaven.repo.local=")
                        && !command.contains("hobl.petclinic.sequence"), "Expected natural offline Maven work");
            } else {
                var order = loaded.entrySet().stream().sorted(Map.Entry.comparingByValue()).map(Map.Entry::getKey).toList();
                require(discovery != null && "SUCCESSFUL".equals(discovery.getString("result"))
                        && "[engine:junit-jupiter]".equals(discovery.getString("uniqueId"))
                        && order.equals(Files.readAllLines(dir.resolve("suite-order.txt")))
                        && loaded.values().stream().distinct().count() == 18
                        && loaded.values().stream().allMatch(t -> !t.isBefore(discovery.getStartTime()) && t.isBefore(discovery.getEndTime())),
                        "First discovery order differs from native suite order");
                write(dir.resolve("discovery-order.txt"), order);
            }
            configs.add(role + "\t" + collector + "\t" + heap);
            activity.add(role + "\t" + pid + "\t" + count + "\t" + c1 + "\t" + c2 + "\t" + workers.size());
        }
    }

    private static long recordings(Path dir, boolean ordered) throws Exception {
        boolean qualify = j4Arm(dir) != null;
        boolean sequence = qualify && dir.getFileName().toString().startsWith("paired-R");
        var suites = qualify ? Set.copyOf(Files.readAllLines(dir.resolve("suite-order.txt"))) : Set.<String>of();
        var configs = new ArrayList<String>();
        var activity = new ArrayList<>(List.of("role\tpid\tconfigured\tc1_success\tc2_success\tworker_ids"));
        if (sequence) activity.set(0, activity.get(0) + "\tc1_level2\tcompressed_oops_mode\tattach_target");
        long forkPid = 0, attachTarget = 0;
        var roles = new HashSet<String>();
        var rows = new ArrayList<>(List.of("role\tpid\tjava_tid\tjfr_os_tid\tclass_loads\tjavac_windows\tfile"));
        try (var files = Files.newDirectoryStream(dir, "*.jfr")) {
            for (var file : files) {
                String role = null;
                var proof = qualify ? new CompilerProof() : null;
                long pid = 0, tid = 0, osTid = 0, loads = 0, javac = 0, hooks = 0;
                try (var recording = new RecordingFile(file)) {
                    while (recording.hasMoreEvents()) {
                        var event = recording.readEvent();
                        if (qualify) proof.observe(event, suites);
                        switch (event.getEventType().getName()) {
                            case "jdk.DataLoss" -> throw new IllegalStateException("JFR data loss in " + file);
                            case "jdk.JVMInformation" -> {
                                var command = event.getString("javaArguments");
                                pid = event.getLong("pid");
                                if (command.startsWith("org.codehaus.plexus.classworlds.launcher.Launcher ")) {
                                    role = command.substring(command.lastIndexOf(' ') + 1);
                                } else if (command.contains("surefirebooter-") ||
                                        command.startsWith("org.apache.maven.surefire.booter.ForkedBooter ")) {
                                    role = "fork";
                                    require(event.getString("jvmArguments").contains(AGENT), "Missing JaCoCo on Surefire");
                                }
                            }
                            case "jdk.ClassLoad" -> {
                                loads++;
                                if ((ordered || qualify) && event.getClass("loadedClass").getName().equals("hobl.order.PetClinicOrder")) hooks++;
                                var thread = event.getThread();
                                if (thread != null && "main".equals(thread.getJavaName())) {
                                    tid = thread.getJavaThreadId();
                                    osTid = thread.getOSThreadId();
                                }
                            }
                            case "jdk.MethodTrace" -> {
                                var method = event.<jdk.jfr.consumer.RecordedMethod>getValue("method");
                                if ("com.sun.tools.javac.main.JavaCompiler".equals(method.getType().getName())
                                        && "compile".equals(method.getName()) && event.getDuration().isPositive()) javac++;
                            }
                        }
                    }
                }
                // The order check covers the inherited options in the short-lived Byte Buddy JVM too.
                if (sequence) {
                    require(proof.command != null && proof.mode != null && ("j4".equals(j4Arm(dir)) || proof.count == 12),
                            "Missing J4 sequence configuration or unexpected default");
                    if (role == null) {
                        var fields = proof.command.strip().split("\\s+");
                        require(fields.length == 5 && fields[0].equals("net.bytebuddy.agent.Attacher")
                                && fields[1].equals("com.sun.tools.attach.VirtualMachine")
                                && fields[3].endsWith("byte-buddy-agent-1.18.17.jar") && fields[4].equals("false"),
                                "Unrecognized JFR in J4 sequence");
                        role = "attach";
                        attachTarget = Long.parseLong(fields[2]);
                    }
                    var gc = dir.resolve(file.getFileName().toString().replace(".jfr", ".log"));
                    require(log(gc).contains("Compressed Oops: Enabled (" + proof.mode + ")"), "Missing or inconsistent heap mode");
                }
                if (ordered) {
                    require((hooks > 0) == "fork".equals(role), "Unexpected suite hook load in " + file);
                    require(Files.size(dir.resolve(file.getFileName().toString().replace(".jfr", ".log"))) > 0, "Missing GC log");
                }
                if (role == null) continue;
                if (role.equals("fork")) forkPid = pid;
                require(roles.add(role) && tid > 0 && osTid > 0 && pid > 0, "Incomplete or duplicate JFR: " + file);
                if (role.equals("package")) require(javac > 0, "Missing javac time window in " + file);
                if (qualify) {
                    require(hooks == 0 && file.getFileName().toString().equals((role.equals("package") ? "build-" : "test-") + pid + ".jfr"),
                            "Unexpected order helper or J4 recording identity");
                    proof.verify(dir, role, pid, configs, activity);
                    if (sequence) {
                        // The observed submode belongs in the ledger, not the invariant heap settings.
                        int last = activity.size() - 1;
                        activity.set(last, activity.get(last) + "\t" + proof.limited + "\t" + proof.mode + "\t"
                                + (role.equals("attach") ? Long.toString(attachTarget) : "-"));
                    }
                } else if (System.getProperty("os.name").startsWith("Mac") && !role.equals("test")) {
                    require(Files.size(dir.resolve(role + "-" + pid + ".trace.zip")) > 0, "Missing matching CPU Counters");
                    require(Files.size(dir.resolve(role + ".counters.xml.gz")) > 0, "Missing counter export");
                }
                rows.add(role + "\t" + pid + "\t" + tid + "\t" + osTid + "\t" + loads + "\t" + javac + "\t" + file.getFileName());
            }
        }
        if (sequence) {
            require(roles.equals(Set.of("package", "test", "fork", "attach")) && attachTarget == forkPid,
                    "Expected four JFRs with Byte Buddy targeting this fork: " + roles);
        } else {
            require(roles.equals(Set.of("package", "test", "fork")), "Expected package, test and Surefire JFRs: " + roles);
        }
        write(dir.resolve("jvm-roles.tsv"), rows);
        if (qualify) {
            write(dir.resolve("j4-activity.tsv"), activity);
            write(dir.resolve("j4-config.tsv"), configs.stream().sorted().toList());
        }
        return forkPid;
    }

    public static void main(String[] args) throws Exception {
        if (args.length == 5 && args[0].equals("--prepare-order")) {
            prepareOrder(Path.of(args[1]), args[2], Path.of(args[3]), Path.of(args[4]));
            return;
        }
        require(args.length == 3 || args.length == 4, "Unexpected evidence arguments");
        Path dir = Path.of(args[0]), target = Path.of("target");
        require(Double.parseDouble(args[1]) > 0 && Double.parseDouble(args[2]) > 0, "Invalid phase times");
        var git = new ProcessBuilder("git", "rev-parse", "HEAD").start();
        String revision;
        try (var reader = git.inputReader()) { revision = reader.readLine(); }
        require(git.waitFor() == 0 && REVISION.equals(revision)
                && new ProcessBuilder("git", "diff", "--quiet", "HEAD", "--").start().waitFor() == 0,
                "Unexpected or modified PetClinic checkout");
        String clean = log(dir.resolve("maven-clean.log"));
        require(clean.contains("Apache Maven 3.10.2 (") && clean.contains("Java version: 25.0.5.1, vendor: Microsoft")
                && "25.0.5.1+2-LTS".equals(System.getProperty("java.runtime.version"))
                && "Microsoft".equals(System.getProperty("java.vendor")) && "aarch64".equals(System.getProperty("os.arch")),
                "Unexpected Maven distribution or JDK");
        String test = log(dir.resolve("maven-test.log"));
        require(test.lines().anyMatch(line -> line.contains("argLine set to -javaagent:") && line.contains(AGENT)
                && line.endsWith("jacoco.exec") && !line.contains(",")), "Expected stock JaCoCo scope");
        var suites = Pattern.compile("(?m)^\\[INFO] Running ([\\w.$]+)$").matcher(test)
                .results().map(match -> match.group(1)).toList();
        require(suites.size() == 18 && suites.stream().distinct().count() == 18, "Expected 18 distinct suites");
        write(dir.resolve("suite-order.txt"), suites);

        var factory = DocumentBuilderFactory.newInstance();
        factory.setAttribute(XMLConstants.ACCESS_EXTERNAL_DTD, "");
        factory.setFeature("http://apache.org/xml/features/nonvalidating/load-external-dtd", false);
        var parser = factory.newDocumentBuilder();
        var xpath = XPathFactory.newInstance().newXPath();
        var summary = parser.newDocument();
        var root = summary.createElement("testsuites");
        summary.appendChild(root);
        var cases = new ArrayList<String>();
        int skipped = 0;
        for (String suite : suites) {
            var report = parser.parse(target.resolve("surefire-reports/TEST-" + suite + ".xml").toFile());
            for (String key : List.of("java.runtime.version", "java.vendor", "java.home", "os.arch")) {
                String actual = xpath.evaluate("/testsuite/properties/property[@name='" + key + "']/@value", report);
                require(actual.equals(System.getProperty(key)), "Unexpected Surefire " + key + " in " + suite);
            }
            // Do not archive the DUT environment and system output embedded in raw Surefire XML.
            var suiteNode = summary.importNode(report.getDocumentElement(), false);
            root.appendChild(suiteNode);
            var tests = report.getElementsByTagName("testcase");
            for (int i = 0; i < tests.getLength(); i++) {
                var item = (Element) tests.item(i);
                require(item.getElementsByTagName("failure").getLength() == 0
                        && item.getElementsByTagName("error").getLength() == 0, "Failed test in " + suite);
                boolean skip = item.getElementsByTagName("skipped").getLength() != 0;
                var result = suiteNode.appendChild(summary.importNode(item, false));
                if (skip) {
                    skipped++;
                    result.appendChild(summary.createElement("skipped"));
                }
                cases.add((skip ? "SKIP" : "PASS") + "\t" + item.getAttribute("classname") + "\t" + item.getAttribute("name"));
            }
        }
        TransformerFactory.newInstance().newTransformer().transform(new DOMSource(summary),
                new StreamResult(dir.resolve("surefire.xml").toFile()));
        write(dir.resolve("test-order.tsv"), cases);
        write(dir.resolve("test-cases.tsv"), cases.stream().sorted().toList());
        require(cases.size() == 83 && skipped == 4 && cases.stream().distinct().count() == 83
                && test.contains("Tests run: 83, Failures: 0, Errors: 0, Skipped: 4"), "Expected 79 passed and 4 skipped");
        require(Files.size(target.resolve("jacoco.exec")) > 0, "Missing JaCoCo execution data");
        Files.copy(target.resolve("jacoco.exec"), dir.resolve("jacoco.exec"));
        Files.copy(target.resolve("site/jacoco/jacoco.xml"), dir.resolve("jacoco.xml"));
        var coverage = parser.parse(dir.resolve("jacoco.xml").toFile());
        require(xpath.evaluateExpression("/report/package/class and /report/counter[@type='LINE' and @covered>0]"
                + " and /report/counter[@type='BRANCH' and @covered>0]", coverage, Boolean.class), "Empty application coverage");
        write(dir.resolve("workload.txt"), List.of("revision=" + revision, "runtime=" + System.getProperty("java.runtime.version"),
                "vendor=" + System.getProperty("java.vendor"), "architecture=" + System.getProperty("os.arch"),
                "java_home=" + System.getProperty("java.home"), "cases=" + cases.size(), "skipped=" + skipped));
        if (j4Arm(dir) != null) {
            require(args.length == 3 && !test.contains("HOBL SUITE ORDER ")
                    && coverage.getElementsByTagName("class").getLength() == 25, "Unexpected J4 scope");
            checkSequence(dir, System.getProperty("os.name").startsWith("Windows"));
            String build = log(dir.resolve("maven-package.log"));
            require(build.contains("Compiling 30 source files") && build.contains("Compiling 20 source files")
                    && test.lines().filter(s -> s.contains("Nothing to compile")).count() == 2
                    && test.lines().filter(s -> s.matches(".* Started \\w+ in [\\d.]+ seconds .*process running for .*" )).count() == 9,
                    "Unexpected J4 build or startup workload");
            recordings(dir, false);
            String label = dir.getFileName().toString();
            if (!label.endsWith("1")) {
                String prefix = label.substring(0, label.length() - 1);
                int index = Character.digit(label.charAt(label.length() - 1), 10);
                Path previousRound = dir.resolveSibling(prefix + (index - 1));
                require(Files.readAllLines(previousRound.resolve("j4-verified.txt")).equals(List.of(
                        j4Arm(previousRound), digest(previousRound.resolve("j4-activity.tsv")))), "Missing previous J4 proof");
                Path base = dir.resolveSibling(prefix + "1");
                for (String file : List.of("j4-config.tsv", "test-order.tsv", "discovery-order.txt", "workload.txt")) {
                    require(Files.mismatch(dir.resolve(file), base.resolve(file)) == -1, "J4 control mismatch: " + file);
                }
                var previous = parser.parse(base.resolve("jacoco.xml").toFile());
                for (var report : List.of(coverage, previous)) {
                    var info = report.getElementsByTagName("sessioninfo");
                    require(info.getLength() == 1, "Expected one coverage session");
                    report.getDocumentElement().removeChild(info.item(0));
                }
                require(coverage.getDocumentElement().isEqualNode(previous.getDocumentElement()), "Application coverage changed");
            }
            write(dir.resolve("j4-verified.txt"), List.of(j4Arm(dir), digest(dir.resolve("j4-activity.tsv"))));
        } else if (args.length == 4) {
            require(coverage.getElementsByTagName("class").getLength() == 25, "Unexpected application coverage scope");
            verifyOrder(dir, args[3], test, recordings(dir, true));
        } else if (Set.of("paired-D1", "paired-D2").contains(dir.getFileName().toString())) {
            recordings(dir, false);
        }
        write(dir.resolve("phase-times.tsv"), List.of("phase\tseconds", "package\t" + args[1], "test\t" + args[2]));
    }
}
