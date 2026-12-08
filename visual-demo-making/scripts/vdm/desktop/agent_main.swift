// VDMAgent.app — the desktop-macos driver's agent. Runs inside the user's GUI session (launched with `open`), holds the
// two grants the user gives it once (Privacy & Security → Accessibility, and Screen & System Audio Recording), and serves
// JSON-line ops on a Unix socket ~/.vdm/agent.sock (clients: `ssh host nc -U ~/.vdm/agent.sock`, or local).
//
// ops = core.swift ops (ping, screen, apps, windows, activate, front, find, focused, tree, move, down, up, scroll, key,
//       type, osa) + perm · request_perm · cap_start{out,fps,rect,audio,quality,scale,only_apps,background} · cap_stop ·
//       cap_status · quit
// An ad-hoc signed rebuild changes the code hash and macOS drops the grants → build_macos.sh skips rebuilding when the
// sources are unchanged. Keep ops generic so the driver can evolve without touching this app.
import AppKit
import AVFoundation
import CoreImage
import CoreMedia
import Foundation
import ScreenCaptureKit

func hostEpoch(_ pts: CMTime) -> Double {
    let hostNow = CMClockGetTime(CMClockGetHostTimeClock()).seconds
    return Date().timeIntervalSince1970 - (hostNow - pts.seconds)
}

final class Recorder: NSObject, SCStreamOutput, SCStreamDelegate {
    let out: URL
    let quality: Double
    let ci = CIContext(options: [.useSoftwareRenderer: false])
    let cs = CGColorSpace(name: CGColorSpace.sRGB)!
    let writeQ = DispatchQueue(label: "vdm.write")
    var n = 0, dropped = 0
    var log: FileHandle
    var audioFile: AVAudioFile?
    var audioT0: Double?
    var lastError: String?
    var stream: SCStream?
    var info: [String: Any] = [:]

    init(out: URL, quality: Double) throws {
        self.out = out; self.quality = quality
        try FileManager.default.createDirectory(at: out.appendingPathComponent("frames"), withIntermediateDirectories: true)
        let p = out.appendingPathComponent("frames.jsonl")
        FileManager.default.createFile(atPath: p.path, contents: nil)
        log = try FileHandle(forWritingTo: p)
    }

    func start(fps: Int, rect r: [Double]?, audio: Bool, scale: Double, onlyApps: [String], background: [Double]) async throws -> [String: Any] {
        let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
        guard let display = content.displays.first(where: { $0.displayID == CGMainDisplayID() }) ?? content.displays.first else {
            throw NSError(domain: "vdm", code: 1, userInfo: [NSLocalizedDescriptionKey: "no display"])
        }
        // only_apps: record just these apps (+ the menu bar strip, which belongs to the WindowServer, not to an app).
        // Every other app is excluded — wallpaper (Dock/WallpaperAgent), desktop icons (Finder), widgets
        // (NotificationCenter), status items (ControlCenter/SystemUIServer), other windows — so private pixels are
        // never captured; excluded areas show `background`.
        let wanted = Set(onlyApps.map { $0.lowercased() })
        let myPid = ProcessInfo.processInfo.processIdentifier
        let excluded = content.applications.filter { a in
            if a.processID == myPid { return true }
            if wanted.isEmpty { return false }
            return !(wanted.contains(a.applicationName.lowercased()) || wanted.contains(a.bundleIdentifier.lowercased()))
        }
        let filter = SCContentFilter(display: display, excludingApplications: excluded, exceptingWindows: [])
        let cfg = SCStreamConfiguration()
        var rect = CGRect(x: 0, y: 0, width: display.width, height: display.height)
        if let v = r, v.count == 4 { rect = CGRect(x: v[0], y: v[1], width: v[2], height: v[3]); cfg.sourceRect = rect }
        let px = Double(filter.pointPixelScale) * scale
        cfg.width = Int(rect.width * px); cfg.height = Int(rect.height * px)
        cfg.minimumFrameInterval = CMTime(value: 1, timescale: CMTimeScale(fps))
        cfg.showsCursor = false
        cfg.queueDepth = 8
        cfg.pixelFormat = kCVPixelFormatType_32BGRA
        cfg.colorSpaceName = CGColorSpace.sRGB
        if background.count >= 3 {
            cfg.backgroundColor = CGColor(srgbRed: background[0], green: background[1], blue: background[2], alpha: 1)
        }
        if audio { cfg.capturesAudio = true; cfg.excludesCurrentProcessAudio = true; cfg.sampleRate = 48000; cfg.channelCount = 2 }
        let s = SCStream(filter: filter, configuration: cfg, delegate: self)
        try s.addStreamOutput(self, type: .screen, sampleHandlerQueue: DispatchQueue(label: "vdm.screen"))
        if audio { try s.addStreamOutput(self, type: .audio, sampleHandlerQueue: DispatchQueue(label: "vdm.audio")) }
        try await s.startCapture()
        stream = s
        info = ["w": cfg.width, "h": cfg.height, "excluded_apps": excluded.count, "rect": [rect.origin.x, rect.origin.y, rect.width, rect.height],
                "pointPixelScale": filter.pointPixelScale, "t_start": Date().timeIntervalSince1970]
        return info
    }

    func stop() async -> [String: Any] {
        if let s = stream { try? await s.stopCapture() }
        stream = nil
        writeQ.sync {}
        try? log.close()
        audioFile = nil
        if let t0 = audioT0, let j = try? JSONSerialization.data(withJSONObject: ["t0": t0, "file": "audio.caf"]) {
            try? j.write(to: out.appendingPathComponent("audio.json"))
        }
        return ["frames": n, "dropped": dropped, "error": lastError ?? NSNull(), "audio_t0": audioT0 ?? NSNull()]
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer sb: CMSampleBuffer, of type: SCStreamOutputType) {
        if type == .screen { screen(sb) } else if type == .audio { audio(sb) }
    }
    func stream(_ stream: SCStream, didStopWithError error: Error) { lastError = "\(error)" }

    func screen(_ sb: CMSampleBuffer) {
        guard let att = CMSampleBufferGetSampleAttachmentsArray(sb, createIfNecessary: false) as? [[SCStreamFrameInfo: Any]],
              let raw = att.first?[.status] as? Int, SCFrameStatus(rawValue: raw) == .complete,
              let pb = CMSampleBufferGetImageBuffer(sb) else { return }
        let t = hostEpoch(CMSampleBufferGetPresentationTimeStamp(sb))
        n += 1
        let name = String(format: "%06d.jpg", n)
        let url = out.appendingPathComponent("frames").appendingPathComponent(name)
        guard let data = ci.jpegRepresentation(of: CIImage(cvPixelBuffer: pb), colorSpace: cs,
              options: [kCGImageDestinationLossyCompressionQuality as CIImageRepresentationOption: quality]) else { dropped += 1; return }
        let line = "{\"t\": \(String(format: "%.4f", t)), \"f\": \"\(name)\"}\n"
        writeQ.async { try? data.write(to: url); self.log.write(line.data(using: .utf8)!) }
    }

    func audio(_ sb: CMSampleBuffer) {
        guard let fd = CMSampleBufferGetFormatDescription(sb), let asbd = CMAudioFormatDescriptionGetStreamBasicDescription(fd) else { return }
        var desc = asbd.pointee
        guard let fmt = AVAudioFormat(streamDescription: &desc) else { return }
        let frames = AVAudioFrameCount(CMSampleBufferGetNumSamples(sb))
        guard let buf = AVAudioPCMBuffer(pcmFormat: fmt, frameCapacity: frames) else { return }
        buf.frameLength = frames
        guard CMSampleBufferCopyPCMDataIntoAudioBufferList(sb, at: 0, frameCount: Int32(frames), into: buf.mutableAudioBufferList) == noErr else { return }
        if audioFile == nil {
            audioT0 = hostEpoch(CMSampleBufferGetPresentationTimeStamp(sb))
            audioFile = try? AVAudioFile(forWriting: out.appendingPathComponent("audio.caf"), settings: fmt.settings,
                                         commonFormat: fmt.commonFormat, interleaved: fmt.isInterleaved)
        }
        try? audioFile?.write(from: buf)
    }
}

var recorder: Recorder?

func blocking<T>(_ f: @escaping () async -> T) -> T {
    let sema = DispatchSemaphore(value: 0)
    var r: T?
    Task { r = await f(); sema.signal() }
    sema.wait()
    return r!
}

func agentHandle(_ m: [String: Any]) -> [String: Any] {
    switch m["op"] as? String ?? "" {
    case "perm":
        return ["ok": true, "ax": AXIsProcessTrusted(), "screen": CGPreflightScreenCaptureAccess(), "pid": ProcessInfo.processInfo.processIdentifier]
    case "request_perm":   // adds VDMAgent to both Settings lists (prompts appear); the USER switches them on
        let ax = AXIsProcessTrustedWithOptions([kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary)
        let sc = CGPreflightScreenCaptureAccess() || CGRequestScreenCaptureAccess()
        return ["ok": true, "ax": ax, "screen": sc]
    case "cap_start":
        if recorder != nil { return ["ok": false, "error": "already recording"] }
        guard CGPreflightScreenCaptureAccess() else { return ["ok": false, "error": "no Screen Recording permission"] }
        let out = URL(fileURLWithPath: (m["out"] as? String ?? "/tmp/vdmcap").replacingOccurrences(of: "~", with: NSHomeDirectory()))
        do {
            let r = try Recorder(out: out, quality: (m["quality"] as? NSNumber)?.doubleValue ?? 0.88)
            let res: Result<[String: Any], Error> = blocking {
                do { return .success(try await r.start(fps: m["fps"] as? Int ?? 30,
                                                       rect: (m["rect"] as? [NSNumber])?.map { $0.doubleValue },
                                                       audio: m["audio"] as? Bool ?? false, scale: (m["scale"] as? NSNumber)?.doubleValue ?? 1,
                                                       onlyApps: m["only_apps"] as? [String] ?? [],
                                                       background: (m["background"] as? [NSNumber])?.map { $0.doubleValue } ?? [])) }
                catch { return .failure(error) }
            }
            switch res {
            case .success(let info): recorder = r; return ["ok": true].merging(info) { a, _ in a }
            case .failure(let e): return ["ok": false, "error": "\(e)"]
            }
        } catch { return ["ok": false, "error": "\(error)"] }
    case "cap_status":
        guard let r = recorder else { return ["ok": true, "recording": false] }
        return ["ok": true, "recording": true, "frames": r.n, "error": r.lastError ?? NSNull()]
    case "cap_stop":
        guard let r = recorder else { return ["ok": false, "error": "not recording"] }
        recorder = nil
        return ["ok": true].merging(blocking { await r.stop() }) { a, _ in a }
    case "quit":
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.2) { exit(0) }
        return ["ok": true]
    default:
        return handle(m)
    }
}

// ---------------- Unix socket server (one thread per client, ops serialised on one queue) ----------------
let opQ = DispatchQueue(label: "vdm.ops")
let sockPath = NSHomeDirectory() + "/.vdm/agent.sock"

func serveClient(_ fd: Int32) {
    let fh = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
    var buf = Data()
    while true {
        let chunk = fh.availableData
        if chunk.isEmpty { break }
        buf.append(chunk)
        while let nl = buf.firstIndex(of: 0x0A) {
            let line = buf.subdata(in: buf.startIndex..<nl)
            buf.removeSubrange(buf.startIndex...nl)
            guard let m = try? JSONSerialization.jsonObject(with: line) as? [String: Any] else { continue }
            var r: [String: Any] = [:]
            opQ.sync { r = agentHandle(m) }
            if (m["noreply"] as? Bool) == true { continue }
            r["id"] = m["id"] ?? NSNull()
            if let d = try? JSONSerialization.data(withJSONObject: r) { fh.write(d + Data([0x0A])) }
        }
    }
}

func startServer() {
    try? FileManager.default.createDirectory(atPath: NSHomeDirectory() + "/.vdm", withIntermediateDirectories: true)
    unlink(sockPath)
    let s = socket(AF_UNIX, SOCK_STREAM, 0)
    var addr = sockaddr_un()
    addr.sun_family = sa_family_t(AF_UNIX)
    _ = withUnsafeMutablePointer(to: &addr.sun_path) { p in
        sockPath.withCString { strncpy(UnsafeMutableRawPointer(p).assumingMemoryBound(to: CChar.self), $0, 103) }
    }
    let ok = withUnsafePointer(to: &addr) { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { bind(s, $0, socklen_t(MemoryLayout<sockaddr_un>.size)) } }
    guard ok == 0 else { NSLog("vdm: bind failed \(errno)"); exit(1) }
    chmod(sockPath, 0o600)
    listen(s, 8)
    Thread.detachNewThread {
        while true {
            let c = accept(s, nil, nil)
            if c < 0 { continue }
            Thread.detachNewThread { serveClient(c) }
        }
    }
}

setvbuf(stdout, nil, _IOLBF, 0)
NSApplication.shared.setActivationPolicy(.accessory)
startServer()
NSLog("VDMAgent listening on \(sockPath)")
NSApplication.shared.run()
