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
    host.includes(":") ||
    /^127\./.test(host) ||
    /^10\./.test(host) ||
    /^192\.168\./.test(host) ||
    /^169\\.254\\./.test(host) ||
    /^100\\.(6[4-9]|[7-9]\\d|1[01]\\d|12[0-7])\\./.test(host) ||
    /^198\\.(18|19)\\./.test(host) ||
    /^192\\.0\\.0\\./.test(host) ||
    /^192\\.0\\.2\\./.test(host) ||
    /^198\\.51\\.100\\./.test(host) ||
    /^203\\.0\\.113\\./.test(host) ||
    /^240\\./.test(host) ||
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
