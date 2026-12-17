import { getApiBase, handle, apiFetch, post } from "./core.js"

function segment(value) {
  return encodeURIComponent(String(value || "").trim())
}

export async function grantSeriesVoiceConsent(projectId, language, payload = {}) {
  return post(
    `${getApiBase()}/videos/series-audio/${segment(projectId)}/${segment(language)}/consent`,
    payload
  )
}

export async function revokeSeriesVoiceConsent(projectId, language, consentRecordId, reason) {
  return post(
    `${getApiBase()}/videos/series-audio/${segment(projectId)}/${segment(language)}/consent/${segment(consentRecordId)}/revoke`,
    { reason }
  )
}

export async function uploadSeriesSceneAudio(projectId, language, sceneId, file, voiceIdentityId, consentRecordId) {
  const query = new URLSearchParams({
    voice_identity_id: String(voiceIdentityId || "").trim(),
    consent_record_id: String(consentRecordId || "").trim(),
  })
  const form = new FormData()
  form.append("file", file)
  return handle(apiFetch(
    `${getApiBase()}/videos/series-audio/${segment(projectId)}/${segment(language)}/${segment(sceneId)}/upload?${query.toString()}`,
    { method: "POST", body: form }
  ))
}

export async function approveSeriesSceneAudio(projectId, language, sceneId, artifactId) {
  return post(
    `${getApiBase()}/videos/series-audio/${segment(projectId)}/${segment(language)}/${segment(sceneId)}/approve`,
    { artifact_id: artifactId }
  )
}

export async function revokeSeriesSceneAudio(projectId, language, sceneId, artifactId, reason) {
  return post(
    `${getApiBase()}/videos/series-audio/${segment(projectId)}/${segment(language)}/${segment(sceneId)}/revoke`,
    { artifact_id: artifactId, reason }
  )
}

export async function exportMiniseriesVideo(projectId, language) {
  return post(
    `${getApiBase()}/videos/export/${segment(projectId)}`,
    { language }
  )
}
