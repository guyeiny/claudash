// Claude Sessions Dashboard.app — runs the bundled server.py and shows it in a WKWebView.
// Lives in the menubar: closing the window hides it and its Dock icon; the icon or a global shortcut brings it back.
import Cocoa
import WebKit
import Carbon
import UserNotifications

let appName = "Claude Sessions Dashboard"

// The gauge with two small lines beside it, percent over countdown, spaced like the menu bar's network meters:
// lines 10 pt apart, centred on the bar. Template, so macOS tints it.
func usageIcon(top: String, bottom: String) -> NSImage {
    let gauge = menuBarIcon(), h = NSStatusBar.system.thickness
    let attrs: [NSAttributedString.Key: Any] = [.font: NSFont.monospacedDigitSystemFont(ofSize: 9.5, weight: .semibold),
                                                .foregroundColor: NSColor.black]
    let t = top as NSString, b = bottom as NSString
    let textW = ceil(max(t.size(withAttributes: attrs).width, b.size(withAttributes: attrs).width))
    let img = NSImage(size: NSSize(width: gauge.size.width + 3 + textW, height: h), flipped: false) { _ in
        gauge.draw(in: NSRect(x: 0, y: (h - gauge.size.height) / 2, width: gauge.size.width, height: gauge.size.height))
        let x = gauge.size.width + 3, upper = h / 2 - 1.5
        t.draw(at: NSPoint(x: x, y: upper), withAttributes: attrs)
        b.draw(at: NSPoint(x: x, y: upper - 10), withAttributes: attrs)
        return true
    }
    img.isTemplate = true
    return img
}

// Menubar icon: a one-colour half gauge (three bands, needle, hub) echoing the app icon. Template, so macOS tints it.
func menuBarIcon() -> NSImage {
    let img = NSImage(size: NSSize(width: 20, height: 16), flipped: false) { _ in
        let c = NSPoint(x: 10, y: 4.5)
        NSColor.black.set()
        for (from, to) in [(180, 124), (117, 63), (56, 0)] as [(CGFloat, CGFloat)] {
            let arc = NSBezierPath(); arc.lineWidth = 2.2
            arc.appendArc(withCenter: c, radius: 7.6, startAngle: from, endAngle: to, clockwise: true)
            arc.stroke()
        }
        let a = 128 * CGFloat.pi / 180
        let needle = NSBezierPath(); needle.lineWidth = 1.7; needle.lineCapStyle = .round
        needle.move(to: c); needle.line(to: NSPoint(x: c.x + 5.6 * cos(a), y: c.y + 5.6 * sin(a)))
        needle.stroke()
        NSBezierPath(ovalIn: NSRect(x: c.x - 2, y: c.y - 2, width: 4, height: 4)).fill()
        return true
    }
    img.isTemplate = true
    return img
}

// Pick a free localhost port so we never clash with a manually started server on 8765.
func freePort() -> Int {
    let fd = socket(AF_INET, SOCK_STREAM, 0)
    defer { close(fd) }
    var addr = sockaddr_in()
    addr.sin_family = sa_family_t(AF_INET)
    addr.sin_port = 0
    addr.sin_addr.s_addr = inet_addr("127.0.0.1")
    var len = socklen_t(MemoryLayout<sockaddr_in>.size)
    _ = withUnsafeMutablePointer(to: &addr) {
        $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { bind(fd, $0, len) }
    }
    _ = withUnsafeMutablePointer(to: &addr) {
        $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { getsockname(fd, $0, &len) }
    }
    return Int(UInt16(bigEndian: addr.sin_port))
}

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate {
    var window: NSWindow!
    var webView: WKWebView!
    var server: Process?
    var url: URL!
    var statusItem: NSStatusItem!
    var hotKey: EventHotKeyRef?

    func applicationDidFinishLaunching(_ note: Notification) {
        buildMenu()
        setupStatusItem()
        let config = WKWebViewConfiguration()
        webView = WKWebView(frame: .zero, configuration: config)
        webView.navigationDelegate = self
        webView.uiDelegate = self
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1280, height: 860),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = appName
        window.minSize = NSSize(width: 960, height: 600)  // matches the page's min-width; the sidebar never stacks
        window.delegate = self
        window.contentView = webView
        window.setFrameAutosaveName("main")
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        startServer()
    }

    // Server files are copied out of the bundle to Application Support, so the server's
    // own state file (attach-tabs.json) never writes inside the signed app bundle.
    func startServer() {
        let fm = FileManager.default
        let res = Bundle.main.resourceURL!.appendingPathComponent("server")
        let work = fm.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent(appName)
        try? fm.createDirectory(at: work, withIntermediateDirectories: true)
        for name in (try? fm.contentsOfDirectory(atPath: res.path)) ?? [] {
            let dst = work.appendingPathComponent(name)
            try? fm.removeItem(at: dst)
            try? fm.copyItem(at: res.appendingPathComponent(name), to: dst)
        }

        let port = freePort()
        url = URL(string: "http://127.0.0.1:\(port)/")!
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        p.arguments = [work.appendingPathComponent("server.py").path, "--no-open"]
        p.currentDirectoryURL = work
        var env = ProcessInfo.processInfo.environment
        env["PORT"] = String(port)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        // GUI apps get a minimal PATH; add the usual places for claude / orca CLIs.
        env["PATH"] = "\(NSHomeDirectory())/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
        p.environment = env
        p.terminationHandler = { proc in
            DispatchQueue.main.async {
                guard !NSApp.isTerminating_ else { return }
                self.showError("The dashboard server stopped (exit \(proc.terminationStatus)).")
            }
        }
        do { try p.run() } catch { showError("Could not start python3: \(error.localizedDescription)"); return }
        server = p
        waitForServer(tries: 50)
    }

    func waitForServer(tries: Int) {
        URLSession.shared.dataTask(with: url) { _, resp, _ in
            DispatchQueue.main.async {
                if (resp as? HTTPURLResponse)?.statusCode == 200 {
                    self.webView.load(URLRequest(url: self.url))
                    self.pollUsage()
                    Timer.scheduledTimer(withTimeInterval: 60, repeats: true) { _ in self.pollUsage() }
                } else if tries > 0 {
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.2) { self.waitForServer(tries: tries - 1) }
                } else {
                    self.showError("The dashboard server did not start.")
                }
            }
        }.resume()
    }

    func showError(_ msg: String) {
        webView.loadHTMLString("<body style='font:15px -apple-system;padding:40px;color:#888'>\(msg)</body>", baseURL: nil)
    }

    // Links to anything other than the dashboard (Jira, PRs, target=_blank) open in the default browser.
    func webView(_ wv: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if let u = action.request.url, u.host != "127.0.0.1", u.scheme != "about" {
            NSWorkspace.shared.open(u); decisionHandler(.cancel); return
        }
        decisionHandler(.allow)
    }

    func webView(_ wv: WKWebView, createWebViewWith c: WKWebViewConfiguration,
                 for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let u = action.request.url { NSWorkspace.shared.open(u) }
        return nil
    }

    func webView(_ wv: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let a = NSAlert(); a.messageText = message
        a.addButton(withTitle: "OK"); a.addButton(withTitle: "Cancel")
        completionHandler(a.runModal() == .alertFirstButtonReturn)
    }

    func webView(_ wv: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let a = NSAlert(); a.messageText = message; a.runModal(); completionHandler()
    }

    @objc func reload(_ sender: Any?) { webView.reload() }

    // MARK: Usage: menu bar percent and limit alerts
    // The server decides when to ask Anthropic and which alerts are due; this only reads /api/usage.

    func pollUsage() {
        URLSession.shared.dataTask(with: url.appendingPathComponent("api/usage")) { data, _, _ in
            let obj = data.flatMap { try? JSONSerialization.jsonObject(with: $0) } as? [String: Any]
            DispatchQueue.main.async { self.showUsage(obj) }
        }.resume()
    }

    func showUsage(_ obj: [String: Any]?) {
        // 5-hour window only: percent left over the time until it resets, stacked like a network meter.
        let w = ((obj?["windows"] as? [[String: Any]]) ?? []).first { $0["id"] as? String == "five_hour" }
        var image = menuBarIcon()
        if let p = (w?["pct"] as? NSNumber)?.intValue, !(obj?["error"] is String) {
            var left = ""
            if let r = (w?["resetsAt"] as? NSNumber)?.doubleValue {
                let s = max(0, Int(r - Date().timeIntervalSince1970)), h = s / 3600, m = s % 3600 / 60
                left = h > 0 ? "\(h)h \(m)m" : "\(m)m"
            }
            image = usageIcon(top: "\(max(0, 100 - p))%", bottom: left)
        }
        statusItem.button?.image = image
        for a in (obj?["alerts"] as? [[String: Any]]) ?? [] { notify(a) }
    }

    func notify(_ a: [String: Any]) {
        guard let id = a["id"] as? String else { return }
        let d = UserDefaults.standard
        var sent = d.stringArray(forKey: "sentAlerts") ?? []
        guard !sent.contains(id) else { return }
        sent.append(id)
        d.set(Array(sent.suffix(50)), forKey: "sentAlerts")
        let c = UNMutableNotificationContent()
        c.title = a["title"] as? String ?? "Claude usage"
        c.body = a["body"] as? String ?? ""
        c.sound = .default
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: id, content: c, trigger: nil))
    }

    // MARK: Menubar icon, show/hide, global shortcut

    func setupStatusItem() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        statusItem.button?.image = menuBarIcon()
        statusItem.button?.imagePosition = .imageLeading
        statusItem.button?.font = .monospacedDigitSystemFont(ofSize: 12, weight: .regular)
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) { _, _ in }
        statusItem.button?.toolTip = appName
        statusItem.button?.target = self
        statusItem.button?.action = #selector(statusClicked)
        statusItem.button?.sendAction(on: [.leftMouseUp, .rightMouseUp])
        var spec = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
        InstallEventHandler(GetApplicationEventTarget(), { _, _, _ in
            (NSApp.delegate as? AppDelegate)?.toggleDashboard(); return noErr
        }, 1, &spec, nil, nil)
        registerShortcut()
    }

    // Left click toggles the dashboard; right (or control) click opens the menu.
    @objc func statusClicked() {
        let e = NSApp.currentEvent
        guard e?.type == .rightMouseUp || e?.modifierFlags.contains(.control) == true else { return toggleDashboard() }
        let menu = NSMenu()
        menu.addItem(withTitle: inFront ? "Hide Dashboard" : "Show Dashboard", action: #selector(toggleDashboard), keyEquivalent: "")
        let set = menu.addItem(withTitle: "Set Shortcut…", action: #selector(setShortcut), keyEquivalent: "")
        if let s = savedShortcut { set.keyEquivalent = s.char; set.keyEquivalentModifierMask = s.mods }  // just displays it
        menu.addItem(withTitle: "Reload", action: #selector(reload(_:)), keyEquivalent: "")
        menu.addItem(.separator())
        menu.addItem(withTitle: "Quit \(appName)", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "")
        statusItem.menu = menu
        statusItem.button?.performClick(nil)
        statusItem.menu = nil
    }

    var inFront: Bool { NSApp.isActive && window.isVisible }

    @objc func toggleDashboard() { inFront ? hideDashboard() : showDashboard() }

    func showDashboard() {
        NSApp.setActivationPolicy(.regular)
        NSApp.unhide(nil)
        window.deminiaturize(nil)
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    // Cmd-W, the close button and the shortcut all land here. The server keeps running.
    func hideDashboard() {
        window.orderOut(nil)
        NSApp.hide(nil)  // hands focus back to the app you were in before
        NSApp.setActivationPolicy(.accessory)
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool { hideDashboard(); return false }

    // A Dock click (pinned icon) on the hidden app only activates it; bring the window back.
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        showDashboard(); return false
    }

    var savedShortcut: (code: UInt32, mods: NSEvent.ModifierFlags, char: String)? {
        let d = UserDefaults.standard
        guard let ch = d.string(forKey: "shortcutChar") else { return nil }
        return (UInt32(d.integer(forKey: "shortcutKeyCode")), NSEvent.ModifierFlags(rawValue: UInt(d.integer(forKey: "shortcutMods"))), ch)
    }

    func clearShortcut() {
        for k in ["shortcutKeyCode", "shortcutMods", "shortcutChar"] { UserDefaults.standard.removeObject(forKey: k) }
    }

    // Carbon hot keys work from any app without Accessibility permission.
    @discardableResult func registerShortcut() -> Bool {
        if let h = hotKey { UnregisterEventHotKey(h); hotKey = nil }
        guard let s = savedShortcut else { return true }
        var mods: UInt32 = 0
        if s.mods.contains(.command) { mods |= UInt32(cmdKey) }
        if s.mods.contains(.option) { mods |= UInt32(optionKey) }
        if s.mods.contains(.control) { mods |= UInt32(controlKey) }
        if s.mods.contains(.shift) { mods |= UInt32(shiftKey) }
        return RegisterEventHotKey(s.code, mods, EventHotKeyID(signature: 0x43534454, id: 1),
                                   GetApplicationEventTarget(), 0, &hotKey) == noErr
    }

    @objc func setShortcut() {
        if let h = hotKey { UnregisterEventHotKey(h); hotKey = nil }  // so pressing the current one records it
        let a = NSAlert()
        a.messageText = "Press the new shortcut"
        a.informativeText = "Use ⌘, ⌥ or ⌃ with a key. It shows or hides the dashboard from any app."
        a.addButton(withTitle: "Cancel").keyEquivalent = "\u{1b}"
        if savedShortcut != nil { a.addButton(withTitle: "Remove Shortcut") }
        let monitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { e in
            let mods = e.modifierFlags.intersection([.command, .option, .control, .shift])
            guard !mods.isDisjoint(with: [.command, .option, .control]),
                  let ch = e.charactersIgnoringModifiers?.lowercased(), !ch.isEmpty else { return e }
            let d = UserDefaults.standard
            d.set(Int(e.keyCode), forKey: "shortcutKeyCode")
            d.set(Int(mods.rawValue), forKey: "shortcutMods")
            d.set(ch, forKey: "shortcutChar")
            NSApp.stopModal(withCode: .OK)
            return nil
        }
        NSApp.activate(ignoringOtherApps: true)
        let r = a.runModal()
        if let m = monitor { NSEvent.removeMonitor(m) }
        if r == .alertSecondButtonReturn { clearShortcut() }
        if !registerShortcut() {
            clearShortcut()
            let e = NSAlert(); e.messageText = "Another app already uses that shortcut."; e.runModal()
        }
        if !window.isVisible { NSApp.hide(nil) }
    }

    func applicationWillTerminate(_ note: Notification) {
        NSApp.isTerminating_ = true
        server?.terminate()
    }

    func buildMenu() {
        let main = NSMenu()
        let appItem = NSMenuItem(); main.addItem(appItem)
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "Hide \(appName)", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Quit \(appName)", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu

        let editItem = NSMenuItem(); main.addItem(editItem)
        let edit = NSMenu(title: "Edit")
        edit.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: "Redo", action: Selector(("redo:")), keyEquivalent: "Z")
        edit.addItem(.separator())
        edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = edit

        let viewItem = NSMenuItem(); main.addItem(viewItem)
        let view = NSMenu(title: "View")
        view.addItem(withTitle: "Reload", action: #selector(reload(_:)), keyEquivalent: "r")
        viewItem.submenu = view

        let winItem = NSMenuItem(); main.addItem(winItem)
        let win = NSMenu(title: "Window")
        win.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        win.addItem(withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        winItem.submenu = win
        NSApp.windowsMenu = win
        NSApp.mainMenu = main
    }
}

extension NSApplication {
    private static var terminating = false
    var isTerminating_: Bool {
        get { NSApplication.terminating }
        set { NSApplication.terminating = newValue }
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
