using V4ult.Timers;

var failed = 0;
foreach (var (name, test) in BookTests.All.Concat(HubTests.All))
{
    try
    {
        await test().WaitAsync(TimeSpan.FromSeconds(20));
        Console.WriteLine($"ok   {name}");
    }
    catch (Exception e)
    {
        failed++;
        Console.WriteLine($"FAIL {name}: {e.Message}");
    }
}
Console.WriteLine(failed == 0 ? "all passed" : $"{failed} failed");
return failed == 0 ? 0 : 1;

static class Check
{
    public static void Equal<T>(T expected, T actual, string what = "value")
    {
        if (!EqualityComparer<T>.Default.Equals(expected, actual))
            throw new Exception($"{what}: expected {expected}, got {actual}");
    }

    public static void True(bool condition, string what)
    {
        if (!condition) throw new Exception(what);
    }
}
