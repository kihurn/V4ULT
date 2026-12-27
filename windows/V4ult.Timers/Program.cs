using System.Runtime.InteropServices;
using V4ult.Timers;

internal static class Program
{
    [DllImport("kernel32.dll")]
    static extern IntPtr GetStdHandle(int handle);

    [DllImport("kernel32.dll")]
    static extern bool AttachConsole(int processId);

    [STAThread]
    static int Main(string[] args)
    {
        var config = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".v4ult", "mcp.json");
        var hubText = "http://10.10.10.2:8765";
        var passedOn = new List<string>(); // repeated in the "Start with Windows" entry
        string? mode = null;
        for (var i = 0; i < args.Length; i++)
        {
            if (args[i] is "--check" or "--demo") mode = args[i];
            else if (args[i] == "--config" && i + 1 < args.Length) passedOn.AddRange([args[i], config = Path.GetFullPath(args[++i])]);
            else if (args[i] == "--hub" && i + 1 < args.Length) passedOn.AddRange([args[i], hubText = args[++i]]);
            else return Fail("usage: V4ult.Timers [--check | --demo] [--config <file>] [--hub <url>]");
        }
        if (!Uri.TryCreate(hubText, UriKind.Absolute, out var hub) || hub.Scheme is not ("http" or "https"))
            return Fail("--hub must be an http or https address");

        if (mode == "--check") return Check(hub, config);

        ApplicationConfiguration.Initialize();
        if (mode == "--demo")
        {
            Demo();
            return 0;
        }

        using var only = new Mutex(true, @"Local\V4ULT.Timers", out var first);
        if (first) Application.Run(new Tray(hub, config, passedOn));
        return 0;
    }

    /// A windowed program has no console of its own: borrow the caller's unless output is redirected.
    static void UseConsole()
    {
        if (GetStdHandle(-11) == IntPtr.Zero) AttachConsole(-1);
    }

    static int Fail(string message)
    {
        UseConsole();
        Console.Error.WriteLine(message);
        return 2;
    }

    static int Check(Uri address, string config)
    {
        UseConsole();
        using var hub = new HubClient(address, config);
        if (!hub.ReadToken())
        {
            Console.WriteLine("config: no token in the file (missing, unreadable or not the expected shape)");
            return 1;
        }
        Console.WriteLine("config: ok");
        try
        {
            var listing = hub.GetTimers(null, helper: false).GetAwaiter().GetResult();
            Console.WriteLine($"hub: answers, {listing.Timers.Count(t => t.State == "running")} timers running");
            return 0;
        }
        catch (HttpRequestException e) when (e.StatusCode is { } status)
        {
            Console.WriteLine($"hub: answered with HTTP {(int)status}");
        }
        catch (Exception)
        {
            Console.WriteLine("hub: no usable answer");
        }
        return 1;
    }

    /// One popup, gone after a button press or 15 seconds. It talks to no hub.
    static void Demo()
    {
        var context = new ApplicationContext();
        using var menu = new Control(); // installs the UI synchronization context
        using var popups = new Popups(SynchronizationContext.Current!);
        using var limit = new System.Windows.Forms.Timer { Interval = 15_000, Enabled = true };
        limit.Tick += (_, _) => context.ExitThread();
        popups.Show("demo", "Demo timer", Words.Body(600, 0, DateTime.Now), context.ExitThread, context.ExitThread);
        Application.Run(context);
    }
}
