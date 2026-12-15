// Copyright (c) Microsoft. All rights reserved.
// Licensed under the MIT license. See LICENSE file in the project root for full license information.

import com.sun.management.HotSpotDiagnosticMXBean;
import com.sun.management.VMOption;
import java.lang.management.ManagementFactory;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.regex.Pattern;
import javax.xml.XMLConstants;
import javax.xml.parsers.DocumentBuilderFactory;
import javax.xml.xpath.XPathFactory;
import org.w3c.dom.Element;

// Run in source-file mode after both timers stop. No agent or listener is added to Maven or Surefire.
public class PetClinicBaseline {
    private static final List<String> PROPERTIES = List.of("java.home", "java.vendor", "java.runtime.version",
            "os.arch", "user.home", "java.io.tmpdir");

    private static void require(boolean valid, String message) {
        if (!valid) throw new IllegalStateException(" ERROR - " + message);
    }

    private static void writeLines(Path file, List<String> lines) throws java.io.IOException {
        // Use identical line endings so inventories can be compared byte for byte across platforms.
        Files.writeString(file, String.join("\n", lines) + "\n");
    }

    private static String checkRuntime(Path dir) throws Exception {
        String options = "-Duser.home=" + System.getProperty("user.home")
                + " -Djava.io.tmpdir=" + System.getProperty("java.io.tmpdir");
        require("Microsoft".equals(System.getProperty("java.vendor"))
                && "25+36-LTS".equals(System.getProperty("java.runtime.version"))
                && "aarch64".equals(System.getProperty("os.arch"))
                && System.getProperty("java.home").equals(System.getenv("JAVA_HOME"))
                && options.equals(System.getenv("JAVA_TOOL_OPTIONS")), "Unexpected baseline JVM or options");
        String version = Files.readString(dir.resolve("maven-clean.log"));
        require(version.contains("Apache Maven 3.10.2 (")
                && version.contains("Java version: 25, vendor: Microsoft, runtime: " + System.getProperty("java.home")),
                "Wrong Maven distribution or launcher JVM");

        var lines = new ArrayList<String>();
        for (String key : PROPERTIES) lines.add(key + "=" + System.getProperty(key));
        lines.add("JAVA_TOOL_OPTIONS=" + options);
        lines.add("# Untimed JVM, same JDK and environment; not a recording of the Maven processes");
        var vm = ManagementFactory.getPlatformMXBean(HotSpotDiagnosticMXBean.class);
        for (String name : List.of("TieredCompilation", "TieredStopAtLevel", "CICompilerCount", "UseG1GC",
                "UseParallelGC", "UseSerialGC", "ParallelGCThreads", "ConcGCThreads", "FlightRecorder")) {
            var flag = vm.getVMOption(name);
            require(flag.getOrigin() == VMOption.Origin.DEFAULT || flag.getOrigin() == VMOption.Origin.ERGONOMIC,
                    "Non-default JVM flag: " + name);
            lines.add(name + "=" + flag.getValue() + " (" + flag.getOrigin() + ")");
        }
        writeLines(dir.resolve("jvm.txt"), lines);
        return options;
    }

    private static String checkLaunch(Path log, String options, int launches) throws Exception {
        String text = Files.readString(log);
        var pickedUp = text.lines().filter(line -> line.contains("Picked up ")).toList();
        require(pickedUp.size() == launches && pickedUp.stream().allMatch(
                line -> line.equals("Picked up JAVA_TOOL_OPTIONS: " + options)), "Unexpected JVM options in " + log);
        return text;
    }

    public static void main(String[] args) throws Exception {
        Path dir = Path.of(args[0]);
        require(Double.parseDouble(args[1]) > 0 && Double.parseDouble(args[2]) > 0, "Invalid phase times");
        String options = checkRuntime(dir);
        checkLaunch(dir.resolve("maven-package.log"), options, 1);
        String test = checkLaunch(dir.resolve("maven-test.log"), options, 2);
        require(test.contains("spring-boot:4.2.0:build-info") && test.lines().anyMatch(line ->
                line.contains("argLine set to -javaagent:") && line.contains("org.jacoco.agent-0.8.16-runtime.jar=destfile=")
                && line.endsWith("jacoco.exec") && !line.contains(",")), "Unexpected Spring Boot or JaCoCo workload");

        Path target = Path.of("target");
        Files.copy(target.resolve("jacoco.exec"), dir.resolve("jacoco.exec"));
        Files.copy(target.resolve("site/jacoco/jacoco.xml"), dir.resolve("jacoco.xml"));
        var factory = DocumentBuilderFactory.newInstance();
        factory.setAttribute(XMLConstants.ACCESS_EXTERNAL_DTD, "");
        factory.setFeature("http://apache.org/xml/features/nonvalidating/load-external-dtd", false);
        var parser = factory.newDocumentBuilder();
        var xpath = XPathFactory.newInstance().newXPath();
        var suites = Pattern.compile("(?m)^\\[INFO] Running ([\\w.$]+)$").matcher(test)
                .results().map(match -> match.group(1)).toList();
        writeLines(dir.resolve("suite-order.txt"), suites);
        var cases = new ArrayList<String>();
        int skipped = 0;
        for (String suite : suites) {
            var report = parser.parse(target.resolve("surefire-reports/TEST-" + suite + ".xml").toFile());
            for (String key : PROPERTIES) {
                String actual = xpath.evaluate("/testsuite/properties/property[@name='" + key + "']/@value", report);
                require(actual.equals(System.getProperty(key)), "Unexpected Surefire " + key + " in " + suite);
            }
            var tests = report.getElementsByTagName("testcase");
            for (int i = 0; i < tests.getLength(); i++) {
                var item = (Element) tests.item(i);
                require(item.getElementsByTagName("failure").getLength() == 0
                        && item.getElementsByTagName("error").getLength() == 0, "Failed test in " + suite);
                boolean skip = item.getElementsByTagName("skipped").getLength() != 0;
                if (skip) skipped++;
                cases.add((skip ? "SKIP" : "PASS") + "\t" + item.getAttribute("classname")
                        + "\t" + item.getAttribute("name"));
            }
        }
        writeLines(dir.resolve("test-order.tsv"), cases);
        writeLines(dir.resolve("test-cases.tsv"), cases.stream().sorted().toList());
        require(cases.size() == 83 && skipped == 4 && cases.stream().distinct().count() == 83
                && test.contains("Tests run: 83, Failures: 0, Errors: 0, Skipped: 4"), "Expected 79 passed and 4 skipped");
        var coverage = parser.parse(dir.resolve("jacoco.xml").toFile());
        require(xpath.evaluateExpression("count(/report/package/class) = 25"
                + " and /report/counter[@type='LINE' and @covered='312' and @missed='29']"
                + " and /report/counter[@type='BRANCH' and @covered='100' and @missed='22']",
                coverage, Boolean.class), "Unexpected application coverage");
        writeLines(dir.resolve("phase-times.tsv"), List.of("phase\tseconds", "package\t" + args[1], "test\t" + args[2]));
    }
}
