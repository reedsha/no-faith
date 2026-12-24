import type { PluginListenerHandle } from "@capacitor/core";

export interface TunnelStatus {
  connected: boolean;
  transport: "none" | "aoa" | "usbmux";
  localPort: number;
}

export interface SaveMediaOptions {
  dataBase64: string;
  filename: string;
  mimeType: string;
}

export interface FaithUsbTunnelPlugin {
  getStatus(): Promise<TunnelStatus>;
  reconnect(): Promise<{ ok: boolean }>;
  saveMedia(options: SaveMediaOptions): Promise<{ ok: boolean; location: string }>;
  setFlightMode(options: { enabled: boolean }): Promise<{ ok: boolean; landscape: boolean }>;
  addListener(
    eventName: "tunnelState",
    listenerFunc: (state: TunnelStatus) => void
  ): Promise<PluginListenerHandle>;
}

export declare const FaithUsbTunnel: FaithUsbTunnelPlugin;
