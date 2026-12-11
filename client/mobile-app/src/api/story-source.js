import { getApiBase, get, post, apiFetch, handle } from "./core.js"

export async function getStorySource(projectId) {
  return get(`${getApiBase()}/story-source/${encodeURIComponent(String(projectId || "").trim())}`)
}

export async function saveStorySource(projectId, payload = {}) {
  return post(`${getApiBase()}/story-source/${encodeURIComponent(String(projectId || "").trim())}`, payload)
}

export async function lockStorySource(projectId, approved = false) {
  const suffix = approved ? "?approved=true" : ""
  return post(`${getApiBase()}/story-source/${encodeURIComponent(String(projectId || "").trim())}/lock${suffix}`, {})
}

export async function getStorySourceGate(projectId) {
  return get(`${getApiBase()}/story-source/${encodeURIComponent(String(projectId || "").trim())}/gate`)
}

export async function previewStorySource(projectId, file) {
  if (!file) throw new Error("Seleciona primeiro o ficheiro original.")
  const form = new FormData()
  form.append("file", file)
  const url = `${getApiBase()}/story-source/${encodeURIComponent(String(projectId || "").trim())}/preview`
  return handle(apiFetch(url, { method: "POST", body: form }))
}

export async function importStorySource(projectId, { file, language = "pt-PT", originType = "baribudos_cross_conversation", sourcePlatform = "ChatGPT", rightsBasis = "", notes = "" } = {}) {
  if (!file) throw new Error("Seleciona primeiro o ficheiro original.")
  const form = new FormData()
  form.append("file", file)
  form.append("language", language)
  form.append("origin_type", originType)
  form.append("source_platform", sourcePlatform)
  form.append("rights_basis", rightsBasis)
  form.append("notes", notes)
  const url = `${getApiBase()}/story-source/${encodeURIComponent(String(projectId || "").trim())}/import`
  return handle(apiFetch(url, { method: "POST", body: form }))
}

export async function getStoryRevisionDiff(projectId, language = "pt-PT") {
  return get(`${getApiBase()}/story-source/${encodeURIComponent(String(projectId || "").trim())}/revision-diff?language=${encodeURIComponent(language)}`)
}
