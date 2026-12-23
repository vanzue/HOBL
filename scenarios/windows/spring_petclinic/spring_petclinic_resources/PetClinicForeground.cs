// Copyright (c) Microsoft. All rights reserved.
// Licensed under the MIT license. See LICENSE file in the project root for full license information.

using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;

public sealed class PetClinicForeground
{
    const uint Foreground = 3, MinimizeStart = 0x16, DesktopSwitch = 0x20;
    const uint ObjectHide = 0x8003, ObjectCloaked = 0x8017;
    const int SessionChange = 0x2B1, StopWatching = 0x8001;
    readonly IntPtr target = GetConsoleWindow();
    readonly ManualResetEventSlim ready = new ManualResetEventSlim();
    Thread worker;
    IntPtr receiver;
    volatile string phase = "acquire";
    volatile string fault;
    volatile int losses;
    bool away;

    public long ConsoleHwnd => target.ToInt64();
    public long AcquireMs { get; private set; }
    public bool Acquired { get; private set; }
    public List<string> HeldPhases { get; } = new List<string>();
    public int FocusLossCount => losses;
    public string LossPhase { get; private set; }
    public string LossReason { get; private set; }
    public DateTime? LostAtUtc { get; private set; }
    public long OtherHwnd { get; private set; }
    public uint OtherPid { get; private set; }
    public string OtherProcess { get; private set; }
    public bool SessionLocked { get; private set; }
    public bool MonitorHealthy => ready.IsSet && fault == null;
    public bool Completed { get; private set; }

    static bool ActiveDesktop()
    {
        const int UoiIo = 6, WtsConnectState = 8, WtsActive = 0;
        if (!Environment.UserInteractive ||
            !GetUserObjectInformationW(GetThreadDesktop(GetCurrentThreadId()), UoiIo, out int input, 4, out _) ||
            input == 0 || !WTSQuerySessionInformationW(IntPtr.Zero, -1, WtsConnectState, out IntPtr state, out _))
            return false;
        try { return Marshal.ReadInt32(state) == WtsActive; }
        finally { WTSFreeMemory(state); }
    }

    bool Focused() => target != IntPtr.Zero && GetForegroundWindow() == target &&
                      IsWindowVisible(target) && !IsIconic(target);

    public void Start()
    {
        if (!ActiveDesktop() || target == IntPtr.Zero)
            throw new InvalidOperationException(" ERROR - An active, unlocked desktop and real console are required");

        // Activation across input queues is asynchronous. Wait for the window to
        // process the request, then confirm a stable foreground before starting Maven.
        var timer = Stopwatch.StartNew();
        while (timer.ElapsedMilliseconds < 5000)
        {
            if (!IsWindowVisible(target) || IsIconic(target)) ShowWindowAsync(target, 9);
            if (!Focused()) SetForegroundWindow(target);
            if (SendMessageTimeoutW(target, 0, IntPtr.Zero, IntPtr.Zero, 2, 200, out _) != IntPtr.Zero && Focused())
            {
                Thread.Sleep(100);
                if (Focused()) { Acquired = true; break; }
            }
            else Thread.Sleep(100);
        }
        AcquireMs = timer.ElapsedMilliseconds;
        if (!Acquired)
        {
            RecordLoss("acquisition timeout", GetForegroundWindow());
            throw new InvalidOperationException(" ERROR - Cannot acquire the foreground console");
        }

        worker = new Thread(Watch) { IsBackground = true };
        worker.Start();
        if (!ready.Wait(5000)) fault = "monitor startup timed out";
        EnterPhase("clean");
    }

    void Check()
    {
        if (!MonitorHealthy || !worker.IsAlive)
            throw new InvalidOperationException(" ERROR - Foreground monitor unavailable: " + fault);
        if (losses == 0 && (!ActiveDesktop() || !Focused()))
            RecordLoss("foreground check failed", GetForegroundWindow());
        if (losses != 0)
            throw new InvalidOperationException(" ERROR - Foreground lost during " + LossPhase + ": " + LossReason);
    }

    public void EnterPhase(string next)
    {
        Check();
        if (phase != "acquire") HeldPhases.Add(phase);
        phase = next;
    }

    public void Finish()
    {
        Check();
        Stop();
        if (!MonitorHealthy || losses != 0)
            throw new InvalidOperationException(" ERROR - Foreground invalid at test completion: " + (fault ?? LossReason));
        HeldPhases.Add(phase);
        Completed = true;
    }

    public void Stop()
    {
        if (worker == null || !worker.IsAlive) return;
        if (receiver == IntPtr.Zero || !PostMessageW(receiver, StopWatching, IntPtr.Zero, IntPtr.Zero) ||
            !worker.Join(5000)) fault = "monitor shutdown failed";
    }

    void RecordLoss(string reason, IntPtr window)
    {
        lock (ready)
        {
            // Minimize, hide and foreground events can describe the same switch.
            if (!away) losses++;
            away = true;
            if (losses != 1) return;
            if (LossReason == null)
            {
                LossPhase = phase;
                LossReason = reason;
                LostAtUtc = DateTime.UtcNow;
            }
            if (window == IntPtr.Zero || window == target || OtherPid != 0) return;
            OtherHwnd = window.ToInt64();
            GetWindowThreadProcessId(window, out uint pid);
            OtherPid = pid;
            try
            {
                using (var other = Process.GetProcessById((int)pid)) OtherProcess = other.ProcessName;
            }
            catch (ArgumentException) { } // The other window may have already closed.
            catch (InvalidOperationException) { }
            catch (System.ComponentModel.Win32Exception) { }
        }
    }

    void Changed(IntPtr hook, uint evt, IntPtr window, int obj, int child, uint thread, uint time)
    {
        if (evt == Foreground && window == target) { lock (ready) away = false; }
        else if (evt == Foreground) RecordLoss("foreground changed", window);
        else if (evt == DesktopSwitch) RecordLoss("desktop switched", GetForegroundWindow());
        else if (window == target && obj == 0 && child == 0 &&
                 (evt == MinimizeStart || evt == ObjectHide || evt == ObjectCloaked))
            RecordLoss("console minimized or hidden", GetForegroundWindow());
    }

    sealed class SessionWindow : NativeWindow
    {
        readonly PetClinicForeground monitor;
        public SessionWindow(PetClinicForeground monitor)
        {
            this.monitor = monitor;
            CreateHandle(new CreateParams { Parent = new IntPtr(-3) }); // HWND_MESSAGE
        }

        protected override void WndProc(ref Message msg)
        {
            if (msg.Msg == StopWatching) Application.ExitThread();
            if (msg.Msg == SessionChange)
            {
                int change = msg.WParam.ToInt32();
                if (change == 7) monitor.SessionLocked = true;
                if (change == 7 || change == 2 || change == 4)
                    monitor.RecordLoss(change == 7 ? "session locked" : "session disconnected", GetForegroundWindow());
            }
            base.WndProc(ref msg);
        }
    }

    // Maven blocks the script thread. Keep a separate message pump alive across
    // all three phases so even a brief switch away and back invalidates the loop.
    void Watch()
    {
        var hooks = new List<IntPtr>();
        WinEventProc callback = Changed;
        SessionWindow window = null;
        try
        {
            window = new SessionWindow(this);
            receiver = window.Handle;
            if (!WTSRegisterSessionNotification(receiver, 0))
                throw new InvalidOperationException("cannot monitor session changes");
            foreach (uint evt in new[] { Foreground, MinimizeStart, DesktopSwitch, ObjectHide, ObjectCloaked })
            {
                IntPtr hook = SetWinEventHook(evt, evt, IntPtr.Zero, callback, 0, 0, 0);
                if (hook == IntPtr.Zero) throw new InvalidOperationException("cannot monitor event " + evt);
                hooks.Add(hook);
            }
            ready.Set();
            Application.Run();
        }
        catch (Exception ex) { fault = ex.Message; }
        finally
        {
            foreach (var hook in hooks)
                if (!UnhookWinEvent(hook)) fault = "cannot release foreground hook";
            if (receiver != IntPtr.Zero) WTSUnRegisterSessionNotification(receiver);
            window?.DestroyHandle();
            GC.KeepAlive(callback);
            ready.Set();
        }
    }

    delegate void WinEventProc(IntPtr hook, uint evt, IntPtr window, int obj, int child, uint thread, uint time);
    [DllImport("kernel32.dll")] static extern IntPtr GetConsoleWindow();
    [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
    [DllImport("user32.dll")] static extern IntPtr GetThreadDesktop(uint tid);
    [DllImport("user32.dll")] static extern bool GetUserObjectInformationW(IntPtr handle, int index, out int value, int size, out int needed);
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr hwnd);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr hwnd);
    [DllImport("user32.dll")] static extern bool ShowWindowAsync(IntPtr hwnd, int command);
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr hwnd);
    [DllImport("user32.dll")] static extern IntPtr SendMessageTimeoutW(IntPtr hwnd, uint message, IntPtr w, IntPtr l, uint flags, uint ms, out IntPtr result);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint pid);
    [DllImport("user32.dll")] static extern IntPtr SetWinEventHook(uint first, uint last, IntPtr module, WinEventProc callback, uint pid, uint tid, uint flags);
    [DllImport("user32.dll")] static extern bool UnhookWinEvent(IntPtr hook);
    [DllImport("user32.dll")] static extern bool PostMessageW(IntPtr hwnd, int message, IntPtr w, IntPtr l);
    [DllImport("wtsapi32.dll")] static extern bool WTSQuerySessionInformationW(IntPtr server, int session, int info, out IntPtr buffer, out int bytes);
    [DllImport("wtsapi32.dll")] static extern void WTSFreeMemory(IntPtr buffer);
    [DllImport("wtsapi32.dll")] static extern bool WTSRegisterSessionNotification(IntPtr hwnd, int flags);
    [DllImport("wtsapi32.dll")] static extern bool WTSUnRegisterSessionNotification(IntPtr hwnd);
}
