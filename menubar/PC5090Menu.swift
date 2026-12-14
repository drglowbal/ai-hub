// Menu bar status and controls for the home RTX 5090 PC.
// Reads state/pc_state.json (written by pcmonitor.py) and runs pc5090.py for actions.
// The ai-hub folder is $AIHUB_DIR, or ~/ai-hub by default.
import AppKit

let hub = ProcessInfo.processInfo.environment["AIHUB_DIR"] ?? (NSHomeDirectory() + "/ai-hub")
let statePath = hub + "/state/pc_state.json"
let recentPath = hub + "/state/recent.json"
let usageLog = hub + "/logs/pc-usage.txt"
let hubPath = hub + "/state/hub.json"      // who is working and waiting (written by the proxy)
let clientsPath = hub + "/clients.json"    // names and priority order
let modesPath = hub + "/state/modes.json"  // the modes you made in the control app

func readJSON(_ path: String) -> [String: Any] {
    guard let data = FileManager.default.contents(atPath: path),
          let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return [:] }
    return json
}

/// "14:05" for today, "Thu 3 Dec, 22:45" for another day.
func clock(_ ts: Double) -> String {
    let date = Date(timeIntervalSince1970: ts)
    let f = DateFormatter()
    f.dateFormat = Calendar.current.isDateInToday(date) ? "HH:mm" : "EEE d MMM, HH:mm"
    return f.string(from: date)
}

func duration(_ secs: Int) -> String {
    if secs < 60 { return "\(secs) s" }
    let h = secs / 3600, m = (secs % 3600) / 60
    return h > 0 ? "\(h) h \(m) min" : "\(m) min"
}

/// Values from config.json that the menu needs (the Open WebUI name and address).
struct Config {
    var webuiName = "Home AI"
    var webuiPort = 8080
    var appPort = 5090

    static func load() -> Config {
        var c = Config()
        guard let data = FileManager.default.contents(atPath: hub + "/config.json"),
              let j = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return c }
        c.webuiName = j["webui_name"] as? String ?? c.webuiName
        c.webuiPort = j["webui_port"] as? Int ?? c.webuiPort
        c.appPort = j["app_port"] as? Int ?? c.appPort
        return c
    }
}

let config = Config.load()

func num(_ v: Any?) -> Double? { (v as? NSNumber)?.doubleValue }

/// A system picture for a menu line, sized to sit next to the text.
func symbol(_ name: String) -> NSImage? {
    NSImage(systemSymbolName: name, accessibilityDescription: nil)?
        .withSymbolConfiguration(NSImage.SymbolConfiguration(pointSize: 13, weight: .regular))
}

/// The colour of a temperature zone (the zones come from the monitor, worked out for the card that is in the PC).
func zoneColor(_ temp: Double, _ zones: [String: Any]) -> NSColor {
    guard let warm = num(zones["warm"]), let hot = num(zones["hot"]), let limit = num(zones["limit"]) else { return .controlAccentColor }
    return temp >= limit ? .systemRed : temp >= hot ? .systemOrange : temp >= warm ? .systemYellow : .systemGreen
}
func zoneWord(_ temp: Double, _ zones: [String: Any]) -> String {
    guard let warm = num(zones["warm"]), let hot = num(zones["hot"]), let limit = num(zones["limit"]) else { return "" }
    return temp >= limit ? "at its limit" : temp >= hot ? "hot" : temp >= warm ? "warm" : "normal"
}

/// The small graphics card in the menu bar: a card with two fans, and a dot that tells the state.
func barIcon(dot: NSColor, dim: Bool) -> NSImage {
    let img = NSImage(size: NSSize(width: 24, height: 16), flipped: false) { _ in
        let ink = NSColor.labelColor.withAlphaComponent(dim ? 0.45 : 0.9)
        ink.setStroke(); ink.setFill()
        let body = NSBezierPath(roundedRect: NSRect(x: 1.5, y: 3.5, width: 18, height: 9.5), xRadius: 2, yRadius: 2)
        body.lineWidth = 1.2
        body.stroke()
        for cx in [6.6, 14.4] {
            let fan = NSBezierPath(ovalIn: NSRect(x: cx - 2.6, y: 5.65, width: 5.2, height: 5.2))
            fan.lineWidth = 1.1
            fan.stroke()
            NSBezierPath(ovalIn: NSRect(x: cx - 0.8, y: 7.45, width: 1.6, height: 1.6)).fill()
        }
        NSBezierPath(rect: NSRect(x: 4, y: 1.6, width: 9, height: 1.3)).fill()   // the edge that goes in the slot
        dot.setFill()
        NSBezierPath(ovalIn: NSRect(x: 17.5, y: 9.5, width: 6, height: 6)).fill()
        return true
    }
    img.isTemplate = false
    return img
}

/// The top of the menu: what the PC is doing, the temperature, and three small meters.
final class HeaderView: NSView {
    var s: [String: Any] = [:]
    var label = ""
    var dot = NSColor.systemGray
    var lines: [String] = []   // who is working, who is waiting, what is paused

    override var isFlipped: Bool { true }
    static let width: CGFloat = 310
    var awake: Bool { (s["state"] as? String) == "awake" && num(s["gpu_temp"]) != nil }

    func fit() {
        let h: CGFloat = (awake ? 138 : 52) + CGFloat(lines.count) * 17 + (lines.isEmpty ? 0 : 6)
        frame = NSRect(x: 0, y: 0, width: HeaderView.width, height: h)
    }

    func text(_ str: String, _ x: CGFloat, _ y: CGFloat, size: CGFloat, weight: NSFont.Weight = .regular,
              color: NSColor = .labelColor, right: Bool = false, mono: Bool = false) {
        let font = mono ? NSFont.monospacedDigitSystemFont(ofSize: size, weight: weight) : NSFont.systemFont(ofSize: size, weight: weight)
        let a = NSAttributedString(string: str, attributes: [.font: font, .foregroundColor: color])
        a.draw(at: NSPoint(x: right ? x - a.size().width : x, y: y))
    }

    func meter(_ name: String, _ value: String, _ part: Double, _ color: NSColor, y: CGFloat, mark: Double? = nil) {
        let x: CGFloat = 16, w = HeaderView.width - 32
        text(name, x, y, size: 11, color: .secondaryLabelColor)
        text(value, x + w, y, size: 11, weight: .medium, right: true, mono: true)
        let track = NSRect(x: x, y: y + 17, width: w, height: 4)
        NSColor.labelColor.withAlphaComponent(0.12).setFill()
        NSBezierPath(roundedRect: track, xRadius: 2, yRadius: 2).fill()
        color.setFill()
        let fill = NSRect(x: x, y: y + 17, width: max(4, w * CGFloat(min(1, max(0, part)))), height: 4)
        NSBezierPath(roundedRect: fill, xRadius: 2, yRadius: 2).fill()
        if let m = mark, m > 0, m < 1 {   // a small line where the limit is
            NSColor.labelColor.withAlphaComponent(0.55).setFill()
            NSRect(x: x + w * CGFloat(m) - 0.75, y: y + 14.5, width: 1.5, height: 9).fill()
        }
    }

    override func draw(_ dirtyRect: NSRect) {
        let w = HeaderView.width
        dot.setFill()
        NSBezierPath(ovalIn: NSRect(x: 16, y: 16, width: 9, height: 9)).fill()
        text("5090 PC", 32, 11, size: 13, weight: .semibold)
        text(label, 32, 29, size: 11.5, color: .secondaryLabelColor)
        var y: CGFloat = 52
        if awake, let t = num(s["gpu_temp"]) {
            let zones = s["zones"] as? [String: Any] ?? [:]
            text("\(Int(t.rounded()))°", w - 16, 6, size: 30, weight: .light, right: true, mono: true)
            let top = num(zones["shutdown"]) ?? ((num(zones["max"]) ?? 90) + 5)
            let word = zoneWord(t, zones)
            meter("Temperature", word.isEmpty ? "\(Int(t.rounded())) °C" : "\(word), \(Int(t.rounded())) of \(Int(num(zones["max"]) ?? 0)) °C",
                  (t - 30) / (top - 30), zoneColor(t, zones), y: y, mark: num(zones["hot"]).map { ($0 - 30) / (top - 30) })
            if let watts = num(s["gpu_watts"]), let limit = num(s["power_limit"]), limit > 0 {
                let full = max(limit, num((s["card"] as? [String: Any])?["power_max"]) ?? limit)
                meter("Power", "\(Int(watts)) W, limit \(Int(limit)) W", watts / full, .controlAccentColor, y: y + 28, mark: limit < full ? limit / full : nil)
            }
            if let used = num(s["gpu_mem_used"]), let total = num(s["gpu_mem_total"]), total > 0 {
                meter("Memory", String(format: "%.1f of %.1f GB", used / 1000, total / 1000), used / total,
                      used / total > 0.97 ? .systemOrange : .controlAccentColor, y: y + 56)
            }
            y += 86
        }
        if !lines.isEmpty {
            NSColor.labelColor.withAlphaComponent(0.1).setFill()
            NSRect(x: 16, y: y, width: w - 32, height: 1).fill()
            y += 6
            for line in lines {
                let a = NSAttributedString(string: line, attributes: [.font: NSFont.systemFont(ofSize: 11.5), .foregroundColor: NSColor.secondaryLabelColor])
                a.draw(with: NSRect(x: 16, y: y, width: w - 32, height: 16), options: [.truncatesLastVisibleLine, .usesLineFragmentOrigin])
                y += 17
            }
        }
    }
}

final class MenuApp: NSObject, NSApplicationDelegate, NSMenuDelegate {
    let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
    var busyAction: String?  // shown while a command is running, e.g. "Waking up…"
    var timer: Timer?

    func applicationDidFinishLaunching(_ notification: Notification) {
        let menu = NSMenu()
        menu.delegate = self
        menu.autoenablesItems = false
        item.menu = menu
        refreshTitle()
        timer = Timer.scheduledTimer(withTimeInterval: 5, repeats: true) { [weak self] _ in self?.refreshTitle() }
    }

    func state() -> [String: Any] { readJSON(statePath) }

    /// Dot colour and a plain-English label for the current state.
    func summary(_ s: [String: Any]) -> (NSColor, String) {
        if let busy = busyAction { return (.systemOrange, busy) }
        let updated = s["updated"] as? Double ?? 0
        if Date().timeIntervalSince1970 - updated > 90 { return (.systemGray, "Status unknown (monitor not running)") }
        switch s["state"] as? String ?? "" {
        case "awake":
            if s["busy"] as? Bool ?? false { return (.systemOrange, "Awake, working on AI") }
            return (.systemGreen, (s["ai_ready"] as? Bool ?? false) ? "Awake, AI ready" : "Awake, AI service starting")
        case "waking": return (.systemYellow, "Waking up…")
        case "asleep": return (.systemBlue, (s["certain"] as? Bool ?? true) ? "Asleep" : "Asleep (or off)")
        case "off": return (.systemGray, "Off")
        default: return (.systemGray, "Checking…")
        }
    }

    func refreshTitle() {
        let s = state()
        let (color, label) = summary(s)
        let awake = (s["state"] as? String) == "awake"
        item.button?.image = barIcon(dot: color, dim: !awake && busyAction == nil)
        item.button?.imagePosition = .imageLeading
        let font = NSFont.monospacedDigitSystemFont(ofSize: 12.5, weight: .medium)
        let title = NSMutableAttributedString(string: "")
        if awake, let t = num(s["gpu_temp"]) {   // the temperature, coloured only when it is hot
            let zones = s["zones"] as? [String: Any] ?? [:]
            let hot = num(zones["hot"]).map { t >= $0 } ?? false
            title.append(NSAttributedString(string: " \(Int(t.rounded()))°", attributes: [.font: font, .foregroundColor: hot ? zoneColor(t, zones) : NSColor.labelColor]))
        }
        // a pause sign while projects are held back, so a forgotten stop is visible at a glance
        if s["stopped"] as? Bool ?? false { title.append(NSAttributedString(string: " \u{23F8}\u{FE0E}", attributes: [.font: font])) }
        item.button?.attributedTitle = title
        item.button?.toolTip = "5090 PC: \(label)"
    }

    func info(_ text: String) -> NSMenuItem {
        let m = NSMenuItem(title: text, action: nil, keyEquivalent: "")
        m.isEnabled = false
        return m
    }

    func command(_ title: String, _ selector: Selector, enabled: Bool = true, icon: String? = nil) -> NSMenuItem {
        let m = NSMenuItem(title: title, action: selector, keyEquivalent: "")
        m.target = self
        m.isEnabled = enabled && busyAction == nil
        if let icon = icon { m.image = symbol(icon) }
        return m
    }

    func group(_ title: String, icon: String) -> NSMenuItem {
        let m = NSMenuItem(title: title, action: nil, keyEquivalent: "")
        m.image = symbol(icon)
        return m
    }

    func menuNeedsUpdate(_ menu: NSMenu) {
        menu.removeAllItems()
        let s = state()
        let st = s["state"] as? String ?? ""
        let awake = st == "awake"
        let (_, label) = summary(s)

        var lines: [String] = []
        if let since = s["since"] as? Double { lines.append("Since \(clock(since))") }
        if awake, let loaded = s["loaded"] as? [String], !loaded.isEmpty { lines.append("Model in memory: \(loaded.joined(separator: ", "))") }
        // Who has the GPU now and who is waiting, from the priority controller
        let live = readJSON(hubPath)
        if Date().timeIntervalSince1970 - (live["updated"] as? Double ?? 0) < 60 {
            var names: [String] = []
            for w in live["working"] as? [[String: Any]] ?? [] {
                if let c = w["client"] as? String, !names.contains(c) { names.append(c) }
            }
            if !names.isEmpty { lines.append("Working for \(names.joined(separator: ", "))") }
            var waitingSeen: [String] = []
            for w in live["waiting"] as? [[String: Any]] ?? [] {
                guard let c = w["client"] as? String, !waitingSeen.contains(c) else { continue }
                waitingSeen.append(c)
                lines.append("Waiting: \(c), \(duration(w["secs"] as? Int ?? 0))")
            }
        }
        let head = HeaderView()
        head.s = s
        head.label = label
        head.dot = summary(s).0
        head.lines = lines
        head.fit()
        let header = NSMenuItem(title: "", action: nil, keyEquivalent: "")
        header.view = head
        menu.addItem(header)
        let stopped = s["stopped"] as? Bool ?? false
        if stopped {
            let why = (s["stopped_why"] as? String).flatMap { $0.isEmpty ? nil : " (\($0))" } ?? ""
            let kind = s["stopped_kind"] as? String ?? "stop"
            let what = kind == "reserve" ? "GPU reserved\(why)" : kind == "heat" ? "Heat guard: projects paused\(why)"
                     : kind == "auto" ? "Projects stepped aside\(why)" : "AI work is stopped\(why)"
            let line = info("")
            var attrs: [NSAttributedString.Key: Any] = [:]
            var words: String
            if let until = s["stopped_until"] as? Double {
                words = "\(what) until \(clock(until)), then projects carry on by themselves"
            } else {
                let since = s["stopped_since"] as? Double ?? 0
                if Date().timeIntervalSince1970 - since > 12 * 3600 && kind != "heat" && kind != "auto" {
                    attrs = [.foregroundColor: NSColor.systemOrange, .font: NSFont.boldSystemFont(ofSize: 13)]
                }
                words = kind == "heat" || kind == "auto" ? "\(what) since \(clock(since)): they carry on by themselves"
                                                         : "\(what) since \(clock(since)): projects wait until you press Resume"
            }
            if words.count > 70 { words = String(words.prefix(69)) + "…" }
            line.attributedTitle = NSAttributedString(string: words, attributes: attrs)
            line.image = symbol(kind == "heat" ? "thermometer.high" : kind == "reserve" ? "lock" : "pause.circle")
            menu.addItem(line)
        }

        menu.addItem(.separator())
        if awake {
            menu.addItem(command("Put to Sleep", #selector(sleepPC), icon: "moon"))
        } else {
            menu.addItem(command(st == "waking" ? "Waking…" : "Wake Up", #selector(wakePC), enabled: st != "waking", icon: "sun.max"))
        }
        // Stop also works while the PC sleeps: it pauses the batch jobs so they don't wake it again.
        if stopped {
            menu.addItem(command("Resume AI Tasks Now", #selector(resumeTasks), icon: "play.circle"))
        } else {
            let stop = group("Stop AI Tasks", icon: "pause.circle")
            let choices = NSMenu()
            choices.autoenablesItems = false
            for (title, when) in [("For 1 Hour", "1h"), ("For 3 Hours", "3h"), ("Until 7 in the Morning", "07:00"),
                                  ("Until I Press Resume", "")] {
                let m = command(title, #selector(stopTasks(_:)))
                m.representedObject = when
                choices.addItem(m)
            }
            stop.submenu = choices
            stop.isEnabled = busyAction == nil
            menu.addItem(stop)
            // Modes made in the control app: projects wait and the GPU is free for a game or your own work.
            let list = readJSON(modesPath)["modes"] as? [[String: Any]] ?? []
            if !list.isEmpty {
                let modes = group("Modes", icon: "gamecontroller")
                let sub = NSMenu()
                sub.autoenablesItems = false
                for m in list {
                    guard let id = m["id"] as? String, let name = m["name"] as? String else { continue }
                    let hours = (m["hours"] as? NSNumber).map { ", \($0) h" } ?? ""
                    let line = command("\(m["icon"] as? String ?? "") \(name)\(hours)".trimmingCharacters(in: .whitespaces), #selector(startMode(_:)))
                    line.representedObject = id
                    sub.addItem(line)
                }
                modes.submenu = sub
                modes.isEnabled = busyAction == nil
                menu.addItem(modes)
            }
        }
        menu.addItem(command("Shut Down…", #selector(shutdownPC), enabled: awake, icon: "power"))

        menu.addItem(.separator())
        let recent = group("Recent Activity", icon: "clock")
        let sub = NSMenu()
        if let data = FileManager.default.contents(atPath: recentPath),
           let lines = try? JSONSerialization.jsonObject(with: data) as? [String], !lines.isEmpty {
            lines.forEach { sub.addItem(info($0)) }
        } else {
            sub.addItem(info("No activity yet"))
        }
        recent.submenu = sub
        menu.addItem(recent)

        let order = group("Priority Order", icon: "list.number")
        let orderMenu = NSMenu()
        let clients = (readJSON(clientsPath)["clients"] as? [String: [String: Any]]) ?? [:]
        let ranked = clients.map { (name: $0.key, rank: $0.value["rank"] as? Int ?? 5, isNew: $0.value["new"] as? Bool ?? false) }
            .sorted { ($0.rank, $0.name.lowercased()) < ($1.rank, $1.name.lowercased()) }
        if ranked.isEmpty { orderMenu.addItem(info("Not set up yet")) }
        for c in ranked {
            let label: String
            switch c.rank {
            case 0: label = "Live (answers you wait for)"
            case 99: label = "Switched off"
            case 9...: label = "Only when the GPU is free"
            case 5: label = c.isNew ? "New, not ranked yet (shares in turns)" : "Normal (shares in turns)"
            default: label = "Priority \(c.rank)"
            }
            orderMenu.addItem(info("\(label): \(c.name)"))
        }
        orderMenu.addItem(.separator())
        orderMenu.addItem(info("To change the order, open 5090 Control"))
        order.submenu = orderMenu
        menu.addItem(order)
        menu.addItem(.separator())
        let open = command("Open 5090 Control", #selector(openControl), icon: "gauge.with.dots.needle.50percent")
        open.keyEquivalent = "o"
        menu.addItem(open)
        menu.addItem(command("Settings…", #selector(openSettings), icon: "gearshape"))
        menu.addItem(command("Open \(config.webuiName)", #selector(openWebUI), icon: "bubble.left"))
        menu.addItem(command("Open Full Usage Log", #selector(openLog), icon: "doc.text"))
        menu.addItem(.separator())
        menu.addItem(command("Quit 5090 Menu", #selector(quit)))
    }

    func run(_ args: [String], busy: String) {
        busyAction = busy
        refreshTitle()
        DispatchQueue.global().async {
            let p = Process()
            p.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
            p.arguments = [hub + "/pc5090.py"] + args
            p.standardOutput = FileHandle.nullDevice
            p.standardError = FileHandle.nullDevice
            try? p.run()
            p.waitUntilExit()
            DispatchQueue.main.async {
                self.busyAction = nil
                self.refreshTitle()
            }
        }
    }

    func confirm(_ title: String, _ text: String, _ button: String) -> Bool {
        NSApp.activate(ignoringOtherApps: true)
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = text
        alert.addButton(withTitle: button)
        alert.addButton(withTitle: "Cancel")
        return alert.runModal() == .alertFirstButtonReturn
    }

    @objc func wakePC() { run(["wake"], busy: "Waking up…") }
    @objc func sleepPC() { run(["sleep"], busy: "Going to sleep…") }

    @objc func stopTasks(_ sender: NSMenuItem) {
        let when = sender.representedObject as? String ?? ""
        let after = when.isEmpty ? "until you press Resume AI Tasks Now. The menu bar shows a pause sign as a reminder."
                                 : "and carry on by themselves when the time is up (\(sender.title.lowercased()))."
        guard confirm("Stop all AI work on the 5090?",
                      "Anything the AI is doing right now is cancelled and the GPU memory is freed. Projects pause \(after) Your own chats still work.",
                      "Stop AI Tasks") else { return }
        run(["stop"] + (when.isEmpty ? [] : [when]), busy: "Stopping AI tasks…")
    }

    @objc func resumeTasks() { run(["resume"], busy: "Resuming AI tasks…") }

    @objc func startMode(_ sender: NSMenuItem) {
        guard let id = sender.representedObject as? String, id.range(of: "^[a-z0-9_-]{1,24}$", options: .regularExpression) != nil else { return }
        run(["mode", id], busy: "Starting \(sender.title)…")
    }

    /// The settings are a part of the control page: open the control app there (or the browser, if the app is not installed).
    @objc func openSettings() {
        let app = URL(fileURLWithPath: NSHomeDirectory() + "/Applications/5090 Control.app")
        guard FileManager.default.fileExists(atPath: app.path) else {
            NSWorkspace.shared.open(URL(string: "http://127.0.0.1:\(config.appPort)/#settings")!)
            return
        }
        let open = NSWorkspace.OpenConfiguration()
        open.arguments = ["--settings"]   // used when the app was not open yet
        NSWorkspace.shared.openApplication(at: app, configuration: open) { _, _ in
            DistributedNotificationCenter.default().postNotificationName(NSNotification.Name("com.aihub.control.settings"), object: nil, userInfo: nil, deliverImmediately: true)
        }
    }

    @objc func shutdownPC() {
        guard confirm("Shut down the 5090 PC?",
                      "It shuts down in 10 seconds. Save any work open on the PC first. The Mac can usually still turn it back on.",
                      "Shut Down") else { return }
        run(["shutdown"], busy: "Shutting down…")
    }

    @objc func openLog() { NSWorkspace.shared.open(URL(fileURLWithPath: usageLog)) }
    @objc func openControl() {
        let app = URL(fileURLWithPath: NSHomeDirectory() + "/Applications/5090 Control.app")
        if FileManager.default.fileExists(atPath: app.path) {
            NSWorkspace.shared.openApplication(at: app, configuration: NSWorkspace.OpenConfiguration())
        } else {
            NSWorkspace.shared.open(URL(string: "http://127.0.0.1:\(config.appPort)")!)
        }
    }
    @objc func openWebUI() { NSWorkspace.shared.open(URL(string: "http://localhost:\(config.webuiPort)")!) }
    @objc func quit() { NSApp.terminate(nil) }
}

let app = NSApplication.shared
let delegate = MenuApp()
app.delegate = delegate
app.setActivationPolicy(.accessory)
app.run()
