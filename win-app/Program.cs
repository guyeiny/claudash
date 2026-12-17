// Claude Sessions Dashboard for Windows: runs the bundled server.py and shows it in a WebView2 window.
// Lives in the tray: closing the window hides it; the tray icon brings it back. The icon shows the
// 5-hour window's % left, the counterpart of the Mac app's menu bar numbers.
using System.Diagnostics;
using System.Drawing.Drawing2D;
using System.Drawing.Text;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Text.Json;
using System.Text.Json.Nodes;
using Microsoft.Web.WebView2.WinForms;
using Microsoft.Win32;

namespace ClaudeSessionsDashboard;

static class Program
{
    public const string AppName = "Claude Sessions Dashboard";

    [STAThread]
    static void Main(string[] args)
    {
        using var single = new Mutex(true, "ClaudeSessionsDashboard-single", out bool first);
        if (!first) return;  // one tray icon is enough
        ApplicationConfiguration.Initialize();
        Application.Run(new TrayApp(demo: args.Contains("--demo")));
    }
}

/// <summary>Small state kept between launches, in the work folder.</summary>
sealed class Settings
{
    public bool PinHintShown { get; set; }
    public List<string> SentAlerts { get; set; } = new();

    static string PathFor(string work) => Path.Combine(work, "app-settings.json");

    public static Settings Load(string work)
    {
        try { return JsonSerializer.Deserialize<Settings>(File.ReadAllText(PathFor(work))) ?? new(); }
        catch { return new(); }
    }

    public void Save(string work)
    {
        try { File.WriteAllText(PathFor(work), JsonSerializer.Serialize(this)); } catch { }
    }
}

sealed class TrayApp : ApplicationContext
{
    readonly string work = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), Program.AppName);
    readonly bool demo;
    readonly NotifyIcon tray = new();
    readonly ToolStripMenuItem showItem = new("Show Dashboard");
    readonly HttpClient http = new() { Timeout = TimeSpan.FromSeconds(10) };
    readonly System.Windows.Forms.Timer usageTimer = new() { Interval = 60_000 };
    readonly Settings settings;
    readonly Icon baseIcon;
    DashboardForm form = null!;
    Process? server;
    IntPtr job;
    string url = "";
    bool quitting;
    bool balloonIsPinHint;

    public TrayApp(bool demo)
    {
        this.demo = demo;
        Directory.CreateDirectory(work);
        settings = Settings.Load(work);
        baseIcon = LoadBaseIcon();

        var menu = new ContextMenuStrip();
        menu.Items.Add(showItem);
        menu.Items.Add("Reload", null, (_, _) => form.Reload());
        menu.Items.Add("Show icon in taskbar corner…", null, (_, _) => OpenTaskbarSettings());
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add($"Quit {Program.AppName}", null, (_, _) => Quit());
        menu.Opening += (_, _) => showItem.Text = form.Visible ? "Hide Dashboard" : "Show Dashboard";
        showItem.Click += (_, _) => Toggle();

        tray.Icon = baseIcon;
        tray.Text = Program.AppName;
        tray.ContextMenuStrip = menu;
        tray.MouseClick += (_, e) => { if (e.Button == MouseButtons.Left) Toggle(); };
        tray.BalloonTipClicked += (_, _) => { if (balloonIsPinHint) OpenTaskbarSettings(); else ShowDashboard(); };
        tray.Visible = true;

        form = new DashboardForm(baseIcon);
        form.FormClosing += (_, e) =>
        {
            // The close button only hides the window; the server keeps running.
            if (!quitting && e.CloseReason == CloseReason.UserClosing) { e.Cancel = true; form.Hide(); }
        };
        form.Show();

        usageTimer.Tick += async (_, _) => await PollUsage();
        StartServer();

        // Windows 11 puts new tray icons in the overflow (^) menu, and apps can't move themselves out.
        var hint = new System.Windows.Forms.Timer { Interval = 4000 };
        hint.Tick += (_, _) => { hint.Stop(); hint.Dispose(); MaybeShowPinHint(); };
        hint.Start();
    }

    // ---- Server ----

    // Server files are copied out of the install folder so the server's state files
    // (usage-cache.json, attach-tabs.json) are written in the user's own folder.
    void StartServer()
    {
        string res = Path.Combine(AppContext.BaseDirectory, "server");
        try
        {
            foreach (var f in new[] { "server.py", "usage.py", "index.html" })
                File.Copy(Path.Combine(res, f), Path.Combine(work, f), overwrite: true);
            CopyDir(Path.Combine(res, "demo"), Path.Combine(work, "demo"));
        }
        catch (Exception e) { form.ShowError($"Could not copy the server files: {e.Message}"); return; }

        string? python = FindPython();
        if (python == null)
        {
            form.ShowError("Python 3 was not found. Install it from python.org (with \"Add to PATH\"), then reopen the app.");
            return;
        }
        int port = FreePort();
        url = $"http://127.0.0.1:{port}/";
        var psi = new ProcessStartInfo(python)
        {
            WorkingDirectory = work, UseShellExecute = false, CreateNoWindow = true,
        };
        psi.ArgumentList.Add(Path.Combine(work, "server.py"));
        psi.ArgumentList.Add("--no-open");
        if (demo) psi.ArgumentList.Add("--demo");
        psi.Environment["PORT"] = port.ToString();
        psi.Environment["PYTHONDONTWRITEBYTECODE"] = "1";
        try { server = Process.Start(psi); }
        catch (Exception e) { form.ShowError($"Could not start Python: {e.Message}"); return; }
        if (server == null) return;
        job = KillOnExitJob.Attach(server);  // the server dies with the app, even if the app crashes
        server.EnableRaisingEvents = true;
        server.Exited += (_, _) => form.BeginInvoke(() =>
        {
            if (!quitting) form.ShowError($"The dashboard server stopped (exit {server.ExitCode}).");
        });
        _ = WaitForServer();
    }

    async Task WaitForServer()
    {
        for (int i = 0; i < 75; i++)
        {
            try
            {
                using var r = await http.GetAsync(url + "api/usage");
                if (r.IsSuccessStatusCode)
                {
                    await form.Load(url);
                    await PollUsage();
                    usageTimer.Start();
                    return;
                }
            }
            catch (HttpRequestException) { }
            catch (TaskCanceledException) { }
            await Task.Delay(200);
        }
        form.ShowError("The dashboard server did not start.");
    }

    static string? FindPython()
    {
        // A bundled Python (packaging step) wins; otherwise the python.org install on PATH.
        string bundled = Path.Combine(AppContext.BaseDirectory, "python", "python.exe");
        if (File.Exists(bundled)) return bundled;
        foreach (var dir in (Environment.GetEnvironmentVariable("PATH") ?? "").Split(Path.PathSeparator))
        {
            if (dir.Contains("WindowsApps", StringComparison.OrdinalIgnoreCase)) continue;  // the Store alias
            try
            {
                string p = Path.Combine(dir.Trim(), "python.exe");
                if (File.Exists(p)) return p;
            }
            catch (ArgumentException) { }
        }
        return null;
    }

    static int FreePort()
    {
        var l = new TcpListener(IPAddress.Loopback, 0);
        l.Start();
        int port = ((IPEndPoint)l.LocalEndpoint).Port;
        l.Stop();
        return port;
    }

    static void CopyDir(string from, string to)
    {
        if (!Directory.Exists(from)) return;
        Directory.CreateDirectory(to);
        foreach (var f in Directory.GetFiles(from)) File.Copy(f, Path.Combine(to, Path.GetFileName(f)), true);
    }

    // ---- Usage: tray icon and alerts ----
    // The server decides when to ask Anthropic and which alerts are due; this only reads /api/usage.

    async Task PollUsage()
    {
        JsonNode? obj = null;
        try { obj = JsonNode.Parse(await http.GetStringAsync(url + "api/usage")); }
        catch { }
        ShowUsage(obj);
    }

    void ShowUsage(JsonNode? obj)
    {
        var windows = obj?["windows"] as JsonArray;
        JsonNode? Win(string id) => windows?.FirstOrDefault(w => (string?)w?["id"] == id);
        string? error = obj?["error"]?.GetValueKind() == JsonValueKind.String ? (string?)obj["error"] : null;
        var five = Win("five_hour");
        double? pct = five?["pct"]?.GetValueKind() == JsonValueKind.Number ? (double)five["pct"]! : null;

        var old = tray.Icon;
        if (pct is double used && error == null)
        {
            int left = Math.Max(0, 100 - (int)Math.Round(used));
            tray.Icon = UsageIcon.Draw(left);
            var lines = new List<string> { $"5-hour: {left}% left{ResetText(five)}" };
            var week = Win("seven_day");
            if (week?["pct"]?.GetValueKind() == JsonValueKind.Number)
                lines.Add($"Weekly: {Math.Max(0, 100 - (int)Math.Round((double)week["pct"]!))}% left");
            SetTip(string.Join("\n", lines));
        }
        else
        {
            // Empty on error, so stale numbers never look current.
            tray.Icon = baseIcon;
            SetTip(error != null ? $"{Program.AppName}\n{error}" : Program.AppName);
        }
        if (old != null && old != baseIcon && old != tray.Icon) UsageIcon.Destroy(old);

        foreach (var a in (obj?["alerts"] as JsonArray) ?? new JsonArray()) Notify(a);
    }

    static string ResetText(JsonNode? w)
    {
        if (w?["resetsAt"]?.GetValueKind() != JsonValueKind.Number) return "";
        long s = Math.Max(0, (long)((double)w["resetsAt"]! - DateTimeOffset.UtcNow.ToUnixTimeSeconds()));
        long h = s / 3600, m = s % 3600 / 60;
        return h > 0 ? $" · resets in {h}h {m}m" : $" · resets in {m}m";
    }

    void SetTip(string text) => tray.Text = text.Length > 127 ? text[..126] + "…" : text;  // Windows' limit

    void Notify(JsonNode? a)
    {
        string? id = (string?)a?["id"];
        if (id == null || settings.SentAlerts.Contains(id)) return;
        settings.SentAlerts.Add(id);
        if (settings.SentAlerts.Count > 50) settings.SentAlerts.RemoveRange(0, settings.SentAlerts.Count - 50);
        settings.Save(work);
        balloonIsPinHint = false;
        // On Windows 11 a balloon tip is shown as a toast notification.
        tray.ShowBalloonTip(10_000, (string?)a?["title"] ?? "Claude usage", (string?)a?["body"] ?? "", ToolTipIcon.Info);
    }

    // ---- First-launch pin hint ----

    void MaybeShowPinHint()
    {
        if (settings.PinHintShown || TrayPin.IsPinned() != false) return;
        settings.PinHintShown = true;
        settings.Save(work);
        balloonIsPinHint = true;
        tray.ShowBalloonTip(15_000, "Keep your usage in view",
            "Windows hides new tray icons under the ^ arrow. Click here, then turn on "
            + $"{Program.AppName} under \"Other system tray icons\".", ToolTipIcon.Info);
    }

    static void OpenTaskbarSettings() =>
        Process.Start(new ProcessStartInfo("ms-settings:taskbar") { UseShellExecute = true });

    // ---- Show, hide, quit ----

    void Toggle()
    {
        if (form.Visible && form.WindowState != FormWindowState.Minimized) form.Hide();
        else ShowDashboard();
    }

    void ShowDashboard()
    {
        form.Show();
        if (form.WindowState == FormWindowState.Minimized) form.WindowState = FormWindowState.Normal;
        form.Activate();
    }

    void Quit()
    {
        quitting = true;
        usageTimer.Stop();
        tray.Visible = false;
        try { if (server is { HasExited: false }) server.Kill(entireProcessTree: true); } catch { }
        KillOnExitJob.Close(job);
        form.Close();
        ExitThread();
    }

    static Icon LoadBaseIcon()
    {
        try
        {
            using var bmp = new Bitmap(Path.Combine(AppContext.BaseDirectory, "icon.png"));
            using var small = new Bitmap(bmp, SystemInformation.SmallIconSize);
            return Icon.FromHandle(small.GetHicon());
        }
        catch { return SystemIcons.Application; }
    }
}

/// <summary>The tray icon: a pie of the 5-hour % left, filling clockwise from 12 o'clock in 10 % steps over a
/// grey disc, coloured by % left, with a white Claude asterisk on top. It fills the whole 16 px square, as the
/// system icons do; a half arc used only its top three quarters and was too small to read. No number: the
/// tooltip has it.</summary>
static class UsageIcon
{
    public const int Segments = 10;

    public static Icon Draw(int left)
    {
        var size = SystemInformation.SmallIconSize;  // 16 px at 100 % scale, more at higher DPI
        using var bmp = Render(left, size.Width, LightTaskbar());
        return Icon.FromHandle(bmp.GetHicon());
    }

    /// <summary>Green above 50 % left, amber above 30 %, red from 30 % down.</summary>
    public static Color ColorFor(int left, bool light) =>
        left > 50 ? Hex(light ? "#1f8a4c" : "#50d68a")   // --ok, light / dark mode
        : left > 30 ? Hex(light ? "#c27c0e" : "#f5b942") // --busy
        : Hex(light ? "#c22b2b" : "#ff7b7b");            // --danger

    /// <summary>Lit segments: every started 10 % counts, so 1 % left still shows one and only 0 shows none.</summary>
    public static int Lit(int left) => Math.Clamp((left + 9) / 10, 0, Segments);

    public static Bitmap Render(int left, int s, bool light)
    {
        var bmp = new Bitmap(s, s);
        using var g = Graphics.FromImage(bmp);
        g.SmoothingMode = SmoothingMode.AntiAlias;
        g.PixelOffsetMode = PixelOffsetMode.HighQuality;

        var disc = new RectangleF(0.5f, 0.5f, s - 1, s - 1);
        using (var track = new SolidBrush(Hex(light ? "#c9c9c9" : "#5c5c5c"))) g.FillEllipse(track, disc);
        using (var fill = new SolidBrush(ColorFor(left, light)))  // -90 = 12 o'clock; GDI+ angles run clockwise
            g.FillPie(fill, disc.X, disc.Y, disc.Width, disc.Height, -90, Lit(left) * 360f / Segments);
        Asterisk(g, s / 2f, s / 2f, s * 4.2f / 16, s * 1.7f / 16);
        return bmp;
    }

    // The Claude mark as 8 thick white spokes: the logo's 12 thin, uneven ones blur into a blob at 16 px.
    static void Asterisk(Graphics g, float cx, float cy, float r, float w)
    {
        using var pen = new Pen(Color.White, w) { StartCap = LineCap.Round, EndCap = LineCap.Round };
        for (int i = 0; i < 8; i++)
        {
            double a = (i * 45 - 90) * Math.PI / 180;
            g.DrawLine(pen, cx, cy, cx + (float)Math.Cos(a) * r, cy + (float)Math.Sin(a) * r);
        }
    }

    static Color Hex(string h) => ColorTranslator.FromHtml(h);

    /// <summary>Whether the taskbar is light (Settings → Personalization → Colors → "Windows mode").</summary>
    static bool LightTaskbar()
    {
        try
        {
            using var k = Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize");
            return k?.GetValue("SystemUsesLightTheme") is int v && v == 1;
        }
        catch { return false; }
    }

    [DllImport("user32.dll")] static extern bool DestroyIcon(IntPtr h);

    public static void Destroy(Icon icon) { DestroyIcon(icon.Handle); icon.Dispose(); }
}

/// <summary>Whether the user has pinned the tray icon (Settings → Taskbar → Other system tray icons).
/// Windows keeps that per exe under HKCU\Control Panel\NotifyIconSettings; apps may read it, not set it.</summary>
static class TrayPin
{
    /// <returns>true or false once Windows knows the icon; null if it has no entry for it yet.</returns>
    public static bool? IsPinned()
    {
        using var root = Registry.CurrentUser.OpenSubKey(@"Control Panel\NotifyIconSettings");
        if (root == null) return null;
        string exe = Environment.ProcessPath ?? "";
        foreach (var name in root.GetSubKeyNames())
        {
            using var k = root.OpenSubKey(name);
            if (k?.GetValue("ExecutablePath") is string p && string.Equals(p, exe, StringComparison.OrdinalIgnoreCase))
                return k.GetValue("IsPromoted") is int v && v == 1;
        }
        return null;
    }
}

/// <summary>A job object that kills the server when the app's last handle to it closes, crash included.</summary>
static class KillOnExitJob
{
    [StructLayout(LayoutKind.Sequential)]
    struct BasicLimits
    {
        public long PerProcessUserTimeLimit, PerJobUserTimeLimit;
        public uint LimitFlags;
        public UIntPtr MinimumWorkingSetSize, MaximumWorkingSetSize;
        public uint ActiveProcessLimit;
        public UIntPtr Affinity;
        public uint PriorityClass, SchedulingClass;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct ExtendedLimits
    {
        public BasicLimits Basic;
        public ulong ReadOps, WriteOps, OtherOps, ReadBytes, WriteBytes, OtherBytes;  // IO_COUNTERS
        public UIntPtr ProcessMemoryLimit, JobMemoryLimit, PeakProcessMemoryUsed, PeakJobMemoryUsed;
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)] static extern IntPtr CreateJobObject(IntPtr a, string? name);
    [DllImport("kernel32.dll")] static extern bool SetInformationJobObject(IntPtr job, int cls, ref ExtendedLimits info, int len);
    [DllImport("kernel32.dll")] static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr h);

    public static IntPtr Attach(Process p)
    {
        IntPtr job = CreateJobObject(IntPtr.Zero, null);
        if (job == IntPtr.Zero) return job;
        var info = new ExtendedLimits { Basic = { LimitFlags = 0x2000 } };  // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        SetInformationJobObject(job, 9, ref info, Marshal.SizeOf<ExtendedLimits>());  // ExtendedLimitInformation
        AssignProcessToJobObject(job, p.Handle);
        return job;
    }

    public static void Close(IntPtr job) { if (job != IntPtr.Zero) CloseHandle(job); }
}

/// <summary>The dashboard window: the page in WebView2; outside links open in the default browser.</summary>
sealed class DashboardForm : Form
{
    readonly WebView2 web = new() { Dock = DockStyle.Fill };
    readonly Task ready;

    public DashboardForm(Icon icon)
    {
        Text = Program.AppName;
        Icon = icon;
        ClientSize = new Size(1280, 860);
        MinimumSize = new Size(960, 600);  // matches the page's min-width; the sidebar never stacks
        StartPosition = FormStartPosition.CenterScreen;
        Controls.Add(web);
        ready = Init();
    }

    async Task Init()
    {
        // WebView2 keeps its profile beside the server files, not next to the exe.
        string data = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                                   Program.AppName, "WebView2");
        var env = await Microsoft.Web.WebView2.Core.CoreWebView2Environment.CreateAsync(null, data);
        await web.EnsureCoreWebView2Async(env);
        var core = web.CoreWebView2;
        core.Settings.AreDevToolsEnabled = Debugger.IsAttached;
        core.NavigationStarting += (_, e) =>
        {
            if (Uri.TryCreate(e.Uri, UriKind.Absolute, out var u) && u.Scheme is "http" or "https" && u.Host != "127.0.0.1")
            {
                e.Cancel = true;
                OpenExternal(e.Uri);
            }
        };
        core.NewWindowRequested += (_, e) => { e.Handled = true; OpenExternal(e.Uri); };
    }

    static void OpenExternal(string uri)
    {
        try { Process.Start(new ProcessStartInfo(uri) { UseShellExecute = true }); } catch { }
    }

    public async Task Load(string url)
    {
        await ready;
        web.CoreWebView2.Navigate(url);
    }

    public void Reload() { if (web.CoreWebView2 != null) web.CoreWebView2.Reload(); }

    public async void ShowError(string msg)
    {
        await ready;
        web.CoreWebView2.NavigateToString(
            $"<body style='font:15px Segoe UI;padding:40px;color:#888'>{WebUtility.HtmlEncode(msg)}</body>");
    }
}
