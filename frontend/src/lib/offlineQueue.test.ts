import { afterEach, describe, expect, it, vi } from "vitest";
import { getQueuedReportCount } from "./offlineQueue";

describe("offlineQueue (jsdom has no indexedDB)", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("getQueuedReportCount returns 0 when indexedDB is unavailable", async () => {
    // jsdom does not implement IndexedDB.
    expect(typeof indexedDB).toBe("undefined");
    await expect(getQueuedReportCount()).resolves.toBe(0);
  });
});
