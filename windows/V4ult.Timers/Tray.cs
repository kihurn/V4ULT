using Microsoft.Win32;

namespace V4ult.Timers;

/// The tray icon. Everything here runs on the UI thread.
internal sealed class Tray : ApplicationContext
{
    const string RunKey = @"Software\Microsoft\Windows\CurrentVersion\Run";
    const string RunName = "V4ULT.Timers";

    readonly HubClient _hub;
    readonly TimerBook _book = new(() => Clock.Ms / 1000.0);
    readonly ContextMenuStrip _menu = new();
    readonly NotifyIcon _icon;
    readonly Popups _popups;
    readonly System.Windows.Forms.Timer _wake = new() { Interval = 1000 };
    readonly CancellationTokenSource _stop = new();
    readonly string _startCommand;
    NewTimerWindow? _newTimer;
    string _state = "Connecting";

    public Tray(Uri hub, string config, IEnumerable<string> passedOn)
    {
        _hub = new HubClient(hub, config);
        _popups = new Popups(SynchronizationContext.Current!); // set when the menu control was made
        _startCommand = string.Join(" ", passedOn.Prepend(Environment.ProcessPath!).Select(a => $"\"{a}\""));
        _icon = new NotifyIcon { Icon = SystemIcons.Information, ContextMenuStrip = _menu, Visible = true };
        SetState(_state);
        _menu.Opening += (_, e) => { FillMenu(); e.Cancel = false; };
        _wake.Tick += (_, _) => Ring();
        _wake.Start();
        _ = _hub.Watch(Update, SetState, Task.Delay, _stop.Token);
    }

    void Update(Listing listing)
    {
        foreach (var id in _book.Apply(listing)) _popups.Hide(id);
        Ring();
    }

    void Ring()
    {
        foreach (var (timer, late) in _book.Due())
        {
            var label = timer.Label;
            _popups.Show(timer.Id, label.Length > 0 ? label : "Timer", Words.Body(timer.Seconds, late, DateTime.Now),
                done: () => Tell(_hub.Dismiss(timer.Id)),
                addFive: () => Tell(_hub.AddFive(timer.Id, label)));
        }
        var next = _book.NextWake()?.TotalMilliseconds ?? 1000;
        _wake.Interval = (int)Math.Clamp(Math.Ceiling(next), 50, 1000);
    }

    async void Tell(Task<string?> request)
    {
        if (await request is { } problem) _icon.ShowBalloonTip(5000, "V4ULT Timers", problem, ToolTipIcon.Warning);
    }

    void SetState(string state)
    {
        _state = state;
        _icon.Text = "V4ULT Timers: " + state;
    }

    void FillMenu()
    {
        while (_menu.Items.Count > 0) _menu.Items[0].Dispose();
        Add(_state, null).Enabled = false;
        _menu.Items.Add(new ToolStripSeparator());
        var running = _book.Running();
        if (running.Count == 0) Add("No timers running", null).Enabled = false;
        foreach (var (timer, left) in running)
        {
            var name = timer.Label.Length > 0 ? timer.Label.Replace("&", "&&") : "Timer";
            Add($"{name}  {Words.Left(left)}", () => Tell(_hub.Cancel(timer.Id))).ToolTipText = "Cancel this timer";
        }
        _menu.Items.Add(new ToolStripSeparator());
        Add("New timer...", NewTimer);
        using var run = Registry.CurrentUser.OpenSubKey(RunKey);
        var on = run?.GetValue(RunName) is not null;
        Add("Start with Windows", () => SetStartWithWindows(!on)).Checked = on;
        Add("Quit", ExitThread);
    }

    ToolStripMenuItem Add(string text, Action? click)
    {
        var item = new ToolStripMenuItem(text);
        if (click is not null) item.Click += (_, _) => click();
        _menu.Items.Add(item);
        return item;
    }

    void SetStartWithWindows(bool on)
    {
        using var run = Registry.CurrentUser.CreateSubKey(RunKey);
        if (on) run.SetValue(RunName, _startCommand);
        else run.DeleteValue(RunName, throwOnMissingValue: false);
    }

    void NewTimer()
    {
        if (_newTimer is null || _newTimer.IsDisposed) _newTimer = new NewTimerWindow(_hub.Start);
        _newTimer.Show();
        _newTimer.Activate();
    }

    protected override void ExitThreadCore()
    {
        _stop.Cancel();
        _wake.Dispose();
        _icon.Visible = false;
        _icon.Dispose();
        _popups.Dispose();
        _hub.Dispose();
        base.ExitThreadCore();
    }
}

/// One text box, sent to the hub as `text`. A refusal is shown and the box stays.
internal sealed class NewTimerWindow : Form
{
    public NewTimerWindow(Func<string, Task<string?>> start)
    {
        Text = "New timer";
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = MinimizeBox = false;
        StartPosition = FormStartPosition.CenterScreen;
        AutoSize = true;
        AutoSizeMode = AutoSizeMode.GrowAndShrink;

        var rows = new FlowLayoutPanel { FlowDirection = FlowDirection.TopDown, AutoSize = true, Padding = new Padding(12) };
        var box = new TextBox { Width = 320, MaxLength = 200, PlaceholderText = "10m pasta", AccessibleName = "Timer" };
        var message = new Label { AutoSize = true, UseMnemonic = false, MaximumSize = new Size(320, 0) };
        var ok = new Button { Text = "Start", AutoSize = true };
        ok.Click += async (_, _) =>
        {
            if (string.IsNullOrWhiteSpace(box.Text)) return;
            ok.Enabled = false;
            var problem = await start(box.Text);
            if (IsDisposed) return;
            if (problem is null) Close();
            else (message.Text, ok.Enabled) = (problem, true);
        };
        rows.Controls.AddRange([box, ok, message]);
        Controls.Add(rows);
        AcceptButton = ok;
        KeyPreview = true;
        KeyDown += (_, e) => { if (e.KeyCode == Keys.Escape) Close(); };
    }
}
