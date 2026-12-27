using Microsoft.Win32;
using Windows.Data.Xml.Dom;
using Windows.UI.Notifications;

namespace V4ult.Timers;

/// Windows toasts with Done and +5 min, or a small window when toasts are off.
/// Buttons work while this program runs, so it takes its toasts with it when it closes.
internal sealed class Popups : IDisposable
{
    const string AppId = "V4ULT.Timers";

    const string Template = """
        <toast scenario="alarm">
          <visual><binding template="ToastGeneric"><text/><text/></binding></visual>
          <actions>
            <action content="Done" arguments="done" activationType="foreground"/>
            <action content="+5 min" arguments="add" activationType="foreground"/>
          </actions>
          <audio src="ms-winsoundevent:Notification.Looping.Alarm" loop="true"/>
        </toast>
        """;

    readonly SynchronizationContext _ui;
    readonly Dictionary<string, ToastNotification> _toasts = []; // events stop if the objects are collected
    readonly Dictionary<string, PopupWindow> _windows = [];

    public Popups(SynchronizationContext ui)
    {
        _ui = ui;
        using var key = Registry.CurrentUser.CreateSubKey(@"Software\Classes\AppUserModelId\" + AppId);
        key.SetValue("DisplayName", "V4ULT Timers");
    }

    public void Show(string id, string title, string body, Action done, Action addFive)
    {
        void Window()
        {
            var window = _windows[id] = new PopupWindow(title, body, done, addFive);
            window.FormClosed += (_, _) => _windows.Remove(id);
            window.Show();
        }
        try
        {
            var notifier = ToastNotificationManager.CreateToastNotifier(AppId);
            if (TurnedOff(notifier))
            {
                Window();
                return;
            }
            var xml = new XmlDocument();
            xml.LoadXml(Template);
            var texts = xml.GetElementsByTagName("text");
            texts[0].AppendChild(xml.CreateTextNode(title));
            texts[1].AppendChild(xml.CreateTextNode(body));
            var toast = new ToastNotification(xml);
            if (id.Length <= 64) toast.Tag = id;
            toast.Activated += (_, e) =>
            {
                var button = (e as ToastActivatedEventArgs)?.Arguments;
                if (button == "done") _ui.Post(_ => done(), null);
                else if (button == "add") _ui.Post(_ => addFive(), null);
            };
            toast.Failed += (_, _) => _ui.Post(_ => Window(), null);
            _toasts[id] = toast;
            notifier.Show(toast);
        }
        catch (Exception)
        {
            Window(); // a timer must not end silently
        }
    }

    /// Does nothing for a popup that is already gone.
    public void Hide(string id)
    {
        if (_windows.TryGetValue(id, out var window)) window.Close();
        if (!_toasts.Remove(id, out var toast)) return;
        try { ToastNotificationManager.CreateToastNotifier(AppId).Hide(toast); }
        catch (Exception) { }
    }

    static bool TurnedOff(ToastNotifier notifier)
    {
        try
        {
            return notifier.Setting != NotificationSetting.Enabled;
        }
        catch (Exception)
        {
            return false; // Windows has no setting for an app that never showed a toast
        }
    }

    public void Dispose()
    {
        if (_toasts.Count == 0) return;
        try { ToastNotificationManager.History.Clear(AppId); }
        catch (Exception) { }
    }
}

internal sealed class PopupWindow : Form
{
    readonly System.Windows.Forms.Timer _sound = new() { Interval = 3000, Enabled = true };

    public PopupWindow(string title, string body, Action done, Action addFive)
    {
        Text = "V4ULT Timers";
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = MinimizeBox = false;
        StartPosition = FormStartPosition.CenterScreen;
        AutoSize = true;
        AutoSizeMode = AutoSizeMode.GrowAndShrink;

        var rows = new FlowLayoutPanel { FlowDirection = FlowDirection.TopDown, AutoSize = true, Padding = new Padding(16) };
        rows.Controls.Add(new Label { Text = title, AutoSize = true, UseMnemonic = false, MaximumSize = new Size(320, 0), Font = new Font(Font, FontStyle.Bold) });
        rows.Controls.Add(new Label { Text = body, AutoSize = true });
        var buttons = new FlowLayoutPanel { AutoSize = true };
        foreach (var (text, action) in new[] { ("Done", done), ("+5 min", addFive) })
        {
            var button = new Button { Text = text, AutoSize = true };
            button.Click += (_, _) => { Close(); action(); };
            buttons.Controls.Add(button);
        }
        rows.Controls.Add(buttons);
        Controls.Add(rows);

        _sound.Tick += (_, _) => System.Media.SystemSounds.Exclamation.Play();
        System.Media.SystemSounds.Exclamation.Play();
    }

    // Do not take the keyboard: a key already being typed must not press a button.
    protected override bool ShowWithoutActivation => true;

    // On top through the style (WS_EX_TOPMOST): setting TopMost takes the focus despite the above.
    protected override CreateParams CreateParams
    {
        get
        {
            var p = base.CreateParams;
            p.ExStyle |= 0x00000008;
            return p;
        }
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing) _sound.Dispose();
        base.Dispose(disposing);
    }
}
