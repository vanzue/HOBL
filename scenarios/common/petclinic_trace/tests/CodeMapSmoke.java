import hobl.phase.PhaseHook;
import java.nio.file.Path;

class CodeMapSmoke {
    static int mix(int x) {
        return Integer.rotateLeft(x ^ 0x7f4a7c15, 7) + 1;
    }

    public static void main(String[] args) {
        PhaseHook.enableCodeMap(Path.of(args[0]));
        int x = 1;
        for (int i = 0; i < 10_000_000; i++) x = mix(x);
        System.out.println("checksum=" + x);
    }
}
