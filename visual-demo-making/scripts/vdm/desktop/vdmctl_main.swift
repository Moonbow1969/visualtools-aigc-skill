// vdmctl CLI: one-shot ops or `serve` (JSON lines), run over SSH or locally. Needs no grants of its own for `ocr`.
// Over SSH, AX sees menus/Dock but not window contents — real runs go through VDMAgent.app; vdmctl adds:
//   ocr{dir | path, langs, scale}   Vision text recognition on the newest captured frame in DIR (frames.jsonl tail) or
//                                   on PATH → {"items":[{"text","bbox":{x,y,width,height} in points,"conf"}], "frame"}
// Kept out of core.swift on purpose: changing core.swift rebuilds VDMAgent, which drops the user's grants.
import AppKit
import Foundation
import ImageIO
import Vision

func latestFrame(_ dir: String) -> String? {
    let d = (dir as NSString).expandingTildeInPath
    guard let txt = try? String(contentsOfFile: d + "/frames.jsonl", encoding: .utf8) else { return nil }
    for line in txt.split(separator: "\n").reversed() {
        guard let j = try? JSONSerialization.jsonObject(with: Data(line.utf8)) as? [String: Any], let f = j["f"] as? String else { continue }
        let p = d + "/frames/" + f
        if FileManager.default.fileExists(atPath: p) { return p }
    }
    return nil
}

func ocr(_ m: [String: Any]) -> [String: Any] {
    var path = m["path"] as? String
    if path == nil, let dir = m["dir"] as? String {
        for _ in 0..<20 { if let p = latestFrame(dir) { path = p; break }; usleep(100000) }
    }
    guard let p = path, let src = CGImageSourceCreateWithURL(URL(fileURLWithPath: (p as NSString).expandingTildeInPath) as CFURL, nil),
          let cg = CGImageSourceCreateImageAtIndex(src, 0, nil) else { return ["ok": false, "error": "no frame"] }
    let scale = (m["scale"] as? Double) ?? 1.0          // frame px per point
    let FW = Double(cg.width), FH = Double(cg.height)
    // Restrict Vision to the app window: its text detector returns NOTHING for a small window on a busy wallpaper
    // (mac-host 2026-11-08: Calculator over an illustration → 0 items; the same pixels as a crop → all digits).
    // regionOfInterest (normalised, bottom-left origin) does the crop inside Vision; result boxes are ROI-relative.
    var roi = CGRect(x: 0, y: 0, width: 1, height: 1)
    if let c = (m["crop"] as? [NSNumber])?.map({ $0.doubleValue }), c.count == 4 {
        let r = CGRect(x: c[0] * scale / FW, y: 1 - (c[1] + c[3]) * scale / FH, width: c[2] * scale / FW, height: c[3] * scale / FH)
            .intersection(CGRect(x: 0, y: 0, width: 1, height: 1))
        if r.width > 0.01, r.height > 0.01 { roi = r }
    }
    func box(_ r: CGRect) -> [String: Double] {      // ROI-normalised → image-normalised → points (top-left origin)
        let nx = roi.minX + r.minX * roi.width, ny = roi.minY + r.minY * roi.height
        let nw = r.width * roi.width, nh = r.height * roi.height
        return ["x": nx * FW / scale, "y": (1 - ny - nh) * FH / scale, "width": nw * FW / scale, "height": nh * FH / scale]
    }
    // two model revisions find different single glyphs (rev 3 missed "5","0","X" that rev 2 found, and vice versa) → union
    var items: [[String: Any]] = []
    var seen: [(Double, Double)] = []
    for rev in [VNRecognizeTextRequestRevision3, VNRecognizeTextRequestRevision2] {
        let req = VNRecognizeTextRequest()
        req.revision = rev
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        req.recognitionLanguages = (m["langs"] as? [String]) ?? ["zh-Hans", "en-US"]
        req.minimumTextHeight = rev == VNRecognizeTextRequestRevision2 ? 0.008 : 0
        req.regionOfInterest = roi
        do { try VNImageRequestHandler(cgImage: cg, orientation: .up).perform([req]) } catch { continue }
        for obs in req.results ?? [] {
            guard let c = obs.topCandidates(1).first else { continue }
            let b = box(obs.boundingBox)
            let cx = b["x"]! + b["width"]! / 2, cy = b["y"]! + b["height"]! / 2
            if seen.contains(where: { abs($0.0 - cx) < 8 && abs($0.1 - cy) < 8 }) { continue }
            seen.append((cx, cy))
            var it: [String: Any] = ["text": c.string, "bbox": b, "conf": c.confidence, "rev": rev]
            var words: [[String: Any]] = []
            c.string.enumerateSubstrings(in: c.string.startIndex..<c.string.endIndex, options: .byWords) { w, r, _, _ in
                if let w = w, let bb = try? c.boundingBox(for: r) { words.append(["text": w, "bbox": box(bb.boundingBox)]) }
            }
            if words.count > 1 { it["words"] = words }
            items.append(it)
        }
    }
    return ["ok": true, "frame": p, "w": FW / scale, "h": FH / scale, "items": items]
}

func dispatch(_ m: [String: Any]) -> [String: Any] {
    (m["op"] as? String) == "ocr" ? ocr(m) : handle(m)
}

let args = CommandLine.arguments
if args.count >= 2 && args[1] != "serve" {
    var m: [String: Any] = [:]
    if args.count >= 3, let d = args[2].data(using: .utf8), let j = try? JSONSerialization.jsonObject(with: d) as? [String: Any] { m = j }
    m["op"] = args[1]
    var r = dispatch(m)
    if let t = r["tree"] as? String { print(t); r["tree"] = nil }
    out(r)
    exit(0)
}
setvbuf(stdout, nil, _IOLBF, 0)
while let line = readLine() {
    guard let d = line.data(using: .utf8), let m = try? JSONSerialization.jsonObject(with: d) as? [String: Any] else {
        out(["ok": false, "error": "bad json"]); continue
    }
    var r = dispatch(m)
    if (m["noreply"] as? Bool) == true { continue }
    r["id"] = m["id"] ?? NSNull()
    out(r)
}
