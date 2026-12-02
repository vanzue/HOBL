// Copyright (c) Microsoft. Licensed under the MIT license.
using System;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;

public static class PmuCanary {
    [DllImport("kernel32")] static extern IntPtr GetCurrentThread();
    [DllImport("kernel32")] static extern uint GetCurrentThreadId();
    [DllImport("kernel32")] static extern ushort GetActiveProcessorGroupCount();
    [DllImport("kernel32", SetLastError=true)] static extern UIntPtr SetThreadAffinityMask(IntPtr thread, UIntPtr mask);
    [DllImport("ntdll")] static extern uint RtlComputeCrc32(uint crc, byte[] bytes, uint count);

    sealed class Worker : IDisposable {
        readonly AutoResetEvent go = new AutoResetEvent(false), done = new AutoResetEvent(false);
        readonly Thread thread;
        readonly byte[] data = new byte[1024 * 1024];
        readonly int cpu;
        Exception failure;
        int repetitions;
        uint tid, crc;

        public Worker(int cpu) {
            this.cpu = cpu;
            thread = new Thread(Loop) { IsBackground = true };
            thread.Start();
            Await();
        }
        void Await() {
            if (!done.WaitOne(30000)) throw new TimeoutException("Canary worker timed out on CPU " + cpu);
            if (failure != null) throw new InvalidOperationException("Canary worker failed on CPU " + cpu, failure);
        }
        void Loop() {
            try {
                if (SetThreadAffinityMask(GetCurrentThread(), (UIntPtr)(1UL << cpu)) == UIntPtr.Zero)
                    throw new Win32Exception(Marshal.GetLastWin32Error());
                tid = GetCurrentThreadId();
                crc = RtlComputeCrc32(0, data, (uint)data.Length);
                done.Set();
                while (go.WaitOne() && repetitions >= 0) {
                    crc = 0;
                    for (int i = 0; i < repetitions; ++i)
                        crc = RtlComputeCrc32(crc, data, (uint)data.Length);
                    done.Set();
                }
            } catch (Exception ex) { failure = ex; done.Set(); }
        }
        public void Block(StreamWriter log, string phase, int n) {
            repetitions = n;
            long start = Stopwatch.GetTimestamp();
            go.Set();
            Await();
            // End the envelope on the controller, after the worker has parked again.
            Thread.Sleep(35);
            log.WriteLine($"{phase},{cpu},{n},{Environment.ProcessId},{tid},{start},{Stopwatch.GetTimestamp()},{Stopwatch.Frequency},{crc}");
            log.Flush();
        }
        public void Dispose() {
            repetitions = -1;
            go.Set();
            if (!thread.Join(30000)) throw new TimeoutException("Canary thread did not exit");
            go.Dispose();
            done.Dispose();
        }
    }

    public static void Run(string path, int cpuA, int cpuB, long traceStart) {
        if (RuntimeInformation.ProcessArchitecture != Architecture.Arm64 || GetActiveProcessorGroupCount() != 1
                || cpuA == cpuB || Math.Min(cpuA, cpuB) < 0 || Math.Max(cpuA, cpuB) >= 64)
            throw new InvalidOperationException("Native ARM64, distinct cores and one processor group required");
        using (var log = new StreamWriter(path, false))
        using (var a = new Worker(cpuA))
        using (var b = new Worker(cpuB)) {
            log.WriteLine("phase,cpu,repetitions,pid,tid,start_qpc,end_qpc,frequency,crc");
            Thread.Sleep(50);
            foreach (var phase in new[] {"early", "rewake", "late"}) {
                int delay = phase == "early" ? 0 : phase == "rewake" ? 4 : 25;
                while (Stopwatch.GetTimestamp() - traceStart < delay * Stopwatch.Frequency) Thread.Sleep(25);
                foreach (var worker in new[] {a, b})
                    foreach (int n in new[] {0, 32, 64}) worker.Block(log, phase, n);
            }
        }
    }
}
