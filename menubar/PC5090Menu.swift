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
        let (color, _) = summary(s)
        let title = NSMutableAttributedString(string: "● ", attributes: [.foregroundColor: color])
        title.append(NSAttributedString(string: "5090"))
        // a pause sign while projects are held back, so a forgotten stop is visible at a glance
        if s["stopped"] as? Bool ?? false { title.append(NSAttributedString(string: " \u{23F8}\u{FE0E}")) }
        item.button?.attributedTitle = title
    }

    func info(_ text: String) -> NSMenuItem {
        let m = NSMenuItem(title: text, action: nil, keyEquivalent: "")
        m.isEnabled = false
        return m
    }

    func command(_ title: String, _ selector: Selector, enabled: Bool = true) -> NSMenuItem {
        let m = NSMenuItem(title: title, action: selector, keyEquivalent: "")
        m.target = self
        m.isEnabled = enabled && busyAction == nil
        return m
    }

    func menuNeedsUpdate(_ menu: NSMenu) {
        menu.removeAllItems()
        let s = state()
        let st = s["state"] as? String ?? ""
        let awake = st == "awake"
        let (_, label) = summary(s)

        let header = NSMenuItem(title: "", action: nil, keyEquivalent: "")
        header.attributedTitle = NSAttributedString(string: "5090 PC: \(label)",
                                                    attributes: [.font: NSFont.boldSystemFont(ofSize: 13)])
        header.isEnabled = false
        menu.addItem(header)
        if let since = s["since"] as? Double {
            menu.addItem(info("Since \(clock(since))"))
        }
        if awake {
            if let t = s["gpu_temp"] as? Int, let w = s["gpu_watts"] as? Int, let l = s["power_limit"] as? Int {
                menu.addItem(info("GPU \(t) °C · using \(w) W (limit \(l) W)"))
            }
            if let loaded = s["loaded"] as? [String], !loaded.isEmpty {
                menu.addItem(info("AI model in memory: \(loaded.joined(separator: ", "))"))
            }
        }
        // Who has the GPU now and who is waiting, from the priority controller
        let live = readJSON(hubPath)
        if Date().timeIntervalSince1970 - (live["updated"] as? Double ?? 0) < 60 {
            var names: [String] = []
            for w in live["working"] as? [[String: Any]] ?? [] {
                if let c = w["client"] as? String, !names.contains(c) { names.append(c) }
            }
            if !names.isEmpty { menu.addItem(info("Working for: \(names.joined(separator: ", "))")) }
            var waitingSeen: [String] = []
            for w in live["waiting"] as? [[String: Any]] ?? [] {
                guard let c = w["client"] as? String, !waitingSeen.contains(c) else { continue }
                waitingSeen.append(c)
                menu.addItem(info("Waiting: \(c), \(duration(w["secs"] as? Int ?? 0)) (\(w["why"] as? String ?? ""))"))
            }
        }
        let stopped = s["stopped"] as? Bool ?? false
        if stopped {
            let why = (s["stopped_why"] as? String).flatMap { $0.isEmpty ? nil : " (\($0))" } ?? ""
            let kind = s["stopped_kind"] as? String ?? "stop"
            let what = kind == "reserve" ? "GPU reserved\(why)" : kind == "heat" ? "Heat guard: projects paused\(why)"
                     : kind == "auto" ? "Projects stepped aside\(why)" : "AI work is stopped\(why)"
            if let until = s["stopped_until"] as? Double {
                menu.addItem(info("\(what) until \(clock(until)), then projects carry on by themselves"))
            } else {
                let since = s["stopped_since"] as? Double ?? 0
                let long = Date().timeIntervalSince1970 - since > 12 * 3600 && kind != "heat" && kind != "auto"
                let line = info("")
                line.attributedTitle = NSAttributedString(
                    string: kind == "heat" || kind == "auto" ? "\(what) since \(clock(since)): they carry on by themselves"
                                                              : "\(what) since \(clock(since)): projects wait until you press Resume",
                    attributes: long ? [.foregroundColor: NSColor.systemOrange, .font: NSFont.boldSystemFont(ofSize: 13)] : [:])
                menu.addItem(line)
            }
        }

        menu.addItem(.separator())
        if awake {
            menu.addItem(command("Put to Sleep", #selector(sleepPC)))
        } else {
            menu.addItem(command(st == "waking" ? "Waking…" : "Wake Up", #selector(wakePC), enabled: st != "waking"))
        }
        // Stop also works while the PC sleeps: it pauses the batch jobs so they don't wake it again.
        if stopped {
            menu.addItem(command("Resume AI Tasks Now", #selector(resumeTasks)))
        } else {
            let stop = NSMenuItem(title: "Stop AI Tasks", action: nil, keyEquivalent: "")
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
        }
        menu.addItem(command("Shut Down…", #selector(shutdownPC), enabled: awake))

        menu.addItem(.separator())
        let recent = NSMenuItem(title: "Recent Activity", action: nil, keyEquivalent: "")
        let sub = NSMenu()
        if let data = FileManager.default.contents(atPath: recentPath),
           let lines = try? JSONSerialization.jsonObject(with: data) as? [String], !lines.isEmpty {
            lines.forEach { sub.addItem(info($0)) }
        } else {
            sub.addItem(info("No activity yet"))
        }
        recent.submenu = sub
        menu.addItem(recent)

        let order = NSMenuItem(title: "Priority Order", action: nil, keyEquivalent: "")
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
        orderMenu.addItem(info("To change the order, open 5090 Control or tell Claude"))
        order.submenu = orderMenu
        menu.addItem(order)
        menu.addItem(command("Open 5090 Control", #selector(openControl)))
        menu.addItem(command("Open Full Usage Log", #selector(openLog)))
        menu.addItem(command("Open \(config.webuiName)", #selector(openWebUI)))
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
