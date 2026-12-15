#!/bin/sh
# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

# Sourced only by the isolated baseline prep and runner, never from a user profile.
set_default_jvm() {
    unset JAVA_TOOL_OPTIONS JDK_JAVA_OPTIONS _JAVA_OPTIONS JDK_JAVAC_OPTIONS \
        MAVEN_OPTS MAVEN_ARGS MAVEN_DEBUG_OPTS JVM_CONFIG_MAVEN_OPTS MAVEN_BASEDIR \
        MAVEN_CONFIG MVNW_REPOURL MVNW_VERBOSE
    export HOME="$BIN_DIR/home" TMPDIR="$BIN_DIR/tmp"
    export MAVEN_USER_HOME="$BIN_DIR/m2" MAVEN_SKIP_RC=1
    export JAVA_TOOL_OPTIONS="-Duser.home=$HOME -Djava.io.tmpdir=$TMPDIR"
    export JAVA_HOME="$BIN_DIR/jdk-25+36/Contents/Home"
    export PATH="$JAVA_HOME/bin:$PATH"

    if [ "$1" = prep ]; then
        mkdir -p "$HOME" "$TMPDIR" "$MAVEN_USER_HOME"
        check_status "Creating baseline directories"
        if [ ! -d "$BIN_DIR/jdk-25+36" ]; then
            local stage archive
            stage=$(mktemp -d "$BIN_DIR/.jdk.XXXXXX") || exit 1
            archive="$stage/jdk.tar.gz"
            curl -fsSL 'https://aka.ms/download-jdk/microsoft-jdk-25.0.0-macos-aarch64.tar.gz' -o "$archive"
            check_status "Downloading Microsoft OpenJDK 25+36 ARM64"
            printf '%s  %s\n' '564bbc735a1337579652c87336bab8281345415c70cfdbb1a583601cfb40d3e3' "$archive" | shasum -a 256 -c -
            check_status "Verifying Microsoft JDK archive"
            tar -xzf "$archive" -C "$stage"
            check_status "Extracting Microsoft JDK"
            mv "$stage/jdk-25+36" "$BIN_DIR/"
            check_status "Staging Microsoft JDK"
            rm -f "$archive"
            rmdir "$stage"
        fi
    fi

    JVM_SHA256='d8404bfbd66c9320f15cf61e20865fcdbe139631171e90072662129cdd7364ea'
    if [ ! -x "$JAVA_HOME/bin/java" ] || [ ! -d "$HOME" ] || [ ! -d "$TMPDIR" ] ||
        ! printf '%s  %s\n' "$JVM_SHA256" "$JAVA_HOME/lib/server/libjvm.dylib" | shasum -a 256 -c -; then
        log " ERROR - Missing or stale Microsoft OpenJDK 25+36 ARM64 baseline at $JAVA_HOME. Re-prep required."
        exit 1
    fi
    log "-- Verified Microsoft OpenJDK 25+36 ARM64 at $JAVA_HOME"
}
