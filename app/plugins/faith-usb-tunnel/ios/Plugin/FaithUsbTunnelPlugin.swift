import Foundation
import Capacitor
import Photos
import UIKit

@objc(FaithUsbTunnelPlugin)
public class FaithUsbTunnelPlugin: CAPPlugin, CAPBridgedPlugin {
    public let identifier = "FaithUsbTunnelPlugin"
    public let jsName = "FaithUsbTunnel"
    public let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "getStatus", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "reconnect", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "saveMedia", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "setFlightMode", returnType: CAPPluginReturnPromise),
    ]

    private let localPort: UInt16 = 18080
    private var fmuxBridge: FmuxBridge?

    public override func load() {
        super.load()
        UserDefaults.standard.set(false, forKey: "faith_flight_landscape")
        let b = FmuxBridge(localPort: localPort, muxPort: 23456) { [weak self] connected in
            guard let self = self else { return }
            self.notifyListeners("tunnelState", data: [
                "connected": connected,
                "transport": connected ? "usbmux" : "none",
                "localPort": Int(self.localPort)
            ], retainUntilConsumed: true)
        }
        self.fmuxBridge = b
        b.start()
    }

    deinit {
        fmuxBridge?.stop()
    }

    @objc func getStatus(_ call: CAPPluginCall) {
        let conn = fmuxBridge?.isConnected ?? false
        call.resolve([
            "connected": conn,
            "transport": conn ? "usbmux" : "none",
            "localPort": Int(localPort)
        ])
    }

    @objc func reconnect(_ call: CAPPluginCall) {
        fmuxBridge?.restartMux()
        call.resolve(["ok": true])
    }

    @objc func saveMedia(_ call: CAPPluginCall) {
        guard let b64 = call.getString("dataBase64"),
              let data = Data(base64Encoded: b64) else {
            call.reject("Missing or invalid dataBase64")
            return
        }
        let filename = call.getString("filename") ?? "faith-\(Int(Date().timeIntervalSince1970)).bin"
        let mimeType = call.getString("mimeType") ?? "application/octet-stream"

        if mimeType.hasPrefix("image/") {
            guard let img = UIImage(data: data) else {
                call.reject("Could not decode image data")
                return
            }
            PHPhotoLibrary.requestAuthorization(for: .addOnly) { status in
                guard status == .authorized || status == .limited else {
                    call.reject("Photo library permission denied")
                    return
                }
                PHPhotoLibrary.shared().performChanges({
                    PHAssetChangeRequest.creationRequestForAsset(from: img)
                }) { ok, err in
                    if ok {
                        call.resolve(["ok": true, "location": "Photos/\(filename)"])
                    } else {
                        call.reject("Failed to save image: \(err?.localizedDescription ?? "unknown")")
                    }
                }
            }
            return
        }

        let tmpUrl = FileManager.default.temporaryDirectory.appendingPathComponent(filename)
        do {
            try data.write(to: tmpUrl, options: .atomic)
        } catch {
            call.reject("Temp write failed: \(error.localizedDescription)")
            return
        }

        if mimeType.hasPrefix("video/") {
            PHPhotoLibrary.requestAuthorization(for: .addOnly) { status in
                guard status == .authorized || status == .limited else {
                    call.reject("Photo library permission denied")
                    return
                }
                PHPhotoLibrary.shared().performChanges({
                    PHAssetChangeRequest.creationRequestForAssetFromVideo(atFileURL: tmpUrl)
                }) { ok, err in
                    try? FileManager.default.removeItem(at: tmpUrl)
                    if ok {
                        call.resolve(["ok": true, "location": "Photos/\(filename)"])
                    } else {
                        call.reject("Failed to save video: \(err?.localizedDescription ?? "unknown")")
                    }
                }
            }
            return
        }

        call.resolve(["ok": true, "location": tmpUrl.lastPathComponent])
    }

    @objc func setFlightMode(_ call: CAPPluginCall) {
        let enabled = call.getBool("enabled") ?? false
        DispatchQueue.main.async {
            UserDefaults.standard.set(enabled, forKey: "faith_flight_landscape")
            UIApplication.shared.isIdleTimerDisabled = enabled
            if #available(iOS 16.0, *) {
                self.bridge?.viewController?.setNeedsUpdateOfSupportedInterfaceOrientations()
                if let scene = UIApplication.shared.connectedScenes.first as? UIWindowScene {
                    let mask: UIInterfaceOrientationMask = enabled ? .landscapeRight : .all
                    scene.requestGeometryUpdate(.iOS(interfaceOrientations: mask)) { _ in }
                }
            } else {
                let orient = enabled ? UIInterfaceOrientation.landscapeRight : UIInterfaceOrientation.portrait
                UIDevice.current.setValue(orient.rawValue, forKey: "orientation")
                UIViewController.attemptRotationToDeviceOrientation()
            }
            call.resolve(["ok": true, "landscape": enabled])
        }
    }
}
