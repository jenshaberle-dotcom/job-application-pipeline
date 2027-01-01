#if SOCIAL_DESKTOP
using System.Diagnostics;
using System.Text.Json;
using System.Text;
using System.Text.RegularExpressions;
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
        bool reviewSmoke = args.SequenceEqual(new[] { "--registry-review", "--smoke" });
        bool review = reviewSmoke || args.SequenceEqual(new[] { "--registry-review" });
        bool testing = args.SequenceEqual(new[] { "--smoke" });
        if (args.Length != 0 && !testing && !review) return 2;
        using var single = new Mutex(true, @"Local\JAP.Classic.Preview", out bool first);
        if (!first) return review ? 3 : 0;
        ApplicationConfiguration.Initialize();
        using var form = new Form { Text = review ? Title + " · Offline-Prüfmodus" : Title, Width = 1520, Height = 920 };
        using var view = new WebView2 { Dock = DockStyle.Fill };
        form.Controls.Add(view);
        var root = AppContext.BaseDirectory;
        using var child = new Process { StartInfo = new ProcessStartInfo(@"C:\Python314\python.exe")
        {
            WorkingDirectory = root, UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardInput = true, RedirectStandardOutput = true,
            ArgumentList = { "-I", "-B", "-S", Path.Combine(root, "social_desktop.py") }
        }};
        if (review) child.StartInfo.ArgumentList.Add("--registry-review");
        if (reviewSmoke) child.StartInfo.ArgumentList.Add("--smoke");
        int status = 1;
        try
        {
            child.Start();
            form.Shown += async (_, _) =>
            {
                try
                {
                    var port = await child.StandardOutput.ReadLineAsync().WaitAsync(TimeSpan.FromSeconds(10));
                    if (review)
                    {
                        if (port?.StartsWith("review:", StringComparison.Ordinal) != true)
                            throw new IOException("Offline-Prüfmodus nicht bestätigt.");
                        port = port[7..];
                    }
                    if (!ushort.TryParse(port, out var number) || number == 0) throw new IOException("Lokaler Start fehlgeschlagen.");
                    string home = $"http://127.0.0.1:{number}/";
                    var env = await CoreWebView2Environment.CreateAsync(null, Path.Combine(reviewSmoke ? root : Runtime, review ? "RegistryReviewWebView" : "WebView"),
                        new CoreWebView2EnvironmentOptions("--disk-cache-size=67108864"));
                    await view.EnsureCoreWebView2Async(env);
                    var core = view.CoreWebView2;
                    core.NavigationStarting += (_, e) => e.Cancel = e.Uri != home;
                    if (review)
                    {
                        core.AddWebResourceRequestedFilter("*", CoreWebView2WebResourceContext.All);
                        core.WebResourceRequested += (_, e) =>
                        {
                            if (e.Request.Method != "GET" || !e.Request.Uri.StartsWith(home, StringComparison.Ordinal))
                                e.Response = env.CreateWebResourceResponse(new MemoryStream(), 403, "Offline", "");
                        };
                        core.Settings.AreDevToolsEnabled = false;
                        core.Settings.AreDefaultContextMenusEnabled = false;
                        core.Settings.IsWebMessageEnabled = false;
                        core.DownloadStarting += (_, e) => e.Cancel = true;
                    }
                    bool busy = false;
                    core.NewWindowRequested += async (_, e) =>
                    {
                        e.Handled = true;
                        if (review || busy || core.Source != home || !e.Uri.StartsWith(home, StringComparison.Ordinal)) return;
                        var path = e.Uri[(home.Length-1)..];
                        bool observation = Regex.IsMatch(path, @"\A/observe/[a-f0-9]{64}/[a-f0-9]{64}\z");
                        if (!observation && !Regex.IsMatch(path, @"\A/open/[a-z_]+/[a-f0-9]{64}/[a-f0-9]{64}\z")) return;
                        bool userClick = e.IsUserInitiated;
                        bool smokeOriginal = testing && path.StartsWith("/open/original/", StringComparison.Ordinal);
                        if (!userClick && !smokeOriginal) return;
                        busy = true;
                        form.Text = Title + " · Stelle wird geprüft";
                        try
                        {
                            if (observation)
                            {
                                if (testing || !e.IsUserInitiated) return;
                                // Return from the WebView2 event before showing a native modal.
                                await Task.Yield();
                                if (form.IsDisposed || core.Source != home) return;
                                string? board = AskForBoard(form);
                                if (board is null) return;
                                await child.StandardInput.WriteLineAsync(path + " " + board);
                                string? result = await child.StandardOutput.ReadLineAsync();
                                if (form.IsDisposed) return;
                                if (result == "comparison")
                                {
                                    MessageBox.Show(form, "Manueller Vorschlag · unbestätigt\nName, Anschrift, Titel und Aufgaben stimmen im Vergleich überein. Domain, Identität der Stelle und Aktualität bleiben offen. Kein Link gespeichert.", "Lokaler Vergleich");
                                    return;
                                }
                                if (result != "portal")
                                    throw new IOException(result switch
                                    {
                                        "busy" => "Prüfung aktiv oder zu kurz zurückliegend. Bitte 30 Sekunden warten.",
                                        "stale" => "Auswahl veraltet. Bitte den aktuellen Stand laden.",
                                        "restricted" => "Zugriff eingeschränkt. Der bisherige Stand bleibt erhalten.",
                                        "unconfirmed" => "BA-Profil und öffentliche Seite belegen das Portal nicht eindeutig. Die Stelle bleibt offen.",
                                        _ => "Hinweis nicht prüfbar. Bitte nur eine öffentliche HTTPS-Karriereseite verwenden."
                                    });
                                core.PostWebMessageAsString("jap-board-checked");
                                return;
                            }
                            await child.StandardInput.WriteLineAsync(path);
                            var encoded = await child.StandardOutput.ReadLineAsync();
                            if (encoded is null or "-") throw new IOException("Quelle konnte nicht erneut bestätigt werden. Bitte später erneut prüfen.");
                            using var response = JsonDocument.Parse(Convert.FromBase64String(encoded));
                            var data = response.RootElement;
                            string action = data.GetProperty("action").GetString()!;
                            string url = data.GetProperty("url").GetString()!;
                            if (action != path.Split('/')[2] || !Uri.TryCreate(url, UriKind.Absolute, out var uri)
                                || uri.Scheme != "https" || uri.Port != 443 || uri.UserInfo != "" || uri.Fragment != ""
                                || url.Length > 4096 || Regex.IsMatch(url, @"[\s\\\x00-\x1f]"))
                                throw new IOException("Ungültiges Ziel.");
                            if (form.IsDisposed || core.Source != home) return;
                            if (action is "original" or "ba" or "portal" or "website")
                            {
                                bool safe = action switch
                                {
                                    "original" => IsOriginalTarget(url, uri),
                                    "ba" => Regex.IsMatch(url, @"\Ahttps://www\.arbeitsagentur\.de/jobsuche/jobdetail/[0-9]{4,6}-[A-Za-z0-9]{5,40}(?:_[A-Za-z0-9]{1,20})?(?:-[0-9]{1,8})?-S\z"),
                                    _ => Regex.IsMatch(url, @"\Ahttps://[a-z0-9.-]+\.de/[a-zA-Z0-9_/-]*\z")
                                };
                                if (!safe) throw new IOException("Ziel nicht freigegeben.");
                                // Smoke exercises the signed path but never launches another application.
                                if (testing)
                                {
                                    if (smokeOriginal && action == "original") status = 0;
                                    return;
                                }
                                if (!userClick) return;
                                try
                                {
                                    Process.Start(new ProcessStartInfo(url) { UseShellExecute = true })?.Dispose();
                                }
                                catch (System.ComponentModel.Win32Exception)
                                {
                                    throw new IOException("Windows konnte den Standardbrowser nicht öffnen.");
                                }
                                return;
                            }
                            if (testing || action is not ("linked_candidate" or "employer_url" or "comparison_url" or "board_url"))
                                throw new IOException("Aktion nicht freigegeben.");
                            await ShowComparison(env, form, url, Encoding.UTF8.GetBytes(data.GetProperty("html").GetString()!));
                        }
                        catch (Exception ex)
                        {
                            if (!testing && !reviewSmoke && !form.IsDisposed) MessageBox.Show(form, ex.Message, Title);
                        }
                        finally
                        {
                            busy = false;
                            if (!form.IsDisposed) form.Text = Title;
                            if (testing) form.Close();
                        }
                    };
                    core.Navigate(home);
                    if (review)
                    {
                        for (int i = 0; i < 60; i++)
                        {
                            await Task.Delay(200);
                            if (await core.ExecuteScriptAsync("!!document.querySelector('[data-registry-review]')") != "true") continue;
                            if (!reviewSmoke) { status = 0; return; }
                            await core.ExecuteScriptAsync("Array.from(document.querySelectorAll('nav button')).find(b=>b.innerText.includes('Connectoren'))?.click()");
                            await Task.Delay(200);
                            if (await core.ExecuteScriptAsync("!!document.querySelector('section[data-snapshot=loaded]') && !document.querySelector('a[href]')") == "true")
                            {
                                status = 0;
                                break;
                            }
                        }
                        if (!form.IsDisposed) form.Close();
                        return;
                    }
                    if (!testing) { status = 0; return; }
                    for (int i = 0; i < 50; i++)
                    {
                        await Task.Delay(250);
                        if (await core.ExecuteScriptAsync("!!document.querySelector('.ow-job-list > button')") != "true") continue;
                        await core.ExecuteScriptAsync("Array.from(document.querySelectorAll('.ow-job-list > button')).find(x=>x.innerText.includes('Bestätigt'))?.click()");
                        await Task.Delay(400);
                        await Capture(core, "Classic");
                        await core.ExecuteScriptAsync("document.querySelector('.ow-job-detail a[href^=\"/open/original/\"]')?.click()");
                        await Task.Delay(500);
                        if (!busy && !form.IsDisposed) form.Close();
                        return;
                    }
                    form.Close();
                }
                catch (Exception ex)
                {
                    if (!testing && !reviewSmoke && !form.IsDisposed) MessageBox.Show(form, ex.Message, Title);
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
                if (!child.WaitForExit(6000)) { child.Kill(); status = 1; }
                else if (review && child.ExitCode != 0) status = 1;
            }
        }
        return status;
    }

    static string? AskForBoard(Form owner)
    {
        using var prompt = new Form {
            Text = "Öffentliche Karriereseite prüfen", ClientSize = new Size(570, 175),
            FormBorderStyle = FormBorderStyle.FixedDialog, StartPosition = FormStartPosition.CenterParent,
            MinimizeBox = false, MaximizeBox = false, ShowInTaskbar = false
        };
        var label = new Label { Left = 16, Top = 14, Width = 536, Height = 66,
            Text = "Öffentlichen HTTPS-Link zur Stellenliste oder bei fehlender Profil-Website zur Detailanzeige (.html) eingeben. JAP ruft die Seite zum Vergleich ab. Keine privaten Daten oder Bewerbungslinks." };
        var entry = new TextBox { Left = 16, Top = 85, Width = 536, Multiline = true, Height = 28 };
        var check = new Button { Left = 290, Top = 130, Width = 130, Height = 30,
            Text = "Hinweis prüfen", DialogResult = DialogResult.OK };
        var cancel = new Button { Left = 430, Top = 130, Width = 122, Height = 30,
            Text = "Abbrechen", DialogResult = DialogResult.Cancel };
        prompt.CancelButton = cancel;
        prompt.Controls.AddRange(new Control[] { label, entry, check, cancel });
        if (prompt.ShowDialog(owner) != DialogResult.OK) return null;
        string board = entry.Text;
        if (board.Length <= 240 && Regex.IsMatch(board, @"\Ahttps://(?:www\.)?[a-z][a-z0-9-]{1,60}[a-z0-9]\.de/(?:stellenleser|stellenangebote|jobs|karriere)/[a-z][a-z0-9-]{12,175}\.html\z"))
            return board;
        if (!Regex.IsMatch(board, @"\Ahttps://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.de/(?:stellenangebote|karriere|jobs|jobs-karriere)/\z"))
            throw new IOException("Nur öffentliche .de-Stellenlisten oder direkte .html-Stellenanzeigen ohne Parameter.");
        return board;
    }

    static async Task Capture(CoreWebView2 core, string name)
    {
        var dir = Directory.CreateDirectory(Path.Combine(Runtime, "Evidence"));
        using var file = File.Create(Path.Combine(dir.FullName, name + ".png"));
        await core.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png, file);
    }

    // The local server has rechecked this exact signed source. Reject URL
    // normalization or command-like input before dispatching to Windows.
    static bool IsOriginalTarget(string url, Uri uri)
    {
        if (uri.HostNameType != UriHostNameType.Dns || uri.IsLoopback || uri.AbsoluteUri != url
            || !Regex.IsMatch(url, @"\Ahttps://[a-z0-9.-]+\.[a-z]{2,}/[A-Za-z0-9_.*()+~%/-]+(?:\?[A-Za-z0-9_.~%=&+-]+)?\z")
            || uri.AbsolutePath.Contains("//"))
            return false;
        if (!Regex.IsMatch(url, @"%(?![89A-Fa-f][A-Fa-f0-9]|20)")) return true;
        // Match the reader's child slug only. Never decode or rewrite the signed URL.
        return uri.Query.Length == 0 && !url.Contains('?')
            && Regex.IsMatch(uri.AbsolutePath,
                @"\A/(?:[A-Za-z0-9_.~()+-]+/)*[A-Za-z0-9_-]+(?:(?:\*|%2[Aa])[A-Za-z0-9_-]+)+/?\z");
    }

    static async Task ShowComparison(CoreWebView2Environment env, Form parent, string url, byte[] body)
    {
        using var window = new Form { Text = "Vergleich · " + new Uri(url).Host, Width = 1120, Height = 820 };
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
            throw new IOException("Vergleich konnte nicht geladen werden.");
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
        await closed.Task;
    }
}
#endif
