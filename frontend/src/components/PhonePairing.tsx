import { Check, Copy, RefreshCw, Smartphone } from "lucide-react";
import { useEffect, useState } from "react";
import { apiRequest } from "../api/client";
import type { PhoneStatus } from "../api/types";
import { message, useFrame } from "./camera";

type Props = {
  phone: PhoneStatus;
  refresh: () => void;
  compact?: boolean;
};

export function PhonePairing({ phone, refresh, compact }: Props) {
  const [index, setIndex] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [copied, setCopied] = useState("");
  const chosen = phone.lan_urls[index] ? index : 0;
  const url = phone.lan_urls[chosen];
  const usbPort = phone.usb_url ? new URL(phone.usb_url).port : "8000";
  const qr = useFrame(url ? `/api/phone/qr?index=${chosen}` : null, url || null);

  useEffect(() => {
    if (!copied) return;
    const timer = setTimeout(() => setCopied(""), 2000);
    return () => clearTimeout(timer);
  }, [copied]);

  async function rotate() {
    if (!window.confirm("Invalidate all current phone links and generate a new pairing code?")) return;
    setError("");
    setBusy(true);
    try {
      await apiRequest("/api/phone/rotate-key", { method: "POST" });
      refresh();
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }

  function copy(value: string) {
    return (
      <button type="button" className="am-btn" onClick={async () => {
        setError("");
        try {
          await navigator.clipboard.writeText(value);
          setCopied(value);
        } catch {
          setError("Clipboard unavailable. Select the link under Manual pairing and copy it.");
        }
      }}>
        {copied === value ? <Check size={15} /> : <Copy size={15} />}
        {copied === value ? "Copied" : "Copy link"}
      </button>
    );
  }

  return (
    <div className="am-pair">
      {url && qr ? <img width={170} height={170} src={qr} alt="Scan to connect the phone camera" /> : null}
      <div className="am-stack">
        <div className="am-wrap">
          <Smartphone size={18} />
          <strong>{phone.connected ? "Phone connected" : "Connect your phone"}</strong>
          {url && phone.lan_urls.length > 1 && (
            <select aria-label="Laptop network address" value={chosen} onChange={(e) => setIndex(Number(e.target.value))}>
              {phone.lan_urls.map((address, i) => <option key={address} value={i}>{new URL(address).host}</option>)}
            </select>
          )}
        </div>
        {url ? (
          <>
            <p>Use the same Wi-Fi or hotspot. {qr ? "Scan the code" : "Open the pairing link"} on your phone and verify <b>{new URL(url).host}</b>.</p>
            <p>Allow the camera, tap <b>Start Camera</b> and keep the phone steady in landscape. Keep the screen awake.</p>
            {qr === null && <p role="alert">QR unavailable. Copy the link instead.</p>}
          </>
        ) : (
          <p role="status">No Wi-Fi pairing link available. Check the laptop’s network and local HTTPS service, or use USB below.</p>
        )}
        <div className="am-wrap">
          {url && copy(url)}
          {!compact && <button type="button" className="am-btn" disabled={busy || phone.running} onClick={() => void rotate()}>
            <RefreshCw size={14} />New pairing code
          </button>}
        </div>
        <details>
          <summary>Manual pairing and USB</summary>
          {url && <label>Private pairing link<input readOnly value={url} onFocus={(e) => e.target.select()} /></label>}
          <p>For Android USB debugging, run <code>adb reverse tcp:{usbPort} tcp:{usbPort}</code> and open this address on the phone.</p>
          <label>USB link<input readOnly value={phone.usb_url} onFocus={(e) => e.target.select()} /></label>
          {copy(phone.usb_url)}
        </details>
        {error && <div className="am-warning" role="alert">{error}</div>}
      </div>
    </div>
  );
}
