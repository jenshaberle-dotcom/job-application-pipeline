#if SOCIAL_DESKTOP
using System.Diagnostics;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace JAP.ControlCenter.Desktop;

internal static class SocialDesktop
{
    const string Runtime = @"C:\Development\Runtime\JAP\Preview";
    const string Title = "JAP Classic Preview";

    [STAThread]
    static int Main(string[] args)
    {
        using var single = new Mutex(true, @"Local\JAP.Classic.Preview", out bool first);
        if (!first) return 0;
        ApplicationConfiguration.Initialize();
        using var form = new Form { Text = Title, Width = 1520, Height = 920 };
        using var view = new WebView2 { Dock = DockStyle.Fill };
        form.Controls.Add(view);
        var root = AppContext.BaseDirectory;
        using var child = new Process { StartInfo = new ProcessStartInfo(@"C:\Python314\python.exe")
        {
            WorkingDirectory = root, UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardInput = true, RedirectStandardOutput = true,
            ArgumentList = { "-I", "-B", "-S", Path.Combine(root, "social_desktop.py") }
        }};
        bool testing = args.SequenceEqual(new[] { "--smoke" });
        int status = 1;
        try
        {
            child.Start();
            form.Shown += async (_, _) =>
            {
                try
                {
                    var port = await child.StandardOutput.ReadLineAsync().WaitAsync(TimeSpan.FromSeconds(10));
                    if (!ushort.TryParse(port, out var number) || number == 0) throw new IOException("Lokaler Start fehlgeschlagen.");
                    string home = $"http://127.0.0.1:{number}/";
                    var env = await CoreWebView2Environment.CreateAsync(null, Path.Combine(Runtime, "WebView"),
                        new CoreWebView2EnvironmentOptions("--disk-cache-size=67108864"));
                    await view.EnsureCoreWebView2Async(env);
                    var core = view.CoreWebView2;
                    core.NavigationStarting += (_, e) => e.Cancel = e.Uri != home;
                    bool busy = false;
                    core.NewWindowRequested += async (_, e) =>
                    {
                        e.Handled = true;
                        string url = e.Uri;
                        if (busy || (!testing && !e.IsUserInitiated) || !Uri.TryCreate(url, UriKind.Absolute, out var uri)
                            || uri.Scheme != "https" || url.Length > 4096 || url.Contains('\n') || url.Contains('\r')) return;
                        busy = true;
                        form.Text = Title + " · Stelle wird geprüft";
                        try
                        {
                            await child.StandardInput.WriteLineAsync(url);
                            var encoded = await child.StandardOutput.ReadLineAsync();
                            if (encoded is null or "-") throw new IOException("Aktuelle Bestätigung fehlt. Bitte später erneut versuchen.");
                            await ShowOriginal(env, form, url, Convert.FromBase64String(encoded), testing);
                            if (testing) status = 0;
                        }
                        catch (Exception ex)
                        {
                            if (!testing && !form.IsDisposed) MessageBox.Show(form, ex.Message, Title);
                        }
                        finally
                        {
                            busy = false;
                            if (!form.IsDisposed) form.Text = Title;
                            if (testing) form.Close();
                        }
                    };
                    core.Navigate(home);
                    if (!testing) { status = 0; return; }
                    for (int i = 0; i < 50; i++)
                    {
                        await Task.Delay(250);
                        if (await core.ExecuteScriptAsync("!!document.querySelector('.ow-job-list > button')") != "true") continue;
                        await core.ExecuteScriptAsync("Array.from(document.querySelectorAll('.ow-job-list > button')).find(x=>x.innerText.includes('Bestätigt'))?.click()");
                        await Task.Delay(400);
                        await Capture(core, "Classic");
                        await core.ExecuteScriptAsync("document.querySelector('.ow-job-detail a')?.click()");
                        await Task.Delay(500);
                        if (!busy && !form.IsDisposed) form.Close();
                        return;
                    }
                    form.Close();
                }
                catch (Exception ex)
                {
                    if (!testing && !form.IsDisposed) MessageBox.Show(form, ex.Message, Title);
                    form.Close();
                }
            };
            Application.Run(form);
        }
        finally
        {
            if (!child.HasExited)
            {
                child.StandardInput.Close();
                if (!child.WaitForExit(6000)) child.Kill();
            }
        }
        return status;
    }

    static async Task Capture(CoreWebView2 core, string name)
    {
        var dir = Directory.CreateDirectory(Path.Combine(Runtime, "Evidence"));
        using var file = File.Create(Path.Combine(dir.FullName, name + ".png"));
        await core.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png, file);
    }

    static async Task ShowOriginal(CoreWebView2Environment env, Form parent, string url, byte[] body, bool testing)
    {
        using var window = new Form { Text = "Original · " + new Uri(url).Host, Width = 1120, Height = 820 };
        using var reader = new WebView2 { Dock = DockStyle.Fill };
        window.Controls.Add(reader);
        var closed = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
        window.FormClosed += (_, _) => closed.TrySetResult(true);
        window.Show(parent);
        await reader.EnsureCoreWebView2Async(env);
        var core = reader.CoreWebView2;
        core.Settings.IsScriptEnabled = false;
        core.Settings.AreDefaultContextMenusEnabled = false;
        core.NewWindowRequested += (_, e) => e.Handled = true;
        core.NavigationStarting += (_, e) => e.Cancel = e.Uri != url;
        core.AddWebResourceRequestedFilter("*", CoreWebView2WebResourceContext.All);
        core.WebResourceRequested += (_, e) =>
        {
            bool allowed = e.Request.Uri == url && e.ResourceContext == CoreWebView2WebResourceContext.Document;
            e.Response = env.CreateWebResourceResponse(new MemoryStream(allowed ? body : Array.Empty<byte>()),
                allowed ? 200 : 403, allowed ? "OK" : "Blocked",
                "Content-Type: text/html; charset=utf-8\r\nCache-Control: no-store\r\nContent-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; form-action 'none'; base-uri 'none'");
        };
        var loaded = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
        core.NavigationCompleted += (_, e) => loaded.TrySetResult(e.IsSuccess);
        core.Navigate(url);
        if (!await loaded.Task.WaitAsync(TimeSpan.FromSeconds(10)) || core.Source != url)
            throw new IOException("Original konnte nicht geladen werden.");
        var visible = await core.ExecuteScriptAsync("""
            (() => {
                const heading = document.querySelector('h1');
                if (!heading) return false;
                const style = document.createElement('style');
                style.textContent = 'body{max-width:48rem;margin:2rem auto;padding:0 2rem;font:17px/1.55 Segoe UI,sans-serif;color:#162f43} h1{font-size:1.65rem;line-height:1.25} nav,footer,iframe,form,script,svg,img{display:none} a{color:inherit;text-decoration:none;pointer-events:none}';
                document.head.appendChild(style);
                heading.scrollIntoView({block:'start'});
                return heading.innerText.trim().length > 0;
            })()
            """);
        if (visible != "true") throw new IOException("Die Stellenüberschrift fehlt.");
        if (testing)
        {
            await Task.Delay(500);
            if (await core.ExecuteScriptAsync("!!document.querySelector('h1')") != "true") throw new IOException();
            await Capture(core, "Original");
            window.Close();
        }
        await closed.Task;
    }
}
#endif
