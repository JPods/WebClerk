/**
 * CycleCountMobile — phone-sized cycle count page: scan an item, count it.
 * Each scanned item opens its own Cycle Count panel, one count per layer (Bill, 2026-12-28, Q790:
 * "Each layer"), so there is one count screen and one way it is saved.
 * Standalone page at /cycle-count — no login sidebar, no desktop chrome.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import "@/pages/admin/DataBrowser.css";
import { itemsWithCode } from "@/api/itemByCode";
import CollapsiblePanel from "@/apps/common/components/CollapsiblePanel";
import CycleCountPanel from "../components/CycleCountPanel";

interface CountItem {
  id: number;
  ida: string;
  name: string;
}

export default function CycleCountMobile() {
  const [items, setItems] = useState<CountItem[]>([]);
  const [scanInput, setScanInput] = useState("");
  const [, setScanning] = useState(false);
  const [message, setMessage] = useState("");
  const [cameraActive, setCameraActive] = useState(false);
  const videoRef = useRef<HTMLVideoElement>(null);
  const scanRef = useRef<HTMLInputElement>(null);

  // Focus scan input on mount
  useEffect(() => {
    scanRef.current?.focus();
  }, []);

  // Look up item by scan (ida, barcode, or QR code content)
  const lookupItem = useCallback(async (code: string) => {
    if (!code.trim()) return;
    setScanning(true);
    setMessage("");

    try {
      // The item that carries this code, never the first of a keyword search: a count lands on it.
      const carrying = await itemsWithCode(code);
      if (carrying.length !== 1) {
        setMessage(carrying.length
          ? `${carrying.length} items carry ${code.trim()}: ${carrying.map((i) => i.ida || i.id).join(", ")}. Type the item number of the one you are counting.`
          : `No item has the code ${code.trim()}. Type its whole item number.`);
        setScanning(false);
        return;
      }

      const item = carrying[0];

      // Already in list?
      if (items.some((i) => i.id === item.id)) {
        setMessage(`Already in count list: ${item.ida || code}`);
        setScanning(false);
        return;
      }
      setItems((prev) => [{ id: item.id, ida: item.ida || code, name: item.name || "" }, ...prev]);
      setMessage(`Added: ${item.ida || code}`);
    } catch (err: any) {
      setMessage(`Error: ${err.message}`);
    }
    setScanning(false);
    setScanInput("");
    scanRef.current?.focus();
  }, [items]);

  // Camera barcode scanning using BarcodeDetector API
  const startCamera = useCallback(async () => {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: "environment" },
      });
      if (videoRef.current) {
        videoRef.current.srcObject = stream;
        videoRef.current.play();
        setCameraActive(true);

        // Use BarcodeDetector if available
        if ("BarcodeDetector" in window) {
          const detector = new (window as any).BarcodeDetector({
            formats: ["qr_code", "ean_13", "ean_8", "code_128", "code_39", "upc_a", "upc_e"],
          });

          const scan = async () => {
            if (!videoRef.current || !cameraActive) return;
            try {
              const barcodes = await detector.detect(videoRef.current);
              if (barcodes.length > 0) {
                const code = barcodes[0].rawValue;
                stopCamera();
                lookupItem(code);
                return;
              }
            } catch { /* no-op */ }
            if (cameraActive) requestAnimationFrame(scan);
          };
          requestAnimationFrame(scan);
        }
      }
    } catch {
      setMessage("Camera not available");
    }
  }, [cameraActive, lookupItem]);

  const stopCamera = useCallback(() => {
    if (videoRef.current?.srcObject) {
      (videoRef.current.srcObject as MediaStream).getTracks().forEach((t) => t.stop());
      videoRef.current.srcObject = null;
    }
    setCameraActive(false);
  }, []);

  return (
    <div
      className="db-root"
      data-theme="dark"
      style={{
        maxWidth: 480,
        margin: "0 auto",
        padding: "12px 8px",
        minHeight: "100vh",
      }}
    >
      {/* Header */}
      <div className="db-flex-between" style={{ marginBottom: 12 }}>
        <h1 style={{ margin: 0, fontSize: 18, fontWeight: 700 }}>Cycle Count</h1>
        <span className="db-text-muted db-font-sm">
          {items.length} item{items.length !== 1 ? "s" : ""}
        </span>
      </div>

      {/* Scan bar */}
      <div style={{ display: "flex", gap: 6, marginBottom: 8 }}>
        <input
          ref={scanRef}
          type="text"
          inputMode="search"
          placeholder="Scan or type item..."
          value={scanInput}
          onChange={(e) => setScanInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              lookupItem(scanInput);
            }
          }}
          className="db-input"
          style={{ flex: 1, padding: "10px 12px", borderRadius: 8, fontSize: 16 }}
        />
        <button
          onClick={() => (cameraActive ? stopCamera() : startCamera())}
          className={cameraActive ? "db-btn db-btn--danger" : "db-btn db-btn--primary"}
          style={{ padding: "10px 14px", borderRadius: 8, fontSize: 18 }}
          title={cameraActive ? "Stop camera" : "Scan barcode"}
        >
          {cameraActive ? "X" : "\u{1F4F7}"}
        </button>
      </div>

      {/* Camera preview */}
      {cameraActive && (
        <div style={{ marginBottom: 8, borderRadius: 8, overflow: "hidden", background: "#000" }}>
          <video
            ref={videoRef}
            style={{ width: "100%", maxHeight: 200, objectFit: "cover" }}
            playsInline
            muted
          />
        </div>
      )}

      {/* Message */}
      {message && (
        <div
          style={{
            padding: "6px 10px",
            marginBottom: 8,
            borderRadius: 6,
            fontSize: 12,
            background: message.startsWith("Error") ? "#7f1d1d" : "#14532d",
            color: message.startsWith("Error") ? "#fca5a5" : "#86efac",
          }}
        >
          {message}
        </div>
      )}

      {/* One panel per item: a count for each of its layers, saved from the panel */}
      <div className="flex flex-col gap-2">
        {items.map((item) => (
          <CollapsiblePanel key={item.id} label={[item.ida, item.name].filter(Boolean).join(" ")}>
            <CycleCountPanel itemId={item.id} />
          </CollapsiblePanel>
        ))}
      </div>

      {items.length === 0 && (
        <div className="db-text-dim" style={{ textAlign: "center", padding: 40, fontSize: 14 }}>
          Scan an item barcode or type an item number to start counting.
        </div>
      )}
    </div>
  );
}
