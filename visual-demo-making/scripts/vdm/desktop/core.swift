// core.swift — desktop ops shared by VDMAgent.app (GUI session, holds the grants) and the vdmctl CLI (debug over SSH).
// (formerly vdmctl.swift) vdmctl — desktop control helper for the visual-demo-making desktop-macos driver.
// Runs on the target Mac (locally or over SSH). Input = CGEvent, locate = Accessibility (AXUIElement).
// Needs Accessibility + "PostEvent" for the process that launches it (sshd-keygen-wrapper over SSH, or the terminal).
// It never captures the screen (that is VDMCapture.app, which holds the Screen Recording grant).
//
//   vdmctl serve        JSON lines on stdin → JSON lines on stdout ({"id":..,"ok":..,...}); "noreply":true skips the reply
//   vdmctl <op> [json]  one-shot, e.g.  vdmctl windows '{"app":"Numbers"}'
//
// ops: ping · screen · apps · windows{app} · activate{app} · front · find{app,query,limit} · focused{app}
//      tree{app,depth} · move{x,y} · down{x,y,count} · up{x,y,count} · drag{x,y} · scroll{x,y,dy,dx} · key{combo}
//      type{text} · osa{script}
// Coordinates: global display points, top-left origin (same space as AX frames and CGEvent).
import AppKit
import ApplicationServices
import Foundation

func now() -> Double { Date().timeIntervalSince1970 }
func out(_ obj: [String: Any]) {
    if let d = try? JSONSerialization.data(withJSONObject: obj, options: []), let s = String(data: d, encoding: .utf8) {
        FileHandle.standardOutput.write((s + "\n").data(using: .utf8)!)
    }
}

// ---------------- apps / windows ----------------
// NSWorkspace only sees the GUI session's apps when launched inside it; over SSH it is nearly empty.
// So resolve apps by pid from the process table / window list, and talk to them through AX (works from SSH).
struct AppRef { let pid: pid_t; let name: String }
func runningApp(_ name: String) -> AppRef? {
    let lname = name.lowercased()
    if let a = NSWorkspace.shared.runningApplications.first(where: { ($0.localizedName ?? "").lowercased() == lname || ($0.bundleIdentifier ?? "").lowercased() == lname }) {
        return AppRef(pid: a.processIdentifier, name: a.localizedName ?? name)
    }
    let p = Process(); p.executableURL = URL(fileURLWithPath: "/bin/ps"); p.arguments = ["-axo", "pid=,comm="]
    let pipe = Pipe(); p.standardOutput = pipe
    try? p.run(); p.waitUntilExit()
    let txt = String(data: pipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
    for line in txt.split(separator: "\n") {
        let t = line.trimmingCharacters(in: .whitespaces)
        guard let sp = t.firstIndex(of: " "), let pid = Int32(t[..<sp]) else { continue }
        let path = t[t.index(after: sp)...].lowercased()
        if path.contains("/\(lname).app/contents/macos/") { return AppRef(pid: pid, name: name) }
    }
    if let info = CGWindowListCopyWindowInfo([.optionAll], kCGNullWindowID) as? [[String: Any]],
       let w = info.first(where: { (($0[kCGWindowOwnerName as String] as? String) ?? "").lowercased() == lname }) {
        return AppRef(pid: pid_t(w[kCGWindowOwnerPID as String] as? Int ?? 0), name: name)
    }
    return nil
}
func frontApp() -> [String: Any] {
    let sys = AXUIElementCreateSystemWide()
    guard let a = ax(sys, kAXFocusedApplicationAttribute) else { return ["name": "", "pid": 0] }
    let el = a as! AXUIElement
    var pid: pid_t = 0
    AXUIElementGetPid(el, &pid)
    return ["name": axStr(el, kAXTitleAttribute), "pid": pid]
}

func windowsOf(pid: pid_t?) -> [[String: Any]] {
    guard let info = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] else { return [] }
    var res: [[String: Any]] = []
    for w in info {
        let layer = w[kCGWindowLayer as String] as? Int ?? 0
        let owner = w[kCGWindowOwnerPID as String] as? Int ?? 0
        if let p = pid, owner != Int(p) { continue }
        guard let b = w[kCGWindowBounds as String] as? [String: Double] else { continue }
        res.append(["id": w[kCGWindowNumber as String] as? Int ?? 0, "pid": owner, "layer": layer,
                    "owner": w[kCGWindowOwnerName as String] as? String ?? "",
                    "x": b["X"] ?? 0, "y": b["Y"] ?? 0, "w": b["Width"] ?? 0, "h": b["Height"] ?? 0])
    }
    return res
}

// ---------------- accessibility ----------------
func ax(_ el: AXUIElement, _ attr: String) -> AnyObject? {
    var v: AnyObject?
    return AXUIElementCopyAttributeValue(el, attr as CFString, &v) == .success ? v : nil
}
func axStr(_ el: AXUIElement, _ attr: String) -> String {
    guard let v = ax(el, attr) else { return "" }
    if let s = v as? String { return s }
    if let n = v as? NSNumber { return n.stringValue }
    return ""
}
func axFrame(_ el: AXUIElement) -> CGRect? {
    guard let p = ax(el, kAXPositionAttribute), let s = ax(el, kAXSizeAttribute) else { return nil }
    var pt = CGPoint.zero, sz = CGSize.zero
    AXValueGetValue(p as! AXValue, .cgPoint, &pt)
    AXValueGetValue(s as! AXValue, .cgSize, &sz)
    return CGRect(origin: pt, size: sz)
}
func describe(_ el: AXUIElement, _ f: CGRect?) -> [String: Any] {
    var d: [String: Any] = ["role": axStr(el, kAXRoleAttribute), "subrole": axStr(el, kAXSubroleAttribute),
                            "title": axStr(el, kAXTitleAttribute), "desc": axStr(el, kAXDescriptionAttribute),
                            "id": axStr(el, "AXIdentifier"), "help": axStr(el, kAXHelpAttribute)]
    let v = axStr(el, kAXValueAttribute)
    d["value"] = String(v.prefix(120))
    if let f = f { d["bbox"] = ["x": f.origin.x, "y": f.origin.y, "width": f.size.width, "height": f.size.height] }
    return d
}

struct Query {
    var conds: [(String, String, Bool)] = []   // field, value(lowercased), exact
    var index = 1
    var scope = "windows"                        // windows | menubar | all
    init(_ q: String) {
        // "text:Foo" handled by the caller; here: "role=AXButton;title=Foo;desc~=bar;@2;in=menubar"
        for part in q.split(separator: ";").map({ $0.trimmingCharacters(in: .whitespaces) }) where !part.isEmpty {
            if part.hasPrefix("@"), let n = Int(part.dropFirst()) { index = n; continue }
            if part.hasPrefix("in=") { scope = String(part.dropFirst(3)); continue }
            if let r = part.range(of: "~=") {
                conds.append((String(part[..<r.lowerBound]), String(part[r.upperBound...]).lowercased(), false))
            } else if let r = part.range(of: "=") {
                conds.append((String(part[..<r.lowerBound]), String(part[r.upperBound...]).lowercased(), true))
            }
        }
    }
    func match(_ d: [String: Any]) -> Bool {
        for (k, v, exact) in conds {
            let fields = k == "any" || k == "text" ? ["title", "desc", "value", "id", "help"] : [k]
            let ok = fields.contains { f in
                let s = ((d[f] as? String) ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
                return exact ? s == v : (!v.isEmpty && s.contains(v))
            }
            if !ok { return false }
        }
        return true
    }
}

func walk(_ el: AXUIElement, depth: Int, maxDepth: Int, budget: inout Int, visit: (AXUIElement, [String: Any]) -> Bool) {
    if budget <= 0 || depth > maxDepth { return }
    budget -= 1
    let f = axFrame(el)
    let d = describe(el, f)
    if !visit(el, d) { return }
    let role = d["role"] as? String ?? ""
    // closed menus: their items exist in the AX tree but are not on screen — don't descend unless open
    if role == "AXMenuBarItem" || role == "AXMenuItem" {
        let open = (ax(el, kAXSelectedAttribute) as? Bool) ?? false
        if !open { return }
    }
    if let kids = ax(el, kAXChildrenAttribute) as? [AXUIElement] {
        for k in kids { walk(k, depth: depth + 1, maxDepth: maxDepth, budget: &budget, visit: visit) }
    }
}

func roots(_ app: AXUIElement, scope: String) -> [AXUIElement] {
    var r: [AXUIElement] = []
    if scope == "windows" || scope == "all" {
        if let w = ax(app, kAXFocusedWindowAttribute) { r.append(w as! AXUIElement) }
        for w in (ax(app, kAXWindowsAttribute) as? [AXUIElement]) ?? [] where !r.contains(where: { CFEqual($0, w) }) { r.append(w) }
        // open menus (context menus, pop-up buttons) are children of the app, not of a window
        for k in (ax(app, kAXChildrenAttribute) as? [AXUIElement]) ?? [] where axStr(k, kAXRoleAttribute) == "AXMenu" { r.append(k) }
    }
    if scope == "menubar" || scope == "all" || scope == "windows" {
        if let mb = ax(app, kAXMenuBarAttribute) { r.append(mb as! AXUIElement) }
    }
    return r
}

func onScreen(_ f: CGRect?) -> Bool {
    guard let f = f, f.width >= 2, f.height >= 2 else { return false }
    let s = CGDisplayBounds(CGMainDisplayID())
    return f.intersects(s.insetBy(dx: -4, dy: -4))
}

func find(app name: String, query q: String, limit: Int) -> [String: Any] {
    guard let ra = runningApp(name) else { return ["ok": false, "error": "app not running: \(name)"] }
    let app = AXUIElementCreateApplication(ra.pid)
    var query: Query
    if q.hasPrefix("text:") {
        query = Query(""); query.conds = [("any", String(q.dropFirst(5)).lowercased(), true)]
    } else if q.hasPrefix("menu:") {   // menu:File>Export…  → the last item of the path (earlier ones must be open)
        let path = q.dropFirst(5).split(separator: ">").map { String($0).trimmingCharacters(in: .whitespaces).lowercased() }
        return menuPath(app, path)
    } else {
        query = Query(q.hasPrefix("ax:") ? String(q.dropFirst(3)) : q)
    }
    var hits: [[String: Any]] = []
    var budget = 6000
    for r in roots(app, scope: query.scope) {
        walk(r, depth: 0, maxDepth: 40, budget: &budget) { _, d in
            if query.match(d), let b = d["bbox"] as? [String: Double],
               onScreen(CGRect(x: b["x"]!, y: b["y"]!, width: b["width"]!, height: b["height"]!)) {
                hits.append(d)
            }
            return hits.count < max(limit, query.index) + 50
        }
    }
    if hits.isEmpty, query.conds.count == 1, query.conds[0].2 {   // exact text miss → contains
        query.conds[0].2 = false
        budget = 6000
        for r in roots(app, scope: query.scope) {
            walk(r, depth: 0, maxDepth: 40, budget: &budget) { _, d in
                if query.match(d), let b = d["bbox"] as? [String: Double],
                   onScreen(CGRect(x: b["x"]!, y: b["y"]!, width: b["width"]!, height: b["height"]!)) { hits.append(d) }
                return hits.count < 60
            }
        }
    }
    // order top→bottom, left→right so "@n" is stable and readable
    hits.sort { a, b in
        let ba = a["bbox"] as! [String: Double], bb = b["bbox"] as! [String: Double]
        return abs(ba["y"]! - bb["y"]!) > 4 ? ba["y"]! < bb["y"]! : ba["x"]! < bb["x"]!
    }
    let i = query.index - 1
    return ["ok": true, "count": hits.count, "hit": i < hits.count ? hits[i] : NSNull(), "hits": Array(hits.prefix(limit))]
}

func menuPath(_ app: AXUIElement, _ path: [String]) -> [String: Any] {
    guard let mbv = ax(app, kAXMenuBarAttribute) else { return ["ok": false, "error": "no menu bar"] }
    var level: [AXUIElement] = (ax(mbv as! AXUIElement, kAXChildrenAttribute) as? [AXUIElement]) ?? []
    var cur: AXUIElement?
    for (i, name) in path.enumerated() {
        cur = level.first { axStr($0, kAXTitleAttribute).lowercased() == name }
            ?? level.first { axStr($0, kAXTitleAttribute).lowercased().hasPrefix(name) }
        guard let c = cur else { return ["ok": true, "count": 0, "hit": NSNull(), "missing": name] }
        if i < path.count - 1 {
            // descend: item → AXMenu → items
            let menus = (ax(c, kAXChildrenAttribute) as? [AXUIElement]) ?? []
            level = menus.flatMap { (ax($0, kAXChildrenAttribute) as? [AXUIElement]) ?? [] }
        }
    }
    let f = axFrame(cur!)
    let d = describe(cur!, f)
    return ["ok": true, "count": onScreen(f) ? 1 : 0, "hit": onScreen(f) ? d : NSNull(), "offscreen": !onScreen(f)]
}

func focused(app name: String) -> [String: Any] {
    guard let ra = runningApp(name) else { return ["ok": false, "error": "app not running"] }
    let app = AXUIElementCreateApplication(ra.pid)
    guard let el = ax(app, kAXFocusedUIElementAttribute) else { return ["ok": true, "hit": NSNull()] }
    let e = el as! AXUIElement
    return ["ok": true, "hit": describe(e, axFrame(e))]
}

func tree(app name: String, depth: Int) -> [String: Any] {
    guard let ra = runningApp(name) else { return ["ok": false, "error": "app not running"] }
    let app = AXUIElementCreateApplication(ra.pid)
    var lines: [String] = []
    var budget = 3000
    func rec(_ el: AXUIElement, _ d: Int) {
        if d > depth || budget <= 0 { return }
        budget -= 1
        let f = axFrame(el)
        let x = describe(el, f)
        var s = String(repeating: "  ", count: d) + "\(x["role"]!)"
        for k in ["subrole", "title", "desc", "id", "value"] { if let v = x[k] as? String, !v.isEmpty { s += " \(k)=\(v.debugDescription)" } }
        if let f = f { s += String(format: " [%.0f,%.0f %.0fx%.0f]", f.origin.x, f.origin.y, f.width, f.height) }
        lines.append(s)
        let role = x["role"] as? String ?? ""
        if role == "AXMenuBarItem" && !((ax(el, kAXSelectedAttribute) as? Bool) ?? false) { return }
        for k in (ax(el, kAXChildrenAttribute) as? [AXUIElement]) ?? [] { rec(k, d + 1) }
    }
    for r in roots(app, scope: "windows") { rec(r, 0) }
    return ["ok": true, "tree": lines.joined(separator: "\n")]
}

// ---------------- input ----------------
let src = CGEventSource(stateID: .hidSystemState)
var buttonDown = false
var lastClick: (Double, CGPoint, Int) = (0, .zero, 0)

func post(_ e: CGEvent?) { e?.post(tap: .cghidEventTap) }
func move(_ p: CGPoint) {
    post(CGEvent(mouseEventSource: src, mouseType: buttonDown ? .leftMouseDragged : .mouseMoved, mouseCursorPosition: p, mouseButton: .left))
}
func button(_ p: CGPoint, down: Bool, count: Int) {
    let e = CGEvent(mouseEventSource: src, mouseType: down ? .leftMouseDown : .leftMouseUp, mouseCursorPosition: p, mouseButton: .left)
    e?.setIntegerValueField(.mouseEventClickState, value: Int64(count))
    buttonDown = down
    post(e)
}
func scroll(_ p: CGPoint, dy: Double, dx: Double) {
    move(p)
    // pixel units; positive wheel1 = content moves down (scroll up), so negate "dy = scroll the page down by dy px"
    let e = CGEvent(scrollWheelEvent2Source: src, units: .pixel, wheelCount: 2, wheel1: Int32(-dy.rounded()), wheel2: Int32(-dx.rounded()), wheel3: 0)
    e?.location = p
    post(e)
}

let KEYCODES: [String: CGKeyCode] = [
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12, "w": 13, "e": 14,
    "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25, "7": 26, "-": 27,
    "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35, "l": 37, "j": 38, "'": 39, "k": 40, ";": 41,
    "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46, ".": 47, "`": 50,
    "enter": 36, "return": 36, "tab": 48, "space": 49, " ": 49, "backspace": 51, "delete": 51, "escape": 53, "esc": 53,
    "forwarddelete": 117, "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
    "arrowleft": 123, "left": 123, "arrowright": 124, "right": 124, "arrowdown": 125, "down": 125, "arrowup": 126, "up": 126,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100,
]
func key(_ combo: String) -> String? {
    let parts = combo == "+" ? ["+"] : combo.split(separator: "+").map(String.init)
    var flags: CGEventFlags = []
    for m in parts.dropLast() {
        switch m.lowercased() {
        case "meta", "cmd", "command": flags.insert(.maskCommand)
        case "shift": flags.insert(.maskShift)
        case "alt", "option", "opt": flags.insert(.maskAlternate)
        case "ctrl", "control": flags.insert(.maskControl)
        default: return "unknown modifier \(m)"
        }
    }
    guard let k = parts.last, let code = KEYCODES[k.lowercased()] else { return "unknown key \(combo)" }
    for down in [true, false] {
        let e = CGEvent(keyboardEventSource: src, virtualKey: code, keyDown: down)
        e?.flags = flags
        post(e)
        usleep(12000)
    }
    return nil
}
func typeText(_ s: String) {
    for ch in s {
        let u = Array(String(ch).utf16)
        for down in [true, false] {
            let e = CGEvent(keyboardEventSource: src, virtualKey: 0, keyDown: down)
            e?.flags = []
            e?.keyboardSetUnicodeString(stringLength: u.count, unicodeString: u)
            post(e)
            usleep(6000)
        }
    }
}

func osa(_ script: String) -> [String: Any] {
    var err: NSDictionary?
    guard let s = NSAppleScript(source: script) else { return ["ok": false, "error": "bad script"] }
    let r = s.executeAndReturnError(&err)
    if let e = err { return ["ok": false, "error": "\(e)"] }
    return ["ok": true, "result": r.stringValue ?? ""]
}

// ---------------- dispatch ----------------
func handle(_ m: [String: Any]) -> [String: Any] {
    let op = m["op"] as? String ?? ""
    let x = (m["x"] as? Double) ?? Double((m["x"] as? Int) ?? 0)
    let y = (m["y"] as? Double) ?? Double((m["y"] as? Int) ?? 0)
    let p = CGPoint(x: x, y: y)
    switch op {
    case "ping":
        return ["ok": true, "t": now(), "ax": AXIsProcessTrusted()]
    case "screen":
        let b = CGDisplayBounds(CGMainDisplayID())
        let mode = CGDisplayCopyDisplayMode(CGMainDisplayID())
        let dpr = mode.map { Double($0.pixelWidth) / Double($0.width) } ?? 1
        return ["ok": true, "w": b.width, "h": b.height, "dpr": dpr]
    case "apps":
        var seen = Set<String>()
        let ws = windowsOf(pid: nil).filter { ($0["layer"] as? Int) == 0 }.compactMap { w -> [String: Any]? in
            let o = w["owner"] as? String ?? ""; if seen.contains(o) { return nil }; seen.insert(o); return ["name": o, "pid": w["pid"]!] }
        return ["ok": true, "apps": ws]
    case "windows":
        let pid = (m["app"] as? String).flatMap { runningApp($0)?.pid }
        return ["ok": true, "windows": windowsOf(pid: pid)]
    case "activate":
        let name = m["app"] as? String ?? ""
        if runningApp(name) == nil || (m["launch"] as? Bool) == true {
            let p = Process(); p.executableURL = URL(fileURLWithPath: "/usr/bin/open"); p.arguments = ["-a", name]
            try? p.run(); p.waitUntilExit()
            for _ in 0..<50 where runningApp(name) == nil { usleep(100000) }
        }
        guard let ra = runningApp(name) else { return ["ok": false, "error": "not running"] }
        let app = AXUIElementCreateApplication(ra.pid)
        let r = AXUIElementSetAttributeValue(app, kAXFrontmostAttribute as CFString, kCFBooleanTrue)
        return ["ok": r == .success, "pid": ra.pid, "ax": r.rawValue]
    case "front":
        return ["ok": true].merging(frontApp()) { a, _ in a }
    case "find":
        return find(app: m["app"] as? String ?? "", query: m["query"] as? String ?? "", limit: m["limit"] as? Int ?? 5)
    case "focused":
        return focused(app: m["app"] as? String ?? "")
    case "tree":
        return tree(app: m["app"] as? String ?? "", depth: m["depth"] as? Int ?? 6)
    case "move":
        move(p); return ["ok": true]
    case "down":
        button(p, down: true, count: m["count"] as? Int ?? 1); return ["ok": true]
    case "up":
        button(p, down: false, count: m["count"] as? Int ?? 1); return ["ok": true]
    case "scroll":
        scroll(p, dy: (m["dy"] as? Double) ?? Double(m["dy"] as? Int ?? 0), dx: (m["dx"] as? Double) ?? Double(m["dx"] as? Int ?? 0))
        return ["ok": true]
    case "key":
        if let e = key(m["combo"] as? String ?? "") { return ["ok": false, "error": e] }
        return ["ok": true]
    case "type":
        typeText(m["text"] as? String ?? ""); return ["ok": true]
    case "osa":
        return osa(m["script"] as? String ?? "")
    default:
        return ["ok": false, "error": "unknown op \(op)"]
    }
}

