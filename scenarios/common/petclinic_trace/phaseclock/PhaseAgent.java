import java.lang.instrument.*;
import java.security.ProtectionDomain;
import java.util.*;
import hobl.phase.PhaseHook;
import org.objectweb.asm.*;

public final class PhaseAgent implements ClassFileTransformer, Opcodes {
    private static final String HIBERNATE = "org.hibernate.boot.internal.SessionFactoryBuilderImpl";
    private static final String CONTEXT = "org/springframework/test/context/cache/DefaultCacheAwareContextLoaderDelegate";
    private static final String PROXY = "org/hibernate/proxy/pojo/bytebuddy/ByteBuddyProxyHelper";
    private static final String OPTIMIZER = "org/hibernate/bytecode/internal/bytebuddy/BytecodeProviderImpl";
    private final Map<String, Set<String>> methods = new HashMap<>();
    private void watch(String owner, String names) {
        methods.put(owner.replace('.', '/'), Set.of(names.split(" ")));
    }
    private PhaseAgent(boolean fork) {
        if (fork) {
            if (Boolean.getBoolean("hobl.hibernateProbe")) watch(HIBERNATE, "build");
            if (Boolean.getBoolean("hobl.attribution")) {
                watch(CONTEXT, "loadContextInternal");
                watch(PROXY, "buildProxy");
                watch(OPTIMIZER, "getReflectionOptimizer");
            }
            watch("org.apache.maven.surefire.booter.ForkedBooter", "main run");
            watch("org.apache.maven.surefire.junitplatform.JUnitPlatformProvider", "invoke");
            watch("org.junit.platform.launcher.core.EngineDiscoveryOrchestrator", "discover");
            watch("org.junit.platform.launcher.core.EngineExecutionOrchestrator", "execute");
            watch("org.junit.jupiter.engine.descriptor.TestMethodTestDescriptor",
                  "invokeBeforeEachMethods invokeTestMethod invokeAfterEachMethods");
            watch("org.springframework.orm.jpa.LocalContainerEntityManagerFactoryBean", "afterPropertiesSet");
            watch("org.springframework.beans.factory.support.AbstractAutowireCapableBeanFactory", "doCreateBean");
            watch("org.springframework.data.repository.core.support.RepositoryFactoryBeanSupport", "afterPropertiesSet");
            watch("org.springframework.context.annotation.ConfigurationClassParser", "parse processImports");
            watch("org.springframework.context.annotation.ConfigurationClassBeanDefinitionReader", "loadBeanDefinitions");
            watch("org.springframework.core.type.classreading.CachingMetadataReaderFactory", "getMetadataReader");
            watch("org.springframework.core.io.support.PathMatchingResourcePatternResolver", "getResources");
            watch("org.springframework.context.support.AbstractApplicationContext", "refresh");
            watch("org.springframework.boot.web.server.servlet.context.ServletWebServerApplicationContext", "createWebServer");
        } else {
            watch("org.codehaus.plexus.classworlds.launcher.Launcher", "main");
            watch("org.apache.maven.cli.MavenCli", "execute");
            watch("org.apache.maven.DefaultMaven", "execute");
            watch("org.apache.maven.plugin.DefaultBuildPluginManager", "executeMojo");
            watch("org.apache.maven.plugin.internal.DefaultMavenPluginManager", "getPluginRealm discoverPluginComponents");
            watch("org.eclipse.aether.internal.impl.DefaultRepositorySystem", "collectDependencies");
            watch("org.apache.maven.plugins.checkstyle.exec.DefaultCheckstyleExecutor", "getFilesToProcess executeCheckstyle");
            watch("io.spring.format.maven.FormatMojo", "scan");
            watch("io.spring.javaformat.formatter.FileFormatter", "formatFile");
            watch("pl.project13.core.util.GitDirLocator", "lookupGitDirectory");
            watch("pl.project13.core.GitDataProvider", "loadGitData");
            watch("pl.project13.core.PropertiesFileGenerator", "maybeGeneratePropertiesFile");
            watch("org.apache.maven.plugin.surefire.booterclient.ForkStarter", "fork");
            watch("org.apache.maven.plugin.compiler.AbstractCompilerMojo", "execute");
            watch("com.sun.tools.javac.main.JavaCompiler", "enterTrees attribute parseFiles flow desugar generate");
            watch("com.sun.tools.javac.comp.Enter", "classEnter");
            watch("com.sun.tools.javac.comp.TypeEnter", "complete");
            watch("com.sun.tools.javac.code.ClassFinder", "complete fillIn");
            watch("com.sun.tools.javac.file.JavacFileManager", "list");
            watch("com.sun.tools.javac.comp.Attr", "attribClass");
        }
    }
    public static void premain(String role, Instrumentation inst) throws Exception {
        if (role.startsWith("pinonly:")) {
            String phase = role.substring(8);
            if (!Set.of("package", "test").contains(phase)) throw new IllegalArgumentException(phase);
            String cmd = System.getProperty("sun.java.command", "");
            String actualRole;
            if (cmd.startsWith("org.codehaus.plexus.classworlds.launcher.Launcher ")) actualRole = phase;
            else if (phase.equals("test") && (cmd.contains("surefirebooter-") ||
                     cmd.startsWith("org.apache.maven.surefire.booter.ForkedBooter "))) actualRole = "fork";
            else return;
            String pinCore = System.getProperty("hobl.pinCore", "").trim();
            String pinScope = System.getProperty("hobl.pinScope", "package").trim();
            boolean shouldPin = !pinCore.isEmpty() && (
                ("package".equals(pinScope) && actualRole.equals("package")) ||
                ("test".equals(pinScope) && (actualRole.equals("test") || actualRole.equals("fork"))) ||
                ("all".equals(pinScope) && (actualRole.equals("package") || actualRole.equals("test") || actualRole.equals("fork")))
            );
            if (shouldPin) {
                var dir = java.nio.file.Path.of(PhaseAgent.class.getProtectionDomain().getCodeSource()
                        .getLocation().toURI()).getParent();
                boolean exclusive = Boolean.getBoolean("hobl.pinExclusive");
                String pinFileName = actualRole.equals("package") ? "pin-core.txt" : "pin-core-" + actualRole + ".txt";
                PhaseHook.pinWindowsCore(Integer.parseInt(pinCore), exclusive, dir.resolve(pinFileName));
            }
            return;
        }
        if (role.startsWith("full:")) {
            String phase = role.substring(5);
            if (!Set.of("package", "test").contains(phase)) throw new IllegalArgumentException(phase);
            String cmd = System.getProperty("sun.java.command", "");
            if (cmd.startsWith("org.codehaus.plexus.classworlds.launcher.Launcher ")) role = phase;
            else if (phase.equals("test") && (cmd.contains("surefirebooter-") ||
                     cmd.startsWith("org.apache.maven.surefire.booter.ForkedBooter "))) role = "fork";
            else return; // Wrapper helpers are not the Maven or Surefire JVM.
            String expected = System.getenv("HOBL_PAIRED_JAVA_RUNTIME");
            if (expected != null && (!expected.equals(System.getProperty("java.runtime.version"))
                    || !"Microsoft".equals(System.getProperty("java.vendor")) || !"aarch64".equals(System.getProperty("os.arch"))))
                throw new IllegalStateException("Wrong " + role + " JVM: " + System.getProperty("java.vm.version"));
            if (role.equals("fork") && java.lang.management.ManagementFactory.getRuntimeMXBean()
                    .getInputArguments().stream().noneMatch(s -> s.startsWith("-javaagent:") &&
                    s.contains("org.jacoco.agent-0.8.13-runtime.jar")))
                throw new IllegalStateException("Actual test fork missing baseline JaCoCo");
            if (role.equals("fork") && Boolean.getBoolean("hobl.macPmu") && System.getenv("HOBL_PMU_GATE") != null) {
                var gate = java.nio.file.Path.of(System.getenv("HOBL_PMU_GATE"));
                java.nio.file.Files.createFile(gate.resolve("fork-" + ProcessHandle.current().pid()));
                long deadline = System.nanoTime() + 120_000_000_000L;
                while (!java.nio.file.Files.exists(gate.resolve("ready"))) {
                    if (System.nanoTime() >= deadline || java.nio.file.Files.exists(gate.resolve("abort")))
                        throw new IllegalStateException("Instruments did not attach to Surefire fork");
                    Thread.sleep(25);
                }
            }
            var dir = java.nio.file.Path.of(PhaseAgent.class.getProtectionDomain().getCodeSource()
                    .getLocation().toURI()).getParent();
            var dest = java.nio.file.Files.createFile(dir.resolve(role + ".jfr"));
            var recording = new jdk.jfr.Recording(jdk.jfr.Configuration.getConfiguration("profile"));
            if (role.equals("fork") && Boolean.getBoolean("hobl.hibernateProbe")) {
                recording.enable("jdk.Compilation").withoutThreshold();
                recording.enable("jdk.Deoptimization").withStackTrace();
                recording.enable("jdk.ExecutionSample").withPeriod(java.time.Duration.ofMillis(10));
            }
            recording.enable("jdk.ClassLoad").withoutStackTrace();
            for (var io : List.of("jdk.FileRead", "jdk.FileWrite"))
                recording.enable(io).withoutThreshold().withoutStackTrace();
            recording.setDestination(dest);
            recording.setDumpOnExit(true);
            recording.start();
            if (role.equals("fork") && Boolean.getBoolean("hobl.attribution")) PhaseHook.enableCodeMap(dir);
            String pinCore = System.getProperty("hobl.pinCore", "").trim();
            String pinScope = System.getProperty("hobl.pinScope", "package").trim();
            boolean shouldPin = !pinCore.isEmpty() && (
                ("package".equals(pinScope) && role.equals("package")) ||
                ("test".equals(pinScope) && (role.equals("test") || role.equals("fork"))) ||
                ("all".equals(pinScope) && (role.equals("package") || role.equals("test") || role.equals("fork")))
            );
            if (shouldPin) {
                boolean exclusive = Boolean.getBoolean("hobl.pinExclusive");
                String pinFileName = role.equals("package") ? "pin-core.txt" : "pin-core-" + role + ".txt";
                PhaseHook.pinWindowsCore(Integer.parseInt(pinCore), exclusive, dir.resolve(pinFileName));
            }
        }
        if (!Set.of("package", "test", "fork").contains(role)) throw new IllegalArgumentException("Invalid role");
        PhaseHook.init(role);
        inst.addTransformer(new PhaseAgent(role.equals("fork")));
    }
    public byte[] transform(ClassLoader loader, String owner, Class<?> cls, ProtectionDomain domain, byte[] bytes) {
        if (owner == null || !methods.containsKey(owner)) return null;
        var reader = new ClassReader(bytes);
        var writer = new ClassWriter(reader, ClassWriter.COMPUTE_MAXS);
        reader.accept(new ClassVisitor(ASM9, writer) {
            public MethodVisitor visitMethod(int access, String name, String desc, String sig, String[] ex) {
                var mv = super.visitMethod(access, name, desc, sig, ex);
                if (owner.equals(HIBERNATE.replace('.', '/')) &&
                    ((access & (ACC_BRIDGE | ACC_SYNTHETIC)) != 0 || !desc.startsWith("()"))) return mv;
                if (owner.equals(CONTEXT) && !desc.equals("(Lorg/springframework/test/context/MergedContextConfiguration;)Lorg/springframework/context/ApplicationContext;")) return mv;
                if (owner.equals(PROXY) && !desc.equals("(Ljava/lang/Class;[Ljava/lang/Class;)Ljava/lang/Class;")) return mv;
                if (owner.equals(OPTIMIZER) && !Set.of(
                    "(Ljava/lang/Class;Ljava/util/Map;)Lorg/hibernate/bytecode/spi/ReflectionOptimizer;",
                    "(Ljava/lang/Class;[Ljava/lang/String;[Ljava/lang/String;[Ljava/lang/Class;)Lorg/hibernate/bytecode/spi/ReflectionOptimizer;").contains(desc)) return mv;
                if (!methods.get(owner).contains(name) || (access & (ACC_ABSTRACT | ACC_NATIVE)) != 0) return mv;
                return new MethodVisitor(ASM9, mv) {
                    final Label start = new Label(), end = new Label();
                    public void visitCode() {
                        super.visitCode();
                        mv.visitLdcInsn(owner.replace('/', '.') + "::" + name + desc);
                        if (name.equals("executeMojo") && desc.startsWith("(Lorg/apache/maven/execution/MavenSession;Lorg/apache/maven/plugin/MojoExecution;")) {
                            mv.visitVarInsn(ALOAD,2);
                            mv.visitMethodInsn(INVOKEVIRTUAL,"org/apache/maven/plugin/MojoExecution","getMojoDescriptor","()Lorg/apache/maven/plugin/descriptor/MojoDescriptor;",false);
                            mv.visitMethodInsn(INVOKEVIRTUAL,"org/apache/maven/plugin/descriptor/MojoDescriptor","getFullGoalName","()Ljava/lang/String;",false);
                        } else if (name.equals("doCreateBean") && desc.startsWith("(Ljava/lang/String;")) {
                            mv.visitVarInsn(ALOAD,1);
                        } else if (owner.equals(CONTEXT)) {
                            mv.visitVarInsn(ALOAD,1);
                            mv.visitMethodInsn(INVOKEVIRTUAL,"org/springframework/test/context/MergedContextConfiguration",
                                    "getTestClass","()Ljava/lang/Class;",false);
                            mv.visitVarInsn(ALOAD,1);
                            mv.visitMethodInsn(INVOKEVIRTUAL,"org/springframework/test/context/MergedContextConfiguration",
                                    "getClasses","()[Ljava/lang/Class;",false);
                            mv.visitVarInsn(ALOAD,1);
                            mv.visitMethodInsn(INVOKEVIRTUAL,"org/springframework/test/context/MergedContextConfiguration",
                                    "getActiveProfiles","()[Ljava/lang/String;",false);
                            mv.visitMethodInsn(INVOKESTATIC,"hobl/phase/PhaseHook","contextItem",
                                    "(Ljava/lang/Class;[Ljava/lang/Class;[Ljava/lang/String;)Ljava/lang/String;",false);
                        } else if (owner.equals(PROXY) || owner.equals(OPTIMIZER)) {
                            mv.visitVarInsn(ALOAD,1);
                            mv.visitMethodInsn(INVOKEVIRTUAL,"java/lang/Class","getName","()Ljava/lang/String;",false);
                        } else if (owner.endsWith("/TestMethodTestDescriptor") && (access & ACC_STATIC) == 0) {
                            mv.visitVarInsn(ALOAD,0);
                            mv.visitMethodInsn(INVOKEVIRTUAL,owner,"getUniqueId","()Lorg/junit/platform/engine/UniqueId;",false);
                            mv.visitMethodInsn(INVOKEVIRTUAL,"org/junit/platform/engine/UniqueId","toString","()Ljava/lang/String;",false);
                        } else if (owner.equals(HIBERNATE.replace('.', '/')) && Boolean.getBoolean("hobl.macPmu")) {
                            mv.visitMethodInsn(INVOKESTATIC,"hobl/phase/PhaseHook","macKernelTid","()Ljava/lang/String;",false);
                        } else mv.visitLdcInsn("");
                        mv.visitMethodInsn(INVOKESTATIC,"hobl/phase/PhaseHook","enter","(Ljava/lang/String;Ljava/lang/String;)V",false);
                        mv.visitLabel(start);
                    }
                    void leave(boolean failed) {
                        mv.visitInsn(failed ? ICONST_1 : ICONST_0);
                        mv.visitMethodInsn(INVOKESTATIC,"hobl/phase/PhaseHook","leave","(Z)V",false);
                    }
                    public void visitInsn(int op) {
                        if (op >= IRETURN && op <= RETURN) leave(false);
                        super.visitInsn(op);
                    }
                    public void visitMaxs(int stack, int locals) {
                        mv.visitTryCatchBlock(start,end,end,"java/lang/Throwable");
                        mv.visitLabel(end); mv.visitFrame(F_FULL,0,null,1,new Object[]{"java/lang/Throwable"});
                        leave(true); mv.visitInsn(ATHROW); super.visitMaxs(stack,locals);
                    }
                };
            }
        },0);
        return writer.toByteArray();
    }
}
