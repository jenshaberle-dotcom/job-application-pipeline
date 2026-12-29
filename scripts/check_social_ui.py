"""Exercise the built React workspace against the real loopback entry point."""
from pathlib import Path
import subprocess
import sys
import time
from threading import Thread
from playwright.sync_api import sync_playwright
from scripts.social_preview_server import server


def check(runtime):
    dist = Path(__file__).resolve().parents[1] / 'frontend/control-center/dist'
    with server(dist, runtime / 'JAP/Preview/social.sqlite3') as http:
        thread = Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel='chrome', chromium_sandbox=True)
                page = browser.new_page(viewport={'width': 1600, 'height': 900})
                errors, requests = [], []
                page.on('pageerror', lambda err: errors.append(str(err)))
                page.on('request', lambda req: requests.append((req.method, req.url)))
                base = 'http://127.0.0.1:' + str(http.server_port)
                page.goto(base)
                for i in range(2):
                    page.locator('.ow-job-list > button').first.wait_for(timeout=4000)
                    rows = page.locator('.ow-job-list > button')
                    print(i, rows.count(), flush=True)
                    for origin in ('BA', 'Census'):
                        rows.filter(has_text=origin).first.click(timeout=2000)
                        detail = page.locator('.ow-job-detail')
                        assert 'Letzte Prüfung' in detail.inner_text()
                        assert not detail.locator('a').count()
                    if not i:
                        page.reload()
                assert not errors, errors
                assert all(m == 'GET' and url.startswith(base + '/') for m, url in requests)
                page.screenshot(path=str(runtime / 'Logs/JAP-Classic-Preview-02.png'))
                browser.close()
            if '--webview' in sys.argv:
                exe, = (runtime / 'Cache/JAP-PreviewBuild/bin').rglob('JAP.ControlCenter.Desktop.exe')
                target = runtime / 'Logs' / f'JAP-WebView-{int(time.time())}.png'
                subprocess.run([exe, base + '/', runtime / 'Cache/JAP-WebView-Test', target],
                               check=True, timeout=30)
                print(target, target.stat().st_size)
        finally:
            http.shutdown()
            thread.join()


if __name__ == '__main__':
    check(Path('C:/Development/Runtime'))
