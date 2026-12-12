import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { COMPUTE_DOWNLOAD_URL, ComputeSetup } from "./ComputeSetup";

const pairing = () => ({ pairing_request_id: "11111111-1111-4111-8111-111111111111", pairing_token: "token_value-1234567890", confirmation_code: "123456", expires_at: new Date(Date.now() + 10_000).toISOString() });
const device = { device_id: "device-1", state: "READY" } as never;

describe("ComputeSetup", () => {
  beforeEach(() => { vi.useFakeTimers(); });
  afterEach(() => { vi.useRealTimers(); });

  it("links the download button to a real installer", () => {
    render(<ComputeSetup onConnected={vi.fn()} />);
    const link = screen.getByRole("link", { name: "Download for Windows" });
    expect(link.getAttribute("href")).toBe(COMPUTE_DOWNLOAD_URL);
    expect(COMPUTE_DOWNLOAD_URL).toMatch(/^https:\/\/.+\.exe$/);
  });

  it("opens the app with the pairing request and continues once the computer appears", async () => {
    const platform = { createPairing: vi.fn().mockResolvedValue(pairing()), confirmPairing: vi.fn().mockResolvedValue(undefined), listDevices: vi.fn().mockResolvedValueOnce([]).mockRejectedValueOnce(new Error("offline")).mockResolvedValue([device]) };
    const onConnected = vi.fn(), openUri = vi.fn();
    render(<ComputeSetup onConnected={onConnected} platform={platform} openUri={openUri} />);
    fireEvent.click(screen.getByRole("button", { name: "Connect this computer" }));
    await act(async () => { await vi.advanceTimersByTimeAsync(4100); });
    expect(openUri).toHaveBeenCalledWith("zkd-compute://pair?request_id=11111111-1111-4111-8111-111111111111&token=token_value-1234567890");
    expect(onConnected).not.toHaveBeenCalled();
    await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
    expect(platform.confirmPairing).toHaveBeenCalledWith("11111111-1111-4111-8111-111111111111", "123456");
    expect(onConnected).toHaveBeenCalledTimes(1);
  });

  it("explains a timeout and allows another try", async () => {
    const platform = { createPairing: vi.fn().mockResolvedValue(pairing()), confirmPairing: vi.fn(), listDevices: vi.fn().mockResolvedValue([]) };
    render(<ComputeSetup onConnected={vi.fn()} platform={platform} openUri={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Connect this computer" }));
    await act(async () => { await vi.advanceTimersByTimeAsync(13_000); });
    expect(screen.getByRole("alert").textContent).toContain("did not connect in time");
    expect((screen.getByRole("button", { name: "Connect this computer" }) as HTMLButtonElement).disabled).toBe(false);
  });
});
