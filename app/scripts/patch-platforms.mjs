import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const appDir = resolve(here, "..");
const target = process.argv[2];

function patchAndroid() {
  const resXmlDir = resolve(appDir, "android", "app", "src", "main", "res", "xml");
  const filterPath = resolve(resXmlDir, "accessory_filter.xml");
  mkdirSync(resXmlDir, { recursive: true });
  writeFileSync(
    filterPath,
    `<?xml version="1.0" encoding="utf-8"?>
<resources>
    <usb-accessory manufacturer="NoFaith" model="FaithMini" version="1.0" />
</resources>
`,
    "utf8"
  );

  const manifestPath = resolve(appDir, "android", "app", "src", "main", "AndroidManifest.xml");
  if (!existsSync(manifestPath)) {
    throw new Error(`AndroidManifest.xml not found at ${manifestPath}`);
  }
  let xml = readFileSync(manifestPath, "utf8");

  if (!xml.includes('android:usesCleartextTraffic="true"')) {
    xml = xml.replace("<application", '<application\n        android:usesCleartextTraffic="true"');
  }

  if (!xml.includes("android.hardware.usb.accessory")) {
    xml = xml.replace(
      "</manifest>",
      `    <uses-feature android:name="android.hardware.usb.accessory" android:required="false" />\n</manifest>`
    );
  }

  if (!xml.includes("USB_ACCESSORY_ATTACHED")) {
    const intentBlock = `
            <intent-filter>
                <action android:name="android.hardware.usb.action.USB_ACCESSORY_ATTACHED" />
            </intent-filter>
            <meta-data
                android:name="android.hardware.usb.action.USB_ACCESSORY_ATTACHED"
                android:resource="@xml/accessory_filter" />`;
    xml = xml.replace("</activity>", `${intentBlock}\n        </activity>`);
  }

  writeFileSync(manifestPath, xml, "utf8");
  console.log(`Patched Android manifest and wrote ${filterPath}`);
}

function patchIos() {
  const plistPath = resolve(appDir, "ios", "App", "App", "Info.plist");
  if (!existsSync(plistPath)) {
    throw new Error(`Info.plist not found at ${plistPath}`);
  }
  let plist = readFileSync(plistPath, "utf8");

  const additions = [];
  if (!plist.includes("NSPhotoLibraryAddUsageDescription")) {
    additions.push(`
\t<key>NSPhotoLibraryAddUsageDescription</key>
\t<string>Save drone snapshots, recorded MP4 clips, and microSD downloads to your Photos library.</string>`);
  }
  if (!plist.includes("NSLocalNetworkUsageDescription")) {
    additions.push(`
\t<key>NSLocalNetworkUsageDescription</key>
\t<string>Connect directly to the Faith Mini Remote Controller over USB or local Ethernet.</string>`);
  }
  if (!plist.includes("NSAppTransportSecurity")) {
    additions.push(`
\t<key>NSAppTransportSecurity</key>
\t<dict>
\t\t<key>NSAllowsLocalNetworking</key>
\t\t<true/>
\t\t<key>NSAllowsArbitraryLoads</key>
\t\t<true/>
\t</dict>`);
  }

  if (additions.length > 0) {
    const idx = plist.lastIndexOf("</dict>");
    if (idx < 0) throw new Error("Could not find closing </dict> in Info.plist");
    plist = plist.slice(0, idx) + additions.join("") + "\n" + plist.slice(idx);
    writeFileSync(plistPath, plist, "utf8");
  }
  console.log(`Patched iOS Info.plist at ${plistPath}`);

  const appDelegatePath = resolve(appDir, "ios", "App", "App", "AppDelegate.swift");
  if (existsSync(appDelegatePath)) {
    let swift = readFileSync(appDelegatePath, "utf8");
    if (!swift.includes("supportedInterfaceOrientationsFor")) {
      const idx = swift.lastIndexOf("}");
      if (idx < 0) throw new Error("Could not find closing } in AppDelegate.swift");
      const snippet = `
    func application(_ application: UIApplication, supportedInterfaceOrientationsFor window: UIWindow?) -> UIInterfaceOrientationMask {
        return UserDefaults.standard.bool(forKey: "faith_flight_landscape") ? .landscape : .all
    }
`;
      swift = swift.slice(0, idx) + snippet + swift.slice(idx);
      writeFileSync(appDelegatePath, swift, "utf8");
      console.log(`Patched iOS AppDelegate.swift at ${appDelegatePath}`);
    }
  }
}

if (target === "android") {
  patchAndroid();
} else if (target === "ios") {
  patchIos();
} else {
  console.error("Usage: node scripts/patch-platforms.mjs <android|ios>");
  process.exit(1);
}
