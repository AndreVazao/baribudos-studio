export function safeExternalMediaUrl(input) {
  const value = String(input || "").trim()
  if (!value) return ""

  let parsed
  try {
    parsed = new URL(value)
  } catch {
    return ""
  }

  if (parsed.protocol !== "https:" || !parsed.hostname || parsed.username || parsed.password) {
    return ""
  }

  const host = parsed.hostname.toLowerCase().replace(/^\[|\]$/g, "")
  if (
    host === "localhost" ||
    host.endsWith(".localhost") ||
    host.endsWith(".local") ||
    host.endsWith(".internal") ||
    host === "0.0.0.0" ||
    host === "::" ||
    host === "::1" ||
    /^127\./.test(host) ||
    /^10\./.test(host) ||
    /^192\.168\./.test(host) ||
    /^169\.254\./.test(host) ||
    /^172\.(1[6-9]|2\d|3[01])\./.test(host) ||
    /^fc[0-9a-f]{2}:/i.test(host) ||
    /^fe80:/i.test(host)
  ) {
    return ""
  }

  return parsed.toString()
}

export function normalizeMediaUrl(input) {
  const value = String(input || "").trim()
  if (!value) return ""

  if (value.startsWith("http://") || value.startsWith("https://")) {
    return value
  }

  const normalized = value.replace(/\\/g, "/")
  const lower = normalized.toLowerCase()
  if (lower.includes("/storage/") || lower.startsWith("storage/")) {
    return ""
  }

  const publicIndex = lower.lastIndexOf("/public/")
  if (publicIndex >= 0) return normalized.slice(publicIndex)
  if (lower.startsWith("public/")) return `/${normalized}`
  if (lower.startsWith("/public/")) return normalized

  return normalized
}
