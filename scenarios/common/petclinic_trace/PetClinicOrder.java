// Copyright (c) Microsoft. Licensed under the MIT license.
package hobl.order;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.HexFormat;
import java.util.Set;
import org.junit.jupiter.api.ClassDescriptor;
import org.junit.jupiter.api.ClassOrderer;
import org.junit.jupiter.api.ClassOrdererContext;

/** Test-only Jupiter hook. No application or method selection; nested groups keep their own order. */
public final class PetClinicOrder implements ClassOrderer {
    private static final String TABLE_SHA = "8e1148850c3b8e0f46c666d03078940d60230ba472a67aeced84a39621bb66a8";

    @Override
    public void orderClasses(ClassOrdererContext context) {
        var classes = context.getClassDescriptors();
        if (classes.size() < 2 || classes.stream().allMatch(d -> d.getTestClass().getEnclosingClass() != null)) return;
        String arm = context.getConfigurationParameter("hobl.petclinic.sequence").orElseThrow();
        if (!Set.of("A", "B").contains(arm)) throw new IllegalStateException("Invalid suite order");
        var ranks = new HashMap<String, Integer>();
        try (var input = PetClinicOrder.class.getResourceAsStream("/petclinic_order.tsv")) {
            if (input == null) throw new IllegalStateException("Missing suite order table");
            var table = new String(input.readAllBytes(), StandardCharsets.UTF_8).replace("\r\n", "\n");
            var digest = MessageDigest.getInstance("SHA-256").digest(table.getBytes(StandardCharsets.UTF_8));
            if (!HexFormat.of().formatHex(digest).equals(TABLE_SHA)) throw new IllegalStateException("Unexpected suite table");
            for (String row : table.lines().toList()) {
                String[] fields = row.split("\t", -1);
                if (fields.length != 3 || ranks.put(fields[0], Integer.valueOf(fields[arm.equals("A") ? 1 : 2])) != null)
                    throw new IllegalStateException("Duplicate or invalid suite entry");
            }
        } catch (IOException | java.security.NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
        var found = new HashSet<String>();
        for (var d : classes) if (!found.add(d.getTestClass().getName())) throw new IllegalStateException("Duplicate suite");
        if (!found.equals(ranks.keySet()) || ranks.size() != 18 || new HashSet<>(ranks.values()).size() != 18)
            throw new IllegalStateException("Expected one batch of all 18 PetClinic suites");
        classes.sort(Comparator.comparingInt((ClassDescriptor d) -> ranks.get(d.getTestClass().getName())));
        System.out.println("HOBL SUITE ORDER " + arm + " pid=" + ProcessHandle.current().pid() + " suites=" + classes.size());
    }
}
