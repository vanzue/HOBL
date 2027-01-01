#!/bin/sh
# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

LOG_DIR="/Users/Shared/hobl_data"
METRICS_FILE="$LOG_DIR/mac_spring_petclinic_results.csv"
LOG_FILE="$LOG_DIR/mac_spring_petclinic_run.log"
ROUND_LABEL=${1-}
COUNTER_ARM=${2-}
ORDER_ARM=
J4_ARM=
ABC_ARM=
ABC_SCORE=
case "$ROUND_LABEL" in
    M00|M01|M05|M09|M10|M14|M18) ABC_SCORE=1; ABC_ARM=A ;;
    M02|M06|M07|M12|M13|M17) ABC_SCORE=1; ABC_ARM=B ;;
    M03|M04|M08|M11|M15|M16) ABC_SCORE=1; ABC_ARM=C ;;
    M*) echo ' ERROR - Invalid Maven score round'; exit 1 ;;
    L1) ABC_ARM=A ;;
    L2) ABC_ARM=B ;;
    L3) ABC_ARM=C ;;
    L*) echo ' ERROR - Invalid Maven ABC round'; exit 1 ;;
    Q1|R1|R2|R5) J4_ARM=auto ;;
    Q2|R3|R4) J4_ARM=j4 ;;
esac
if [ "$#" -gt 2 ] || { [ -n "$ABC_ARM" ] && [ "$#" -ne 1 ]; }; then echo ' ERROR - Invalid arguments'; exit 1; fi
if [ -n "$COUNTER_ARM" ]; then
    case "${ROUND_LABEL}:${COUNTER_ARM}" in
        D1:bridge4|D1:bridge4-switch) ;;
        D1:order-B|D4:order-B) ORDER_ARM=B ;;
        D2:order-A|D3:order-A) ORDER_ARM=A ;;
        *) echo ' ERROR - Invalid counter arm'; exit 1 ;;
    esac
fi

# Create log directory if it doesn't exist
if [ ! -d "$LOG_DIR" ]; then
    mkdir -p "$LOG_DIR"
fi

log() {
    echo "$1"
    echo "$1" >> "$LOG_FILE"
}

# Helper function for error checking
check_status() {
    if [ $? -ne 0 ]; then
        log " ERROR - $1 failed"
        exit 1
    fi
    log "✓ $1 successful"
}

# Helper function to verify command exists
check_command() {
    if command -v "$1" >/dev/null 2>&1; then
        log "✓ $1 is available"
        return 0
    else
        log " ERROR - $1 is not available"
        return 1
    fi
}

# Helper function to parse time output and calculate cputime
# Args: $1 = time log file, $2 = phase name prefix (e.g., "build" or "test")
# Sets: <prefix>_real, <prefix>_user, <prefix>_sys, <prefix>_cputime
#
# Time metrics explained:
#   Real - Wall clock time from start to finish of the call. This is all elapsed time
#          including time slices used by other processes and time the process spends
#          blocked (for example if it is waiting for I/O to complete).
#
#   User - The amount of CPU time spent in user-mode code (outside the kernel) within
#          the process. This is only actual CPU time used in executing the process.
#          Other processes and time the process spends blocked do not count towards
#          this figure.
#
#   Sys  - The amount of CPU time spent in the kernel within the process. This means
#          executing CPU time spent in system calls within the kernel, as opposed to
#          library code, which is still running in user-space. Like 'user', this is
#          only CPU time used by the process.
#
#   User+Sys (cputime) - How much actual CPU time your process used. Note that this is
#          across all CPUs, so if the process has multiple threads on a multi-processor
#          system, it could potentially exceed the wall clock time reported by 'Real'.
#          These figures include the 'User' and 'Sys' time of all child processes when
#          they could have been collected (e.g., by wait(2) or waitpid(2)).
#
parse_time_output() {
    local time_file="$1"
    local prefix="$2"
    
    if [ ! -f "$time_file" ]; then
        log " ERROR - Time log file not found: $time_file"
        return 1
    fi
    
    # Parse the -p format output (real, user, sys on separate lines)
    local real_val=$(grep "^real" "$time_file" | awk '{print $2}')
    local user_val=$(grep "^user" "$time_file" | awk '{print $2}')
    local sys_val=$(grep "^sys" "$time_file" | awk '{print $2}')
    
    # Calculate cputime = user + sys
    local cputime=$(echo "$user_val + $sys_val" | bc)
    
    # Export values using eval for dynamic variable names
    eval "${prefix}_real=$real_val"
    eval "${prefix}_user=$user_val"
    eval "${prefix}_sys=$sys_val"
    eval "${prefix}_cputime=$cputime"
    
    log "✓ Parsed $prefix phase: real=${real_val}s, user=${user_val}s, sys=${sys_val}s, cputime=${cputime}s"
}

echo "-- mac_spring_petclinic_run.sh started $(date)" > "$LOG_FILE"
log "-- spring_petclinic run started"

# Source profile
if [ -f ~/.zprofile ]; then
    source ~/.zprofile
    check_status "Loading profile"
fi

RESOURCES=$(cd "$(dirname "$0")" && pwd) || exit 1
export JAVA_HOME="$RESOURCES/jdk/Contents/Home"
export PATH="$JAVA_HOME/bin:$PATH"

# Verify required commands are available
log "-- Verifying required commands"
check_command "java" || exit 1

# Set BIN_DIR to /Users/Shared/hobl_bin
BIN_DIR="/Users/Shared/hobl_bin"

log "-- Changing directory to: $BIN_DIR/spring-petclinic"

# Change to spring-petclinic directory
if [ ! -d "$BIN_DIR/spring-petclinic" ]; then
    log " ERROR - Spring Pet Clinic directory not found: $BIN_DIR/spring-petclinic"
    log "Please run mac_spring_petclinic_prep.sh first"
    exit 1
fi

cd $BIN_DIR/spring-petclinic || {
    log " ERROR - Failed to change to $BIN_DIR/spring-petclinic"
    exit 1
}
log "✓ Current directory: $(pwd)"

# Verify Maven wrapper exists
if [ ! -f "./mvnw" ]; then
    log " ERROR - Maven wrapper (mvnw) not found"
    exit 1
fi
log "✓ Maven wrapper found"

save_power() {
    local reading
    reading=$(pmset -g batt) || exit 1
    printf '%s\t%s\n%s\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$1" "$reading" >> "$ROUND_DIR/power.txt" || exit 1
    if ! printf '%s\n' "$reading" | grep -q "Now drawing from 'AC Power'" ||
            printf '%s\n' "$reading" | grep -qi 'discharging'; then
        log " ERROR - $ROUND_LABEL $1 requires AC power; observed $reading"
        exit 1
    fi
    log "Paired $ROUND_LABEL $1 power: $reading"
}

run_timed() {
    local phase="$1"
    shift
    if [ -n "$ABC_SCORE" ]; then
        "$@"
    elif [ -n "$ABC_ARM" ]; then
        JAVA_TOOL_OPTIONS="-XX:StartFlightRecording=settings=$RESOURCES/maven-abc.jfc,filename=$ROUND_DIR/$phase-%p.jfr,dumponexit=true -Xlog:jfr+startup=off" "$@"
    elif [ -n "$J4_ARM" ]; then
        # Only the timed Maven commands and their children (Surefire and Byte Buddy) inherit this change.
        local opts="-XX:StartFlightRecording=settings=$RESOURCES/concurrency.jfc,filename=$ROUND_DIR/$phase-%p.jfr,dumponexit=true,paired=true -Xlog:jfr+startup=off"
        opts="$opts -Xlog:gc+init,gc+task,safepoint:file=$ROUND_DIR/$phase-%p.log:utc,uptimenanos,pid,tid,level,tags:filecount=0"
        if [ "$J4_ARM" = j4 ]; then opts="$opts -XX:CICompilerCount=4"; fi
        JAVA_TOOL_OPTIONS="$opts" "$@"
    elif [ "$COUNTER_ARM" = bridge4-switch ]; then
        /usr/bin/python3 -B "$RESOURCES/petclinic_bridge4.py" "$ROUND_DIR" "switch-$phase" "$@"
    elif [ "$COUNTER_ARM" = bridge4 ]; then
        /usr/bin/python3 -B "$RESOURCES/petclinic_bridge4.py" "$ROUND_DIR" "$phase" "$@"
    elif [ "$ROUND_LABEL" = D1 ] || [ -n "$ORDER_ARM" ]; then
        /usr/bin/python3 "$RESOURCES/petclinic_counters.py" "$ROUND_DIR" "$phase" "$@"
    else
        "$@"
    fi
}

if [ -n "$ROUND_LABEL" ]; then
    case "$ROUND_LABEL" in
        S[1-5]|D1|Q1|Q2|R[1-5]|L[1-3]|M0[0-9]|M1[0-8]) ;;
        D[2-4]) [ -n "$ORDER_ARM" ] || exit 1 ;;
        *) log " ERROR - Invalid paired round"; exit 1 ;;
    esac
    if [ -n "${JAVA_TOOL_OPTIONS}${_JAVA_OPTIONS}${JDK_JAVA_OPTIONS}${MAVEN_OPTS}${MAVEN_ARGS}${MAVEN_EXT_CLASS_PATH}" ]; then
        log " ERROR - Unexpected JVM or Maven overrides in paired run"
        exit 1
    fi
    export MAVEN_SKIP_RC=1
    ROUND_DIR="$LOG_DIR/paired-$ROUND_LABEL"
    mkdir "$ROUND_DIR" || exit 1
    pmset -g custom > "$ROUND_DIR/power-settings.txt" || exit 1
    if ! awk '
        $2 == "Power:" { ac = ($1 == "AC") }
        ac && $1 ~ /^(lowpowermode|highpowermode|powermode)$/ && $2 != 0 { exit 1 }
    ' "$ROUND_DIR/power-settings.txt"; then
        log " ERROR - Paired run requires automatic AC power mode; see power-settings.txt"
        exit 1
    fi
    if [ -n "$COUNTER_ARM" ]; then
        # No online prep, checkout changes, alternative agent, or fallback to the guided template.
        if [ -n "${H1_WATCH_DIR-}" ] || [ "$(git rev-parse HEAD)" != 1a87d2987d2cb7bd4247859db286b068cad1c40c ] ||
                ! git diff --quiet HEAD --; then
            log ' ERROR - Counter or order diagnostic needs the unchanged application without H1'
            exit 1
        fi
        trap 'pmset -g custom > "$ROUND_DIR/power-settings-end.txt"; pmset -g batt > "$ROUND_DIR/power-end.txt"' EXIT
    fi
    if [ -n "$ABC_ARM" ]; then
        [ -s "$RESOURCES/MavenAbc.java" ] && [ -z "${H1_WATCH_DIR-}" ] || exit 1
        if [ -n "$ABC_SCORE" ]; then
            # Load once before clean. Missing clock is explicit; never launch a date process around test.
            ABC_CLOCK=
            if zmodload zsh/datetime 2>/dev/null && [ -n "${EPOCHREALTIME-}" ]; then ABC_CLOCK=1; fi
            if [ "$ROUND_LABEL" != M00 ]; then
                previous=$(printf 'M%02d' "$((10#${ROUND_LABEL#M} - 1))") || exit 1
                [ -s "$LOG_DIR/paired-$previous/abc-scored.txt" ] || exit 1
            fi
        else
            [ -s "$RESOURCES/maven-abc.jfc" ] || exit 1
        fi
        [ "$(git rev-parse HEAD)" = 1a87d2987d2cb7bd4247859db286b068cad1c40c ] && git diff --quiet HEAD -- || exit 1
        [ "$(git rev-parse --is-shallow-repository)" = false ] && [ "$(git rev-list --count HEAD)" = 1054 ] || exit 1
        case "$ROUND_LABEL" in
            L2|L3) [ -s "$LOG_DIR/paired-L$((${ROUND_LABEL#L} - 1))/abc-verified.txt" ] || exit 1 ;;
        esac
    fi
    if [ -n "$J4_ARM" ]; then
        [ -s "$RESOURCES/concurrency.jfc" ] && [ -z "${H1_WATCH_DIR-}" ] || exit 1
        [ "$(git rev-parse HEAD)" = 1a87d2987d2cb7bd4247859db286b068cad1c40c ] && git diff --quiet HEAD -- || exit 1
        case "$ROUND_LABEL" in
            Q2|R[2-5])
                previous="${ROUND_LABEL%?}$((${ROUND_LABEL#?} - 1))"
                [ -s "$LOG_DIR/paired-$previous/j4-verified.txt" ] || exit 1 ;;
        esac
    fi
    save_power before
    if [ -n "$ORDER_ARM" ]; then
        [ "$(/usr/sbin/sysctl -n hw.model)" = 'Mac17,9' ] || exit 1
        "$JAVA_HOME/bin/java" "$RESOURCES/PetClinicEvidence.java" --prepare-order "$ROUND_DIR" "$ORDER_ARM" "$BIN_DIR/m2-spring-petclinic" "$RESOURCES" || exit 1
    fi
fi

log "-- Cleaning previous build"
# Redirect Maven output to a per-phase log under hobl_data so it is preserved
# in the results share. Without redirection, stdout goes only to the RPC
# buffer and is lost on RPC timeout.
MAVEN_CLEAN_LOG="$LOG_DIR/mac_spring_petclinic_maven_clean.log"
log "-- Maven clean output: $MAVEN_CLEAN_LOG"
./mvnw ${ROUND_LABEL:+-V} ${J4_ARM:+-o} ${ABC_ARM:+-o} -Dmaven.repo.local=$BIN_DIR/m2-spring-petclinic clean > "$MAVEN_CLEAN_LOG" 2>&1
check_status "Maven clean"
if [ -n "$ABC_ARM" ] && [ -e target ]; then log ' ERROR - Stale target after clean'; exit 1; fi

abc_evidence() {
    "$JAVA_HOME/bin/java" "$RESOURCES/MavenAbc.java" "$1" "$ROUND_DIR" "$BIN_DIR/m2-spring-petclinic" >> "$LOG_FILE" 2>&1 || exit 1
}

log "-- spring_petclinic build started"

MAVEN_BUILD_LOG="$LOG_DIR/mac_spring_petclinic_maven_build.log"
log "-- Maven build output: $MAVEN_BUILD_LOG"
run_timed build /usr/bin/time -p -o "$LOG_DIR/mac_spring_petclinic_build_time.log" ./mvnw -o -Dmaven.repo.local=$BIN_DIR/m2-spring-petclinic -DskipTests package > "$MAVEN_BUILD_LOG" 2>&1
check_status "Maven package (build)"

# Parse build phase timing
parse_time_output "$LOG_DIR/mac_spring_petclinic_build_time.log" "build"

log "-- spring_petclinic build ended"
if [ -n "$ABC_ARM" ] && [ -z "$ABC_SCORE" ]; then abc_evidence package; fi

log "-- spring_petclinic tests started"

MAVEN_TEST_LOG="$LOG_DIR/mac_spring_petclinic_maven_test.log"
log "-- Maven test output: $MAVEN_TEST_LOG"
# Supply the complete goal vector. Appending test to a direct invocation would run tests twice.
set -- test
if [ -n "$ORDER_ARM" ]; then
    set -- "-Dmaven.test.additionalClasspath=$ROUND_DIR/order-classes" \
        '-Djunit.jupiter.testclass.order.default=hobl.order.PetClinicOrder' "-Dhobl.petclinic.sequence=$ORDER_ARM" test
elif [ -n "$ABC_ARM" ]; then
    surefire='org.apache.maven.plugins:maven-surefire-plugin:3.6.1:test@default-test'
    case "$ABC_ARM" in
        A) set -- test ;;
        B) set -- process-test-classes "$surefire" ;;
        C) set -- 'org.jacoco:jacoco-maven-plugin:0.8.16:prepare-agent@default' "$surefire" ;;
        *) exit 1 ;;
    esac
fi
if [ -n "$ABC_SCORE" ]; then abc_before=${ABC_CLOCK:+$EPOCHREALTIME}; fi
run_timed test /usr/bin/time -p -o "$LOG_DIR/mac_spring_petclinic_test_time.log" ./mvnw -o -Dmaven.repo.local=$BIN_DIR/m2-spring-petclinic "$@" > "$MAVEN_TEST_LOG" 2>&1
test_rc=$?
if [ -n "$ABC_SCORE" ]; then abc_after=${ABC_CLOCK:+$EPOCHREALTIME}; fi
if [ "$test_rc" -ne 0 ]; then log ' ERROR - Maven test failed'; exit 1; fi
log '✓ Maven test successful'

# Parse test phase timing
parse_time_output "$LOG_DIR/mac_spring_petclinic_test_time.log" "test"

log "-- spring_petclinic tests completed"

if [ -n "$ROUND_LABEL" ]; then
    save_power after
    if [ -n "$ABC_SCORE" ]; then
        printf '%s\n' -o "-Dmaven.repo.local=$BIN_DIR/m2-spring-petclinic" -DskipTests package > "$ROUND_DIR/abc-package-argv.txt" || exit 1
        printf '%s\n' -o "-Dmaven.repo.local=$BIN_DIR/m2-spring-petclinic" "$@" > "$ROUND_DIR/abc-test-argv.txt" || exit 1
        printf 'epoch_s\t%s\t%s\n' "${abc_before:-NA}" "${abc_after:-NA}" > "$ROUND_DIR/abc-clock.tsv" || exit 1
    elif [ -n "$ABC_ARM" ]; then
        abc_evidence test
    fi
    if [ -n "$J4_ARM$ABC_ARM" ]; then
        pmset -g custom > "$ROUND_DIR/power-settings-end.txt" || exit 1
        cmp -s "$ROUND_DIR/power-settings.txt" "$ROUND_DIR/power-settings-end.txt" || exit 1
    fi
    cp "$MAVEN_CLEAN_LOG" "$ROUND_DIR/maven-clean.log" || exit 1
    cp "$MAVEN_BUILD_LOG" "$ROUND_DIR/maven-package.log" || exit 1
    cp "$MAVEN_TEST_LOG" "$ROUND_DIR/maven-test.log" || exit 1
    ./mvnw -o -Dmaven.repo.local=$BIN_DIR/m2-spring-petclinic org.jacoco:jacoco-maven-plugin:0.8.16:report > "$ROUND_DIR/jacoco-report.log" 2>&1
    check_status "Offline JaCoCo reporting"
    set -- "$ROUND_DIR" "$build_real" "$test_real"
    if [ -n "$ORDER_ARM" ]; then set -- "$@" "$ORDER_ARM"; fi
    "$JAVA_HOME/bin/java" "$RESOURCES/PetClinicEvidence.java" "$@" >> "$LOG_FILE" 2>&1
    check_status "Paired evidence"
    if [ -n "$ABC_SCORE" ]; then
        abc_evidence score
        [ -s "$ROUND_DIR/abc-scored.txt" ] || exit 1
        log "MAVEN SCORE VERIFIED $ROUND_LABEL $ABC_ARM"
    elif [ -n "$ABC_ARM" ]; then
        abc_evidence verify
        [ -s "$ROUND_DIR/abc-verified.txt" ] || exit 1
        log "MAVEN ABC VERIFIED $ROUND_LABEL $ABC_ARM"
    elif [ -n "$J4_ARM" ]; then
        [ -s "$ROUND_DIR/j4-verified.txt" ] || exit 1
        log "J4 VERIFIED $ROUND_LABEL $J4_ARM"
    elif [ -n "$ORDER_ARM" ]; then
        [ -s "$ROUND_DIR/order-verified.txt" ] || exit 1
        log "ORDER VERIFIED $ROUND_LABEL $ORDER_ARM"
    elif [ -n "$COUNTER_ARM" ]; then
        /usr/bin/python3 -B "$RESOURCES/petclinic_bridge4.py" "$ROUND_DIR" check >> "$LOG_FILE" 2>&1
        check_status 'Bridge4 archive check'
        log 'BRIDGE4 ARCHIVED D1'
    fi
fi

# ============================================================================
# Calculate scenario_runtime and save metrics
# ============================================================================
# Use real (wall clock) time for scenario_runtime as it represents actual elapsed time
scenario_runtime=$(echo "$build_real + $test_real" | bc)

log ""
log "========================================"
log "Spring Pet Clinic Metrics Summary"
log "========================================"
log "Build Phase: real=${build_real}s, user=${build_user}s, sys=${build_sys}s, cputime=${build_cputime}s"
log "Test Phase:  real=${test_real}s, user=${test_user}s, sys=${test_sys}s, cputime=${test_cputime}s"
log "scenario_runtime (total real time): ${scenario_runtime}s"
log "========================================"

# Write metrics CSV file (key,value format)
cat > "$METRICS_FILE" << EOF
scenario_runtime,$scenario_runtime
build_real,$build_real
build_user,$build_user
build_sys,$build_sys
build_cputime,$build_cputime
test_real,$test_real
test_user,$test_user
test_sys,$test_sys
test_cputime,$test_cputime
EOF

if [ -n "$ROUND_LABEL" ]; then
    printf 'build_time,%s\ntest_time,%s\n' "$build_real" "$test_real" >> "$METRICS_FILE" || exit 1
    log "PAIRED VALID $ROUND_LABEL"
fi

log "✓ Metrics saved to: $METRICS_FILE"

exit 0