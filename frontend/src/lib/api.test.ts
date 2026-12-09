import { afterEach, describe, expect, it, vi } from "vitest";
import { uploadAssetUrl, api } from "./api";

const originalFetch = globalThis.fetch;

describe("uploadAssetUrl", () => {
  it("returns null for null / undefined / empty", () => {
    expect(uploadAssetUrl(null)).toBeNull();
    expect(uploadAssetUrl(undefined)).toBeNull();
    expect(uploadAssetUrl("")).toBeNull();
  });

  it("returns absolute URLs unchanged", () => {
    expect(uploadAssetUrl("https://cdn.example.com/x.jpg")).toBe(
      "https://cdn.example.com/x.jpg",
    );
  });

  it("prepends BASE_URL to relative paths", () => {
    expect(uploadAssetUrl("/uploads/abc.jpg")).toBe(
      "http://localhost:8000/uploads/abc.jpg",
    );
    expect(uploadAssetUrl("uploads/abc.jpg")).toBe(
      "http://localhost:8000/uploads/abc.jpg",
    );
  });
});

describe("api.request", () => {
  afterEach(() => {
    globalThis.fetch = originalFetch;
    vi.restoreAllMocks();
  });

  it("throws the server detail on a non-ok response", async () => {
    (globalThis.fetch as any) = vi.fn().mockResolvedValueOnce({
      ok: false,
      status: 400,
      json: async () => ({ detail: "bad request" }),
    });
    await expect(api.health()).rejects.toThrow("bad request");
  });

  it("returns parsed JSON on an ok response", async () => {
    (globalThis.fetch as any) = vi.fn().mockResolvedValueOnce({
      ok: true,
      json: async () => ({ status: "ok" }),
    });
    const res = await api.health();
    expect(res).toEqual({ status: "ok" });
  });
});
