#if SOCIAL_PREVIEW_PROBE
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace JAP.ControlCenter.Desktop;

internal static class SocialPreviewProbe
{
    [STAThread]
    public static int Main(string[] args)
    {
        var url = new Uri(args[0]);
        if (url.Host != "127.0.0.1" || url.Scheme != "http") return 2;
        ApplicationConfiguration.Initialize();
        using var form = new Form { Text = "JAP Classic Preview", Width = 1550, Height = 920, ShowInTaskbar = false };
        using var view = new WebView2 { Dock = DockStyle.Fill };
        form.Controls.Add(view);
        var result = 1;
        form.Shown += async (_, _) =>
        {
            try
            {
                var environment = await CoreWebView2Environment.CreateAsync(null, args[1]);
                await view.EnsureCoreWebView2Async(environment);
                var core = view.CoreWebView2;
                string? requested = null;
                core.NewWindowRequested += (_, e) => { requested = e.Uri; e.Handled = true; };
                core.NavigationStarting += (_, e) => e.Cancel = e.Uri != url.AbsoluteUri;
                core.Navigate(url.AbsoluteUri);
                for (int i = 0; i < 40; i++)
                {
                    await Task.Delay(250);
                    if (await core.ExecuteScriptAsync("document.querySelectorAll('.ow-job-list > button').length > 0") == "true")
                    {
                        if (args.Contains("--handoff"))
                        {
                            var expectedPath = await core.ExecuteScriptAsync("document.querySelector('.ow-job-detail a')?.href");
                            await core.ExecuteScriptAsync("document.querySelector('.ow-job-detail a')?.click()");
                            await Task.Delay(500);
                            if (requested == null || !requested.StartsWith(url.AbsoluteUri + "open/portal/") ||
                                requested != System.Text.Json.JsonSerializer.Deserialize<string>(expectedPath)) break;
                            await using var proof = File.Open(args[2], FileMode.CreateNew);
                            await core.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png, proof);
                            result = 0;
                            break;
                        }
                        await core.ExecuteScriptAsync("Array.from(document.querySelectorAll('.ow-job-list > button')).find(x => x.innerText.includes('Census'))?.click()");
                        await Task.Delay(400);
                        var ok = await core.ExecuteScriptAsync("document.querySelector('.ow-job-detail').innerText.includes('Stadthagen') && !document.querySelector('.ow-job-detail a')");
                        if (ok != "true") break;
                        if (args.Contains("--positive"))
                        {
                            await core.ExecuteScriptAsync("Array.from(document.querySelectorAll('.ow-job-list > button')).find(x => x.innerText.includes('Bestätigt'))?.click()");
                            await Task.Delay(400);
                            var expected = await core.ExecuteScriptAsync("document.querySelector('.ow-job-detail a')?.href");
                            await core.ExecuteScriptAsync("document.querySelector('.ow-job-detail a')?.click()");
                            await Task.Delay(500);
                            if (requested == null || !requested.StartsWith(url.AbsoluteUri + "open/original/") ||
                                requested != System.Text.Json.JsonSerializer.Deserialize<string>(expected)) break;
                        }
                        await using var file = File.Open(args[2], FileMode.CreateNew);
                        await core.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png, file);
                        result = 0;
                        break;
                    }
                }
            }
            catch (Exception ex) { Console.Error.WriteLine(ex.Message); }
            finally { form.Close(); }
        };
        Application.Run(form);
        return result;
    }
}
#endif
