// Copyright (c) Microsoft. All rights reserved.
// Licensed under the MIT license. See LICENSE file in the project root for full license information.

import java.nio.file.Files;
import java.nio.file.Path;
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

    private static void recordings(Path dir) throws Exception {
        var roles = new HashSet<String>();
        var rows = new ArrayList<>(List.of("role\tpid\tjava_tid\tjfr_os_tid\tclass_loads\tjavac_windows\tfile"));
        try (var files = Files.newDirectoryStream(dir, "*.jfr")) {
            for (var file : files) {
                String role = null;
                long pid = 0, tid = 0, osTid = 0, loads = 0, javac = 0;
                try (var recording = new RecordingFile(file)) {
                    while (recording.hasMoreEvents()) {
                        var event = recording.readEvent();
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
                // Byte Buddy also starts a Java helper; it cannot substitute for the test fork.
                if (role == null) continue;
                require(roles.add(role) && tid > 0 && osTid > 0 && pid > 0, "Incomplete or duplicate JFR: " + file);
                if (role.equals("package")) require(javac > 0, "Missing javac time window in " + file);
                if (System.getProperty("os.name").startsWith("Mac") && !role.equals("test")) {
                    require(Files.size(dir.resolve(role + "-" + pid + ".trace.zip")) > 0, "Missing matching CPU Counters");
                    require(Files.size(dir.resolve(role + ".counters.xml.gz")) > 0, "Missing counter export");
                }
                rows.add(role + "\t" + pid + "\t" + tid + "\t" + osTid + "\t" + loads + "\t" + javac + "\t" + file.getFileName());
            }
        }
        require(roles.equals(Set.of("package", "test", "fork")), "Expected package, test and Surefire JFRs: " + roles);
        write(dir.resolve("jvm-roles.tsv"), rows);
    }

    public static void main(String[] args) throws Exception {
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
        if (Set.of("paired-D1", "paired-D2").contains(dir.getFileName().toString())) recordings(dir);
        write(dir.resolve("workload.txt"), List.of("revision=" + revision, "runtime=" + System.getProperty("java.runtime.version"),
                "vendor=" + System.getProperty("java.vendor"), "architecture=" + System.getProperty("os.arch"),
                "java_home=" + System.getProperty("java.home"), "cases=" + cases.size(), "skipped=" + skipped));
        write(dir.resolve("phase-times.tsv"), List.of("phase\tseconds", "package\t" + args[1], "test\t" + args[2]));
    }
}
