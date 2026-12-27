using V4ult.Timers;

static class BookTests
{
    public static IEnumerable<(string, Func<Task>)> All =>
    [
        Test("hub clock minutes ahead or behind: ends on time", () =>
        {
            foreach (var hubNow in new double[] { 1000 + 420, 1000 - 420 })
            {
                var pc = new Pc(hubNow);
                pc.Reply(Running("a", hubNow + 60));
                Check.Equal(TimeSpan.FromSeconds(60), pc.Book.NextWake(), "next wake");
                pc.Pass(59);
                Check.Equal(0, pc.Book.Due().Count, "before the end");
                pc.Pass(1);
                Check.Equal("a", pc.Book.Due().Single().Timer.Id);
            }
        }),
        Test("connection drops: rings once, not again after reconnecting", () =>
        {
            var pc = new Pc();
            pc.Reply(Running("a", pc.HubNow + 60));
            pc.Pass(60);
            Check.Equal(1, pc.Book.Due().Count, "offline ring");
            pc.Pass(5);
            pc.Reply(Ended("a", pc.HubNow - 5, "rung"));
            Check.Equal(0, pc.Book.Due().Count, "after reconnect");
            pc.Reply(Running("a", pc.HubNow - 5));
            Check.Equal(0, pc.Book.Due().Count, "hub not caught up yet");
        }),
        Test("cancelled before the end does not ring", () =>
        {
            var pc = new Pc();
            pc.Reply(Running("a", pc.HubNow + 60));
            pc.Pass(10);
            pc.Reply();
            pc.Pass(100);
            Check.Equal(0, pc.Book.Due().Count);
            Check.Equal(null, pc.Book.NextWake(), "next wake");
        }),
        Test("dismissed on another device does not ring", () =>
        {
            var pc = new Pc();
            pc.Reply(Running("a", pc.HubNow + 60));
            pc.Pass(70);
            pc.Reply();
            Check.Equal(0, pc.Book.Due().Count);
        }),
        Test("dismissed on another device after ringing here: its popup goes", () =>
        {
            var pc = new Pc();
            pc.Reply(Running("a", pc.HubNow + 60));
            pc.Pass(60);
            pc.Book.Due();
            Check.Equal(0, pc.Reply(Ended("a", pc.HubNow, "rung")).Count, "still listed");
            Check.Equal("a", pc.Reply().Single());
        }),
        Test("undo of a cancel rings", () =>
        {
            var pc = new Pc();
            var end = pc.HubNow + 60;
            pc.Reply(Running("a", end));
            pc.Reply();
            pc.Reply(Running("a", end));
            pc.Pass(60);
            Check.Equal(1, pc.Book.Due().Count);
        }),
        Test("already rung at first contact: only if under 120 s ago", () =>
        {
            var pc = new Pc();
            pc.Reply(Ended("new", pc.HubNow - 119, "rung"), Ended("old", pc.HubNow - 121, "rung"), Ended("missed", pc.HubNow - 300, "missed"));
            Check.Equal("new", pc.Book.Due().Single().Timer.Id);
        }),
        Test("asleep over the end: rings on wake, with how late", () =>
        {
            var pc = new Pc();
            pc.Reply(Running("a", pc.HubNow + 60));
            pc.Pass(60 + 1800);
            Check.Equal(1800d, pc.Book.Due().Single().Late);
        }),
        Test("asleep and the reply comes before the tick: still rings", () =>
        {
            var pc = new Pc();
            pc.Reply(Running("a", pc.HubNow + 60));
            pc.Pass(60 + 1800);
            pc.Reply();
            Check.Equal(1, pc.Book.Due().Count);
        }),
        Test("more than an hour late: silent", () =>
        {
            var pc = new Pc();
            pc.Reply(Running("a", pc.HubNow + 60));
            pc.Pass(60 + 3601);
            Check.Equal(0, pc.Book.Due().Count);
        }),
        Test("hub restart does not ring twice", () =>
        {
            var pc = new Pc();
            var end = pc.HubNow + 10;
            pc.Reply(Running("a", end));
            pc.Pass(10);
            pc.Book.Due();
            pc.Reply(Ended("a", end, "rung"));
            pc.Reply(Ended("a", end, "missed"));
            Check.Equal(0, pc.Book.Due().Count);
        }),
        Test("running list has time left, soonest first", () =>
        {
            var pc = new Pc();
            pc.Reply(Running("b", pc.HubNow + 90), Running("a", pc.HubNow + 30), Ended("c", pc.HubNow - 5, "rung"));
            Check.Equal("a:30,b:90", string.Join(",", pc.Book.Running().Select(r => $"{r.Timer.Id}:{r.Left}")));
        }),
        Test("popup and menu texts", () =>
        {
            Check.Equal("10 min|1 min 30 s|1 h 30 min|5 s|24 h", string.Join("|", new[] { 600, 90, 5400, 5, 86400 }.Select(Words.Length)));
            Check.Equal("7:42|1:02:05|0:01", string.Join("|", new[] { 462, 3725, 0.2 }.Select(Words.Left)));
            var now = new DateTime(2026, 1, 1, 14, 35, 0);
            Check.Equal("Time's up (10 min)", Words.Body(600, 3, now));
            Check.Equal("Ended 14:05", Words.Body(600, 1800, now));
        }),
    ];

    static (string, Func<Task>) Test(string name, Action body) => ("book: " + name, () => { body(); return Task.CompletedTask; });

    static HubTimer Running(string id, double end) => new(id, "", 60, end - 60, end, "running");

    static HubTimer Ended(string id, double end, string state) => new(id, "", 60, end - 60, end, state);

    /// A PC whose monotonic clock starts at 0, talking to a hub whose clock reads HubNow.
    sealed class Pc
    {
        double _mono;
        public double HubNow;
        public TimerBook Book;

        public Pc(double hubNow = 100_000)
        {
            HubNow = hubNow;
            Book = new TimerBook(() => _mono);
        }

        public void Pass(double seconds) { _mono += seconds; HubNow += seconds; }

        public IReadOnlyList<string> Reply(params HubTimer[] timers) => Book.Apply(new Listing(HubNow, 1, true, [.. timers]));
    }
}
