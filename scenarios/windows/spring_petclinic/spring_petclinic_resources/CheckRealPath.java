// Copyright (c) Microsoft. All rights reserved.
// Licensed under the MIT license. See LICENSE file in the project root for full license information.

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.NoSuchFileException;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

// Untimed preflight on the actual, isolated Maven repository. No cache files are written.
public class CheckRealPath {
    public static void main(String[] args) throws Exception {
        Path root = Path.of(args[0]);
        List<String> rows = new ArrayList<>();
        int aliases = 0;
        try (var stream = Files.walk(root)) {
            for (Path file : stream.sorted().toList()) {
                if (Files.isSymbolicLink(file) || (!Files.isRegularFile(file) && !Files.isDirectory(file))) {
                    throw new IOException("Unsupported repository entry: " + file);
                }
                String actual = file.toRealPath().toString();
                rows.add(actual + "\t" + file.toRealPath(LinkOption.NOFOLLOW_LINKS));
                if (file.equals(root)) continue;
                Path alias = file.resolveSibling(file.getFileName().toString().toUpperCase(Locale.ROOT));
                if (!alias.toString().equals(file.toString()) && Files.exists(alias)) {
                    rows.add("case\t" + alias.toRealPath());
                    aliases++;
                }
                rows.add("dot\t" + file.getParent().resolve(".").resolve(file.getFileName()).toRealPath());
            }
        }
        if (rows.size() < 100 || aliases == 0) throw new AssertionError("Insufficient test inputs");
        try {
            root.resolve("__petclinic_ab_missing_file__").toRealPath();
            throw new AssertionError("Expected a missing file");
        } catch (NoSuchFileException expected) {
            rows.add(expected.getClass().getName());
        }
        Files.write(Path.of(args[1]), rows, StandardOpenOption.CREATE_NEW);
        System.out.println("CHECKED paths=" + rows.size() + " aliases=" + aliases);
    }
}
