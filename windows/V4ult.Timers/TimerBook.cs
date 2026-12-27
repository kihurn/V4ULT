namespace V4ult.Timers;

public sealed record HubTimer(string Id, string Label, int Seconds, double StartedAt, double EndsAt, string State);

public sealed record Listing(double Now, long Version, bool Helper, List<HubTimer> Timers);

/// A timer to pop up now, and how many seconds after its end this is.
public sealed record Ring(HubTimer Timer, double Late);

/// What this PC knows about the hub's timers, so they ring without the hub.
/// The clock is monotonic seconds that keep counting while the computer sleeps.
/// Not thread safe: the tray app uses it on its UI thread only.
public sealed class TimerBook(Func<double> monotonicSeconds)
{
    const double FreshEnd = 120;      // unknown and already rung: ring only if this recent
    const double TooLate = 3600;      // known and overslept: ring up to this late
    const double HubListsEnded = 600; // the hub lists rung and missed timers this long

    readonly Dictionary<string, HubTimer> _waiting = [];
    readonly Dictionary<string, double> _rung = []; // id to end
    double _offset; // hub clock minus monotonic clock

    double HubNow => monotonicSeconds() + _offset;

    /// Returns the ids that rang here and were since dismissed elsewhere: their popups can go.
    public IReadOnlyList<string> Apply(Listing listing)
    {
        _offset = listing.Now - monotonicSeconds();
        var listed = listing.Timers.Select(t => t.Id).ToHashSet();
        // Gone while the hub would still list it: cancelled or dismissed. Ended longer ago: we cannot tell, so it rings.
        foreach (var gone in _waiting.Values.Where(t => !listed.Contains(t.Id) && listing.Now - t.EndsAt <= HubListsEnded).ToList())
            _waiting.Remove(gone.Id);
        foreach (var timer in listing.Timers)
        {
            if (_rung.ContainsKey(timer.Id)) continue;
            if (timer.State == "running" || (!_waiting.ContainsKey(timer.Id) && listing.Now - timer.EndsAt < FreshEnd))
                _waiting[timer.Id] = timer;
        }
        return [.. _rung.Where(r => !listed.Contains(r.Key) && listing.Now - r.Value <= HubListsEnded).Select(r => r.Key)];
    }

    /// Timers to ring now. Each id is returned once.
    public IReadOnlyList<Ring> Due()
    {
        var now = HubNow;
        var due = _waiting.Values.Where(t => t.EndsAt <= now).OrderBy(t => t.EndsAt).ToList();
        foreach (var timer in due)
        {
            _waiting.Remove(timer.Id);
            _rung[timer.Id] = timer.EndsAt;
        }
        return [.. due.Where(t => now - t.EndsAt <= TooLate).Select(t => new Ring(t, now - t.EndsAt))];
    }

    public TimeSpan? NextWake() =>
        _waiting.Count == 0 ? null : TimeSpan.FromSeconds(Math.Max(0, _waiting.Values.Min(t => t.EndsAt) - HubNow));

    public IReadOnlyList<(HubTimer Timer, double Left)> Running()
    {
        var now = HubNow;
        return [.. _waiting.Values.Where(t => t.EndsAt > now).OrderBy(t => t.EndsAt).Select(t => (t, t.EndsAt - now))];
    }
}

public static class Words
{
    public static string Length(int seconds)
    {
        var parts = new[] { (seconds / 3600, "h"), (seconds / 60 % 60, "min"), (seconds % 60, "s") };
        return string.Join(" ", parts.Where(p => p.Item1 > 0).Select(p => $"{p.Item1} {p.Item2}"));
    }

    /// "7:42" or "1:02:05".
    public static string Left(double seconds)
    {
        var t = TimeSpan.FromSeconds(Math.Ceiling(seconds));
        return t.TotalHours >= 1 ? $"{(int)t.TotalHours}:{t:mm\\:ss}" : $"{t.Minutes}:{t:ss}";
    }

    /// Two minutes late or more (the computer slept) says when it ended, in this PC's time.
    public static string Body(int seconds, double late, DateTime now) => late < 120
        ? $"Time's up ({Length(seconds)})"
        : $"Ended {now.AddSeconds(-late).ToString("HH:mm", System.Globalization.CultureInfo.InvariantCulture)}";
}
