import { useEffect, useRef, useState } from "react";

import { PlatformComputeApi } from "../compute/platform";
import { ErrorNotice } from "./Common";

// "latest" always resolves to the newest published release of the installer.
export const COMPUTE_DOWNLOAD_URL: string =
  import.meta.env.VITE_ZKD_COMPUTE_DOWNLOAD_URL ||
  "https://github.com/zKdKaidO/End-to-end-RAG/releases/latest/download/ZKD-Compute-Setup.exe";

const POLL_MS = 2000;

interface ComputeSetupProps {
  onConnected: () => void;
  platform?: Pick<PlatformComputeApi, "createPairing" | "confirmPairing" | "listDevices">;
  openUri?: (uri: string) => void;
}

/** Shown while the signed-in account has no computer connected to it. */
export function ComputeSetup({ onConnected, platform, openUri = (uri) => { window.location.href = uri; } }: ComputeSetupProps) {
  const api = useRef(platform ?? new PlatformComputeApi((input, init) => window.fetch(input, init)));
  const attempt = useRef(0);
  const [waiting, setWaiting] = useState(false);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => () => { attempt.current += 1; }, []);

  const connect = async () => {
    const current = ++attempt.current;
    setError(null);
    setWaiting(true);
    try {
      const pairing = await api.current.createPairing();
      if (current !== attempt.current) return;
      openUri(`zkd-compute://pair?request_id=${encodeURIComponent(pairing.pairing_request_id)}&token=${encodeURIComponent(pairing.pairing_token)}`);
      const deadline = Date.parse(pairing.expires_at);
      while (Date.now() < deadline) {
        await new Promise((resolve) => window.setTimeout(resolve, POLL_MS));
        if (current !== attempt.current) return;
        // A network blip while waiting must not end the attempt.
        const devices = await api.current.listDevices().catch(() => []);
        if (current !== attempt.current) return;
        if (devices.some((device) => device.state !== "REVOKED")) {
          await api.current.confirmPairing(pairing.pairing_request_id, pairing.confirmation_code).catch(() => undefined);
          if (current === attempt.current) onConnected();
          return;
        }
      }
      throw new Error("This computer did not connect in time. Check that ZKD Compute is installed, then try again.");
    } catch (value) {
      if (current !== attempt.current) return;
      setError(value);
      setWaiting(false);
    }
  };

  return <section className="zkd-compute-offline zkd-compute-setup" aria-label="Set up ZKD Compute">
    <div>
      <strong>Run ZKD on your own computer</strong>
      <p>Qwen answers on your GPU, so there are no API tokens to pay for, and your documents stay on this computer.</p>
      <ol>
        <li>
          <span>Download and install ZKD Compute. It also sets up the models, about 8 GB.</span>
          <a className="primary" href={COMPUTE_DOWNLOAD_URL}>Download for Windows</a>
        </li>
        <li>
          <span>Connect the computer to your account.</span>
          <button type="button" disabled={waiting} onClick={() => void connect()}>{waiting ? "Waiting for this computer..." : "Connect this computer"}</button>
          {waiting ? <small>Choose Open when the browser asks, then Yes in ZKD Compute. <button type="button" className="zkd-link-button" onClick={() => { attempt.current += 1; setWaiting(false); }}>Cancel</button></small> : null}
        </li>
      </ol>
      {error ? <ErrorNotice error={error} title="Could not connect" /> : null}
      <p className="zkd-compute-requirements">Windows 10 or 11 (64-bit) and 10 GB of free disk space. An NVIDIA GPU with 8 GB of memory or more is recommended. If Windows shows a SmartScreen notice, that is because the installer is not code-signed yet.</p>
    </div>
  </section>;
}
