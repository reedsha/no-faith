import Foundation

/// FMUX v1 client-side bridge for iOS.
/// Listens on TCP port 23456 for incoming Remote usbmuxd connections and on
/// 127.0.0.1:18080 for local WKWebView HTTP/WebSocket connections.
final class FmuxBridge {
    private let localPort: UInt16
    private let muxPort: UInt16
    private let onStateChange: (Bool) -> Void

    private let magic0: UInt8 = 0x46 // 'F'
    private let magic1: UInt8 = 0x4D // 'M'
    private let hdrLen = 8
    private let maxPayload = 16000

    private let typeOpen: UInt8 = 1
    private let typeData: UInt8 = 2
    private let typeClose: UInt8 = 3
    private let typePing: UInt8 = 4
    private let typePong: UInt8 = 5

    private let lock = NSLock()
    private let txLock = NSLock()
    private var running = false
    private var muxListenFd: Int32 = -1
    private var localListenFd: Int32 = -1
    private var muxClientFd: Int32 = -1
    private var streams: [UInt16: Int32] = [:]
    private var nextStreamId: UInt16 = 1

    init(localPort: UInt16 = 18080, muxPort: UInt16 = 23456, onStateChange: @escaping (Bool) -> Void) {
        self.localPort = localPort
        self.muxPort = muxPort
        self.onStateChange = onStateChange
    }

    var isConnected: Bool {
        lock.lock()
        defer { lock.unlock() }
        return muxClientFd >= 0
    }

    func start() {
        lock.lock()
        if running {
            lock.unlock()
            return
        }
        running = true
        lock.unlock()

        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            self?.runMuxListener()
        }
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            self?.runLocalListener()
        }
    }

    func restartMux() {
        lock.lock()
        let fd = muxClientFd
        muxClientFd = -1
        lock.unlock()
        if fd >= 0 {
            Darwin.shutdown(fd, SHUT_RDWR)
            Darwin.close(fd)
        }
    }

    func stop() {
        lock.lock()
        running = false
        let mListen = muxListenFd; muxListenFd = -1
        let lListen = localListenFd; localListenFd = -1
        let mClient = muxClientFd; muxClientFd = -1
        let openStreams = Array(streams.values)
        streams.removeAll()
        lock.unlock()

        if mListen >= 0 { Darwin.close(mListen) }
        if lListen >= 0 { Darwin.close(lListen) }
        if mClient >= 0 {
            Darwin.shutdown(mClient, SHUT_RDWR)
            Darwin.close(mClient)
        }
        for sfd in openStreams {
            Darwin.shutdown(sfd, SHUT_RDWR)
            Darwin.close(sfd)
        }
    }

    private func makeTcpListener(ip: String?, port: UInt16) -> Int32 {
        let fd = Darwin.socket(AF_INET, SOCK_STREAM, 0)
        if fd < 0 { return -1 }

        var one: Int32 = 1
        Darwin.setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, socklen_t(MemoryLayout<Int32>.size))
        Darwin.setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &one, socklen_t(MemoryLayout<Int32>.size))

        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = port.bigEndian
        if let ip = ip {
            inet_pton(AF_INET, ip, &addr.sin_addr)
        } else {
            addr.sin_addr.s_addr = INADDR_ANY.bigEndian
        }

        let bindRc = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        if bindRc < 0 || Darwin.listen(fd, 32) < 0 {
            Darwin.close(fd)
            return -1
        }
        return fd
    }

    private func configureClientSocket(_ fd: Int32) {
        var one: Int32 = 1
        Darwin.setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, socklen_t(MemoryLayout<Int32>.size))
        Darwin.setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &one, socklen_t(MemoryLayout<Int32>.size))
    }

    private func runMuxListener() {
        let lfd = makeTcpListener(ip: nil, port: muxPort)
        guard lfd >= 0 else { return }
        lock.lock()
        muxListenFd = lfd
        lock.unlock()

        while isRunning() {
            let cfd = Darwin.accept(lfd, nil, nil)
            if cfd < 0 { break }
            configureClientSocket(cfd)

            lock.lock()
            let prev = muxClientFd
            muxClientFd = cfd
            lock.unlock()
            if prev >= 0 {
                Darwin.shutdown(prev, SHUT_RDWR)
                Darwin.close(prev)
            }

            onStateChange(true)
            readMuxLoop(fd: cfd)

            lock.lock()
            let wasCurrent = (muxClientFd == cfd)
            if wasCurrent {
                muxClientFd = -1
            }
            let openStreams = wasCurrent ? Array(streams.values) : []
            if wasCurrent {
                streams.removeAll()
            }
            lock.unlock()

            Darwin.close(cfd)
            for sfd in openStreams {
                Darwin.shutdown(sfd, SHUT_RDWR)
                Darwin.close(sfd)
            }
            if wasCurrent {
                onStateChange(false)
            }
        }
    }

    private func runLocalListener() {
        let lfd = makeTcpListener(ip: "127.0.0.1", port: localPort)
        guard lfd >= 0 else { return }
        lock.lock()
        localListenFd = lfd
        lock.unlock()

        while isRunning() {
            let cfd = Darwin.accept(lfd, nil, nil)
            if cfd < 0 { break }
            configureClientSocket(cfd)

            guard isConnected else {
                Darwin.close(cfd)
                continue
            }
            let sid = allocStreamId(fd: cfd)
            if !sendFrame(type: typeOpen, streamId: sid, payload: [], count: 0) {
                closeStream(sid: sid, sendClose: false)
                continue
            }
            DispatchQueue.global(qos: .userInitiated).async { [weak self] in
                self?.pumpLocalToMux(sid: sid, fd: cfd)
            }
        }
    }

    private func readMuxLoop(fd: Int32) {
        var rxBuf = [UInt8]()
        rxBuf.reserveCapacity(32768)
        var tmp = [UInt8](repeating: 0, count: 16384)

        while isRunning() {
            let n = tmp.withUnsafeMutableBytes {
                Darwin.recv(fd, $0.baseAddress, tmp.count, 0)
            }
            if n <= 0 { break }
            rxBuf.append(contentsOf: tmp[0..<n])

            var offset = 0
            while rxBuf.count - offset >= hdrLen {
                if rxBuf[offset] != magic0 || rxBuf[offset + 1] != magic1 {
                    offset += 1
                    continue
                }
                let type = rxBuf[offset + 2]
                let sid = (UInt16(rxBuf[offset + 4]) << 8) | UInt16(rxBuf[offset + 5])
                let plen = (Int(rxBuf[offset + 6]) << 8) | Int(rxBuf[offset + 7])
                if plen > maxPayload {
                    offset += 2
                    continue
                }
                let total = hdrLen + plen
                if rxBuf.count - offset < total { break }

                let pStart = offset + hdrLen
                let pEnd = pStart + plen
                switch type {
                case typeData:
                    forwardToLocal(sid: sid, data: rxBuf, start: pStart, count: plen)
                case typeClose:
                    closeStream(sid: sid, sendClose: false)
                case typePing:
                    _ = sendFrame(type: typePong, streamId: 0, payload: [], count: 0)
                default:
                    break
                }
                offset = pEnd
            }
            if offset > 0 {
                rxBuf.removeFirst(offset)
            }
        }
    }

    private func forwardToLocal(sid: UInt16, data: [UInt8], start: Int, count: Int) {
        guard count > 0 else { return }
        lock.lock()
        let sfd = streams[sid] ?? -1
        lock.unlock()
        guard sfd >= 0 else { return }

        var sent = 0
        let ok = data.withUnsafeBytes { raw -> Bool in
            guard let base = raw.baseAddress else { return false }
            while sent < count {
                let n = Darwin.send(sfd, base.advanced(by: start + sent), count - sent, 0)
                if n <= 0 { return false }
                sent += n
            }
            return true
        }
        if !ok {
            closeStream(sid: sid, sendClose: true)
        }
    }

    private func pumpLocalToMux(sid: UInt16, fd: Int32) {
        var buf = [UInt8](repeating: 0, count: maxPayload)
        while isRunning() && isConnected {
            let n = buf.withUnsafeMutableBytes {
                Darwin.recv(fd, $0.baseAddress, buf.count, 0)
            }
            if n <= 0 { break }
            if !sendFrame(type: typeData, streamId: sid, payload: buf, count: n) {
                break
            }
        }
        closeStream(sid: sid, sendClose: true)
    }

    private func sendFrame(type: UInt8, streamId: UInt16, payload: [UInt8], count: Int) -> Bool {
        lock.lock()
        let fd = muxClientFd
        lock.unlock()
        guard fd >= 0 else { return false }

        var frame = [UInt8](repeating: 0, count: hdrLen + count)
        frame[0] = magic0
        frame[1] = magic1
        frame[2] = type
        frame[3] = 0
        frame[4] = UInt8((streamId >> 8) & 0xFF)
        frame[5] = UInt8(streamId & 0xFF)
        frame[6] = UInt8((count >> 8) & 0xFF)
        frame[7] = UInt8(count & 0xFF)
        if count > 0 {
            frame.replaceSubrange(hdrLen..<(hdrLen + count), with: payload[0..<count])
        }

        txLock.lock()
        defer { txLock.unlock() }
        var sent = 0
        return frame.withUnsafeBytes { raw in
            guard let base = raw.baseAddress else { return false }
            while sent < frame.count {
                let n = Darwin.send(fd, base.advanced(by: sent), frame.count - sent, 0)
                if n <= 0 { return false }
                sent += n
            }
            return true
        }
    }

    private func allocStreamId(fd: Int32) -> UInt16 {
        lock.lock()
        defer { lock.unlock() }
        while true {
            let id = nextStreamId
            nextStreamId = nextStreamId &+ 1
            if id == 0 { continue }
            if streams[id] == nil {
                streams[id] = fd
                return id
            }
        }
    }

    private func closeStream(sid: UInt16, sendClose: Bool) {
        lock.lock()
        let sfd = streams.removeValue(forKey: sid) ?? -1
        lock.unlock()
        if sfd >= 0 {
            Darwin.shutdown(sfd, SHUT_RDWR)
            Darwin.close(sfd)
        }
        if sendClose && sfd >= 0 && isConnected {
            _ = sendFrame(type: typeClose, streamId: sid, payload: [], count: 0)
        }
    }

    private func isRunning() -> Bool {
        lock.lock()
        defer { lock.unlock() }
        return running
    }
}
