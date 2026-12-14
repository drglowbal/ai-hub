// 5090 Control: a window on the control page that control_app.py serves to this Mac (http://127.0.0.1:<port>).
// The window can only show that page. Links to other places on this Mac (the chat app) open in the browser.
import Cocoa
import WebKit

let port = (Bundle.main.object(forInfoDictionaryKey: "ControlPort") as? Int) ?? 5090
let home = URL(string: "http://127.0.0.1:\(port)/")!

final class App: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate {
    var window: NSWindow!
    var web: WKWebView!

    func applicationDidFinishLaunching(_ note: Notification) {
        let cfg = WKWebViewConfiguration()
        cfg.websiteDataStore = .nonPersistent()          // nothing from the page is kept on disk
        web = WKWebView(frame: .zero, configuration: cfg)
        web.navigationDelegate = self
        web.uiDelegate = self
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1280, height: 880),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = "5090 Control"
        window.minSize = NSSize(width: 400, height: 480)
        window.contentView = web
        window.isReleasedWhenClosed = false
        if !window.setFrameUsingName("main") { window.center() }
        window.setFrameAutosaveName("main")
        window.makeKeyAndOrderFront(nil)
        NSApp.mainMenu = menu()
        NSApp.activate(ignoringOtherApps: true)
        wantSettings = CommandLine.arguments.contains("--settings")
        // The menu bar app asks for the settings page this way when this window is already open.
        DistributedNotificationCenter.default().addObserver(self, selector: #selector(showSettings), name: NSNotification.Name("com.aihub.control.settings"), object: nil)
        load()
    }

    var wantSettings = false

    /// Opens the page's own Settings. Nothing is passed in: the page is only asked to show it.
    @objc func showSettings() {
        NSApp.activate(ignoringOtherApps: true)
        window.makeKeyAndOrderFront(nil)
        web.evaluateJavaScript("location.hash = ''; location.hash = '#settings';", completionHandler: nil)
    }

    @objc func load() { web.load(URLRequest(url: home, cachePolicy: .reloadIgnoringLocalCacheData)) }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    // Only the control page loads in the window. Other links to this Mac open in the browser; anything else is ignored.
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url else { return decisionHandler(.cancel) }
        if url.scheme == "about" || (url.scheme == "http" && url.host == "127.0.0.1" && url.port == port) { return decisionHandler(.allow) }
        openOutside(url)
        decisionHandler(.cancel)
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration, for action: WKNavigationAction,
                 windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = action.request.url { openOutside(url) }
        return nil
    }

    func openOutside(_ url: URL) {
        if url.scheme == "http", url.host == "localhost" || url.host == "127.0.0.1" { NSWorkspace.shared.open(url) }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        if webView.url?.host == "127.0.0.1" { NSLog("5090 Control: page loaded") }
        if wantSettings, webView.url?.host == "127.0.0.1" { wantSettings = false; showSettings() }
    }

    // The service is not answering (it is still starting, or was restarted): say so and try again.
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        NSLog("5090 Control: page did not load (%@), trying again", error.localizedDescription)
        let page = """
        <html><head><meta name="color-scheme" content="light dark"><style>
        body { font: 17px ui-rounded, system-ui; display: grid; place-items: center; height: 90vh; color: #5a626c; text-align: center; }
        b { display: block; font-size: 24px; color: CanvasText; margin-bottom: 8px; }</style></head>
        <body><div><b>Starting 5090 Control</b>Its service on this Mac is not answering yet. Trying again every few seconds.</div></body></html>
        """
        webView.loadHTMLString(page, baseURL: nil)
        DispatchQueue.main.asyncAfter(deadline: .now() + 3) { self.load() }
    }

    func menu() -> NSMenu {
        let main = NSMenu()
        func add(_ title: String, _ items: [NSMenuItem]) {
            let m = NSMenuItem(); let sub = NSMenu(title: title)
            items.forEach { sub.addItem($0) }
            m.submenu = sub; main.addItem(m)
        }
        func item(_ title: String, _ action: Selector?, _ key: String, target: AnyObject? = nil) -> NSMenuItem {
            let i = NSMenuItem(title: title, action: action, keyEquivalent: key); i.target = target; return i
        }
        add("5090 Control", [item("Settings…", #selector(showSettings), ",", target: self), .separator(),
                             item("Hide 5090 Control", #selector(NSApplication.hide(_:)), "h"), .separator(),
                             item("Quit 5090 Control", #selector(NSApplication.terminate(_:)), "q")])
        add("Edit", [item("Cut", #selector(NSText.cut(_:)), "x"), item("Copy", #selector(NSText.copy(_:)), "c"),
                     item("Paste", #selector(NSText.paste(_:)), "v"), item("Select All", #selector(NSText.selectAll(_:)), "a")])
        add("View", [item("Reload", #selector(load), "r", target: self)])
        add("Window", [item("Minimize", #selector(NSWindow.performMiniaturize(_:)), "m"), item("Zoom", #selector(NSWindow.performZoom(_:)), "")])
        return main
    }
}

let app = NSApplication.shared
let delegate = App()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
