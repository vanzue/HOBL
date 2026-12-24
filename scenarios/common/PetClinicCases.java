// Copyright (c) Microsoft. All rights reserved.
// Licensed under the MIT license. See LICENSE file in the project root for full license information.

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.regex.Pattern;
import javax.xml.parsers.DocumentBuilderFactory;
import javax.xml.xpath.XPathFactory;
import org.w3c.dom.Element;

// Lab only. Run from the application checkout after scoring, before the next clean.
// Export test identities, not arbitrary properties or console output from Surefire XML.
public class PetClinicCases {
    static void require(boolean ok, String message) {
        if (!ok) throw new IllegalStateException(" ERROR - " + message);
    }

    public static void main(String[] args) throws Exception {
        String label = args[1];
        require(label.matches("S[1-9][0-9]*"), "Invalid run label");
        require(Double.parseDouble(args[3]) > 0 && Double.parseDouble(args[4]) > 0, "Invalid times");
        Path out = Files.createDirectory(Path.of(args[0], "cases-" + label));
        Path target = Path.of("target");
        var git = new ProcessBuilder("git", "status", "--porcelain", "--untracked-files=all").start();
        require(git.getInputStream().readAllBytes().length == 0 && git.waitFor() == 0, "Modified checkout");
        String wrapper = Files.readString(Path.of(".mvn/wrapper/maven-wrapper.properties"));
        require(wrapper.contains("/apache-maven-3.10.2-bin.zip"), "Unexpected Maven distribution");
        String test = Files.readString(Path.of(args[2])).replaceAll("\u001b\\[[;\\d]*m", "");
        require(test.contains("Tests run: 83, Failures: 0, Errors: 0, Skipped: 4") &&
                test.contains("surefire:3.6.1:test") && test.lines().anyMatch(x ->
                x.contains("argLine set to -javaagent:") && x.contains("org.jacoco.agent-0.8.16-runtime.jar=destfile=")
                && x.endsWith("jacoco.exec") && !x.contains(",")), "Unexpected Maven test configuration");
        var suites = Pattern.compile("(?m)^\\[INFO] Running ([\\w.$]+)$").matcher(test)
                .results().map(m -> m.group(1)).toList();
        require(suites.size() == 18 && suites.stream().distinct().count() == 18, "Unexpected suite count");
        var factory = DocumentBuilderFactory.newInstance();
        factory.setFeature("http://apache.org/xml/features/disallow-doctype-decl", true);
        var parser = factory.newDocumentBuilder();
        var xpath = XPathFactory.newInstance().newXPath();
        var cases = new ArrayList<String>();
        boolean rebuilt = args.length == 6;
        String vendor = rebuilt && !args[5].equals("R") ? "PetClinicLab" : "Microsoft";
        var runtime = rebuilt ? List.of("java.runtime.version", "java.vendor", "os.arch", "java.vendor.version", "java.vm.info", "java.home")
                : List.of("java.runtime.version", "java.vendor", "os.arch");
        if (rebuilt) {
            require(List.of("R", "A", "B").contains(args[5]) && System.getProperty("java.vm.info").contains("sharing")
                    && Path.of(System.getProperty("java.home")).equals(Path.of(System.getenv("JAVA_HOME"))),
                    "Unexpected image or CDS not active");
        }
        require("25.0.5.1+2-LTS".equals(System.getProperty("java.runtime.version")) &&
                vendor.equals(System.getProperty("java.vendor")) && "aarch64".equals(System.getProperty("os.arch")),
                "Unexpected Java runtime");
        for (String suite : suites) {
            var xml = parser.parse(target.resolve("surefire-reports/TEST-" + suite + ".xml").toFile());
            for (String key : runtime) {
                String value = xpath.evaluate("/testsuite/properties/property[@name='" + key + "']/@value", xml);
                require(value.equals(System.getProperty(key)), "Unexpected fork " + key + " in " + suite);
            }
            var tests = xml.getElementsByTagName("testcase");
            for (int i = 0; i < tests.getLength(); ++i) {
                var item = (Element) tests.item(i);
                require(item.getElementsByTagName("error").getLength() + item.getElementsByTagName("failure").getLength() == 0,
                        "Failed test in " + suite);
                boolean skip = item.getElementsByTagName("skipped").getLength() != 0;
                cases.add((skip ? "SKIP" : "PASS") + "\t" + item.getAttribute("classname") + "\t" + item.getAttribute("name"));
            }
        }
        require(cases.size() == 83 && cases.stream().distinct().count() == 83 &&
                cases.stream().filter(x -> x.startsWith("SKIP\t")).count() == 4, "Unexpected test results");
        require(Files.size(target.resolve("jacoco.exec")) > 0, "Missing coverage");
        Files.copy(target.resolve("jacoco.exec"), out.resolve("jacoco.exec"));
        Files.write(out.resolve("test-order.tsv"), cases);
        Files.write(out.resolve("test-cases.tsv"), cases.stream().sorted().toList());
        Files.write(out.resolve("fork.txt"), runtime.stream().map(k -> k + "=" + System.getProperty(k)).toList());
        Files.writeString(out.resolve("times.tsv"), "package\ttest\n" + args[3] + "\t" + args[4] + "\n");
        System.out.println("CASES VALID " + label);
    }
}
