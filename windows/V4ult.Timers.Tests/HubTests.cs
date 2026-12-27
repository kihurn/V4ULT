using System.Collections.Concurrent;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Text.Json;
using V4ult.Timers;

static class HubTests
{
    const string One = """
        {"now": 1000.5, "version": 7, "helper": true, "timers": [
          {"id": "a", "label": "pasta", "seconds": 600, "started_at": 900.0, "ends_at": 1500.0, "state": "running"}]}
        """;

    public static IEnumerable<(string, Func<Task>)> All =>
    [
        ("hub: parses a listing, sends the token, holds with after", async () =>
        {
            using var server = new FakeHub(_ => (200, One));
            using var config = new ConfigFile("made-up-1", bom: true);
            using var hub = new HubClient(server.Url, config.Path);
            var seen = await Watch(hub, listings: 2);
            var timer = seen.Listings[0].Timers.Single();
            Check.Equal(("a", "pasta", 600, 1500.0, "running"), (timer.Id, timer.Label, timer.Seconds, timer.EndsAt, timer.State));
            Check.Equal((1000.5, 7L), (seen.Listings[0].Now, seen.Listings[0].Version));
            var requests = server.Requests.ToArray();
            Check.Equal("GET /vault/v1/timers?after=0&wait=0&helper=1", requests[0].Line);
            Check.Equal("GET /vault/v1/timers?after=7&wait=20&helper=1", requests[1].Line);
            Check.Equal("Bearer made-up-1", requests[0].Authorization);
            Check.Equal(TimeSpan.FromSeconds(1), seen.Pauses.First(), "no busy loop when the hub does not hold");
        }),
        ("hub: dropped connections back off 2 s to 30 s, then recover", async () =>
        {
            // HttpClient may resend a dropped GET itself, so count the loop's pauses, not the requests.
            var down = 6;
            using var server = new FakeHub(_ => down > 0 ? null : (200, One));
            using var config = new ConfigFile("made-up-1");
            using var hub = new HubClient(server.Url, config.Path);
            var seen = await Watch(hub, listings: 1, paused: () => down--);
            Check.Equal("2,4,8,16,30,30", string.Join(",", seen.Pauses.Select(p => p.TotalSeconds)));
            Check.Equal("Not connected", seen.States.First());
            Check.Equal("Connected", seen.States.Last());
            Check.True(server.Requests.Last().Line.Contains("after=0&wait=0"), "asks for an answer at once after a failure");
        }),
        ("hub: 401 rereads the config", async () =>
        {
            using var config = new ConfigFile("old");
            using var server = new FakeHub(request =>
            {
                if (request.Authorization == "Bearer new") return (200, One);
                config.Write("new");
                return (401, """{"detail": "no"}""");
            });
            using var hub = new HubClient(server.Url, config.Path);
            var seen = await Watch(hub, listings: 1);
            Check.Equal("The hub refused the token", seen.States.First());
        }),
        ("hub: a reply that never comes times out", async () =>
        {
            var calls = 0;
            using var server = new FakeHub(_ => ++calls == 1 ? (0, "") : (200, One));
            using var config = new ConfigFile("made-up-1");
            using var hub = new HubClient(server.Url, config.Path, grace: TimeSpan.FromMilliseconds(300));
            var seen = await Watch(hub, listings: 1);
            Check.Equal("Not connected", seen.States.First());
        }),
        ("hub: a redirect is not followed, so the token stays put", async () =>
        {
            using var other = new FakeHub(_ => (200, One));
            using var server = new FakeHub(_ => (302, ""), location: other.Url + "vault/v1/timers");
            using var config = new ConfigFile("made-up-1");
            using var hub = new HubClient(server.Url, config.Path);
            Check.Equal("The hub did not answer", await hub.Start("10m"));
            Check.Equal(0, other.Requests.Count);
        }),
        ("hub: a reply that is not a listing is a failure", async () =>
        {
            var calls = 0;
            using var server = new FakeHub(_ => ++calls == 1 ? (200, "{}") : (200, One));
            using var config = new ConfigFile("made-up-1");
            using var hub = new HubClient(server.Url, config.Path);
            var seen = await Watch(hub, listings: 1);
            Check.Equal("Not connected", seen.States.First());
        }),
        ("hub: missing or unusable config is reported without its content", async () =>
        {
            using var server = new FakeHub(_ => (200, One));
            using var config = new ConfigFile("made-up-1");
            foreach (var bad in new[] { "not json", "{}", """{"mcpServers":{"v4ult":{"headers":{"Authorization":"secret"}}}}""",
                         """{"mcpServers":{"v4ult":{"headers":{"Authorization":"Bearer a\r\nb"}}}}""" })
            {
                File.WriteAllText(config.Path, bad);
                using var hub = new HubClient(server.Url, config.Path);
                Check.True(!hub.ReadToken(), "accepted: " + bad);
                Check.Equal("No token in the config file", await hub.Start("10m"));
            }
            Check.Equal(0, server.Requests.Count);
        }),
        ("hub: start, +5 min, dismiss and cancel send the contract's shapes", async () =>
        {
            using var server = new FakeHub(r => r.Line.Contains("dismiss") ? (204, "") : (201, """{"say": "ok"}"""));
            using var config = new ConfigFile("made-up-1");
            using var hub = new HubClient(server.Url, config.Path);
            Check.Equal(null, await hub.Start("10m \"pasta\""));
            Check.Equal(null, await hub.AddFive("pasta"));
            Check.Equal(null, await hub.Dismiss("a/b"));
            Check.Equal(null, await hub.Cancel("a"));
            var r = server.Requests.ToArray();
            Check.Equal("POST /vault/v1/timers", r[0].Line);
            Check.Equal("10m \"pasta\"", Field(r[0].Body, "text"));
            Check.Equal("windows", Field(r[0].Body, "source"));
            Check.Equal("5m", Field(r[1].Body, "duration"));
            Check.Equal("pasta", Field(r[1].Body, "label"));
            Check.Equal("True", Field(r[1].Body, "another"));
            Check.Equal("POST /vault/v1/timers/a%2Fb/dismiss", r[2].Line);
            Check.Equal("POST /vault/v1/timers/cancel", r[3].Line);
            Check.Equal("""{"which":"a"}""", r[3].Body);
        }),
        ("hub: a refusal shows the hub's words", async () =>
        {
            using var server = new FakeHub(_ => (422, """{"detail": "say a unit, such as 30s, 10m or 1h 30m"}"""));
            using var config = new ConfigFile("made-up-1");
            using var hub = new HubClient(server.Url, config.Path);
            Check.Equal("say a unit, such as 30s, 10m or 1h 30m", await hub.Start("x"));
        }),
    ];

    static string Field(string json, string name) => JsonDocument.Parse(json).RootElement.GetProperty(name).ToString();

    /// Runs the loop until it has delivered that many listings; pauses are recorded, not slept.
    static async Task<(List<Listing> Listings, List<TimeSpan> Pauses, List<string> States)> Watch(HubClient hub, int listings, Action? paused = null)
    {
        using var stop = new CancellationTokenSource();
        var seen = (Listings: new List<Listing>(), Pauses: new List<TimeSpan>(), States: new List<string>());
        await hub.Watch(
            listing => { seen.Listings.Add(listing); if (seen.Listings.Count == listings) stop.Cancel(); },
            seen.States.Add,
            (pause, _) => { seen.Pauses.Add(pause); paused?.Invoke(); return Task.CompletedTask; },
            stop.Token);
        return seen;
    }

    sealed record Request(string Line, string Authorization, string Body);

    /// One request per connection. A null reply drops the connection; status 0 never answers.
    sealed class FakeHub : IDisposable
    {
        readonly TcpListener _listener = new(IPAddress.Loopback, 0);
        readonly CancellationTokenSource _stop = new();
        public readonly ConcurrentQueue<Request> Requests = new();
        public Uri Url { get; }

        public FakeHub(Func<Request, (int Status, string Body)?> reply, string? location = null)
        {
            _listener.Start();
            Url = new Uri($"http://127.0.0.1:{((IPEndPoint)_listener.LocalEndpoint).Port}/");
            _ = Accept(reply, location);
        }

        async Task Accept(Func<Request, (int Status, string Body)?> reply, string? location)
        {
            while (!_stop.IsCancellationRequested)
            {
                var client = await _listener.AcceptTcpClientAsync(_stop.Token);
                _ = Serve(client, reply, location);
            }
        }

        async Task Serve(TcpClient client, Func<Request, (int Status, string Body)?> reply, string? location)
        {
            using var _ = client;
            var stream = client.GetStream();
            var head = new List<byte>();
            var one = new byte[1];
            while (!Encoding.ASCII.GetString([.. head]).EndsWith("\r\n\r\n"))
            {
                if (await stream.ReadAsync(one, _stop.Token) == 0) return;
                head.Add(one[0]);
            }
            var lines = Encoding.ASCII.GetString([.. head]).Split("\r\n");
            string Header(string name) => lines.FirstOrDefault(l => l.StartsWith(name + ":", StringComparison.OrdinalIgnoreCase))?[(name.Length + 1)..].Trim() ?? "";
            var body = new byte[int.TryParse(Header("Content-Length"), out var n) ? n : 0];
            await stream.ReadExactlyAsync(body, _stop.Token);
            var request = new Request(lines[0].Replace(" HTTP/1.1", ""), Header("Authorization"), Encoding.UTF8.GetString(body));
            Requests.Enqueue(request);
            if (reply(request) is not { } answer) return;
            if (answer.Status == 0) { await Task.Delay(Timeout.Infinite, _stop.Token); return; }
            var bytes = Encoding.UTF8.GetBytes(answer.Body);
            var extra = location is null ? "" : $"Location: {location}\r\n";
            await stream.WriteAsync(Encoding.ASCII.GetBytes(
                $"HTTP/1.1 {answer.Status} X\r\nContent-Type: application/json\r\nContent-Length: {bytes.Length}\r\n{extra}Connection: close\r\n\r\n"), _stop.Token);
            await stream.WriteAsync(bytes, _stop.Token);
        }

        public void Dispose()
        {
            _stop.Cancel();
            _listener.Stop();
        }
    }

    sealed class ConfigFile : IDisposable
    {
        public string Path { get; } = System.IO.Path.Combine(System.IO.Path.GetTempPath(), $"v4ult-timers-{Guid.NewGuid():N}.json");
        readonly bool _bom;

        public ConfigFile(string token, bool bom = false) { _bom = bom; Write(token); }

        public void Write(string token) => File.WriteAllText(Path,
            JsonSerializer.Serialize(new { mcpServers = new { v4ult = new { headers = new { Authorization = "Bearer " + token } } } }), new UTF8Encoding(_bom));

        public void Dispose() => File.Delete(Path);
    }
}
