import test from "node:test"
import assert from "node:assert/strict"
import { safeExternalMediaUrl } from "../src/utils/media.js"

test("accepts HTTPS external media URLs and normalizes them", () => {
  assert.equal(
    safeExternalMediaUrl("https://cdn.example.com/media/cover.png"),
    "https://cdn.example.com/media/cover.png",
  )
})

test("rejects insecure, malformed, credentialed and local URLs", () => {
  for (const value of [
    "http://cdn.example.com/cover.png",
    "javascript:alert(1)",
    "data:image/png;base64,abc",
    "https://user:password@example.com/file",
    "https://localhost/file",
    "https://localhost./file",
    "https://127.0.0.1./file",
    "https://dev.local/file",
    "https://127.0.0.1/file",
    "https://10.1.2.3/file",
    "https://192.168.1.2/file",
    "https://172.20.1.2/file",
    "https://169.254.1.1/file",
    "https://100.64.0.1/file",
    "https://198.18.0.1/file",
    "https://203.0.113.10/file",
    "https://[::1]/file",
    "https://[2001:db8::1]/file",
    "https://service.internal/file",
    "not-a-url",
    "",
  ]) {
    assert.equal(safeExternalMediaUrl(value), "", `URL should be blocked: ${value}`)
  }
})
