using System.Net;
using System.Net.Http.Headers;
using System.Net.Http.Json;
using System.Runtime.InteropServices;
using System.Text.Json;

namespace V4ult.Timers;

/// Windows' own call, documented to count on through sleep.
static class Clock
{
    [DllImport("kernel32.dll")]
    static extern ulong GetTickCount64();

    public static long Ms => (long)GetTickCount64();
}

/// Talks to one hub. Every message it returns or reports is fixed text, or the hub's own refusal.
public sealed class HubClient : IDisposable
{
    static readonly JsonSerializerOptions Json = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        PropertyNameCaseInsensitive = true,
        RespectNullableAnnotations = true,
        RespectRequiredConstructorParameters = true,
    };

    const string NoToken = "No token in the config file";
    const string NoAnswer = "The hub did not answer";

    readonly Uri _timers;
    readonly string _configPath;
    readonly TimeSpan _grace;
    // No redirects and no proxy: the token goes to the given address and nowhere else.
    readonly HttpClient _http = new(new SocketsHttpHandler { AllowAutoRedirect = false, UseProxy = false })
    {
        Timeout = Timeout.InfiniteTimeSpan,
        MaxResponseContentBufferSize = 1_000_000,
    };
    AuthenticationHeaderValue? _auth;

    public HubClient(Uri hub, string configPath, TimeSpan? grace = null)
    {
        _timers = new Uri(hub.AbsoluteUri.TrimEnd('/') + "/vault/v1/timers");
        _configPath = configPath;
        _grace = grace ?? TimeSpan.FromSeconds(10);
    }

    public bool ReadToken()
    {
        _auth = null;
        try
        {
            // ReadAllText drops a BOM.
            using var config = JsonDocument.Parse(File.ReadAllText(_configPath));
            var header = config.RootElement.GetProperty("mcpServers").GetProperty("v4ult")
                .GetProperty("headers").GetProperty("Authorization").GetString();
            if (header is null || header.Any(char.IsControl)) return false;
            if (AuthenticationHeaderValue.TryParse(header, out var auth)
                && string.Equals(auth.Scheme, "Bearer", StringComparison.OrdinalIgnoreCase) && auth.Parameter is { Length: > 0 })
                _auth = auth;
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or JsonException
            or KeyNotFoundException or InvalidOperationException or ArgumentException or NotSupportedException)
        {
        }
        return _auth is not null;
    }

    async Task<HttpResponseMessage> Send(HttpMethod method, string path, object? body, int wait, CancellationToken stop)
    {
        using var limit = CancellationTokenSource.CreateLinkedTokenSource(stop);
        limit.CancelAfter(TimeSpan.FromSeconds(wait) + _grace);
        using var request = new HttpRequestMessage(method, _timers.AbsoluteUri + path);
        request.Headers.Authorization = _auth;
        if (body is not null)
        {
            request.Content = JsonContent.Create(body);
            await request.Content.LoadIntoBufferAsync(limit.Token); // a Content-Length instead of chunks
        }
        return await _http.SendAsync(request, limit.Token); // reads the whole body within the limit
    }

    /// `after` null asks for an answer at once. `helper` tells the hub this PC shows the popups.
    public async Task<Listing> GetTimers(long? after, bool helper, CancellationToken stop = default)
    {
        var wait = after is null ? 0 : 20;
        using var reply = await Send(HttpMethod.Get, $"?after={after ?? 0}&wait={wait}{(helper ? "&helper=1" : "")}", null, wait, stop);
        if (reply.StatusCode != HttpStatusCode.OK) throw new HttpRequestException(null, null, reply.StatusCode);
        var listing = await reply.Content.ReadFromJsonAsync<Listing>(Json, stop) ?? throw new JsonException();
        if (listing.Timers.Any(t => t?.Id is null || t.Label is null)) throw new JsonException();
        return listing;
    }

    /// Null when done, else what to tell the user.
    async Task<string?> Post(string path, object? body)
    {
        if (_auth is null && !ReadToken()) return NoToken;
        try
        {
            using var reply = await Send(HttpMethod.Post, path, body, 0, default);
            if (reply.IsSuccessStatusCode) return null;
            if (reply.StatusCode == HttpStatusCode.Unauthorized)
            {
                _auth = null; // read again next time
                return "The hub refused the token";
            }
            using var error = JsonDocument.Parse(await reply.Content.ReadAsStringAsync());
            return error.RootElement.ValueKind == JsonValueKind.Object
                && error.RootElement.TryGetProperty("detail", out var detail) && detail.ValueKind == JsonValueKind.String
                ? detail.GetString() : NoAnswer;
        }
        catch (Exception e) when (e is HttpRequestException or OperationCanceledException or JsonException)
        {
            return NoAnswer;
        }
    }

    public Task<string?> Start(string text) => Post("", new { text, source = "windows" });

    /// Five more minutes: a new timer, and the one that rang is done with.
    public async Task<string?> AddFive(string id, string label) =>
        await Post("", new { duration = "5m", label, another = true, source = "windows" }) ?? await Dismiss(id);

    public Task<string?> Dismiss(string id) => Post($"/{Uri.EscapeDataString(id)}/dismiss", null);

    public Task<string?> Cancel(string id) => Post("/cancel", new { which = id });

    /// Long-polls until stopped, waiting 2 s doubling to 30 s after a failure.
    public async Task Watch(Action<Listing> listing, Action<string> state,
        Func<TimeSpan, CancellationToken, Task> pause, CancellationToken stop)
    {
        long? version = null;
        var backoff = 2;
        while (!stop.IsCancellationRequested)
        {
            try
            {
                if (_auth is null && !ReadToken())
                {
                    state(NoToken);
                }
                else
                {
                    var began = Clock.Ms;
                    var reply = await GetTimers(version, helper: true, stop);
                    // Read after a sleep, its `now` is old and would delay every ring: ask again.
                    if (Clock.Ms - began > ((version is null ? 0 : 20) * 1000) + _grace.TotalMilliseconds)
                        throw new TimeoutException();
                    listing(reply);
                    state("Connected");
                    backoff = 2;
                    // A hub that answers at once with nothing new must not make us spin.
                    if (reply.Version == version && Clock.Ms - began < 1000)
                        await pause(TimeSpan.FromSeconds(1), stop);
                    version = reply.Version;
                    continue;
                }
            }
            catch (OperationCanceledException) when (stop.IsCancellationRequested)
            {
                return;
            }
            catch (HttpRequestException e) when (e.StatusCode == HttpStatusCode.Unauthorized)
            {
                _auth = null; // the token may have changed
                state("The hub refused the token");
            }
            catch (Exception)
            {
                state("Not connected"); // whatever went wrong, the loop must go on
            }
            version = null;
            try { await pause(TimeSpan.FromSeconds(backoff), stop); }
            catch (OperationCanceledException) { return; }
            backoff = Math.Min(backoff * 2, 30);
        }
    }

    public void Dispose() => _http.Dispose();
}
