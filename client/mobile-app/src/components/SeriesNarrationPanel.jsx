import { useMemo, useState } from "react"
import {
  grantSeriesVoiceConsent,
  revokeSeriesVoiceConsent,
  uploadSeriesSceneAudio,
  approveSeriesSceneAudio,
  revokeSeriesSceneAudio,
  exportMiniseriesVideo,
} from "../api.js"

const cardStyle = {
  border: "1px solid #dbe3dc",
  borderRadius: 12,
  padding: 12,
  display: "grid",
  gap: 10,
  background: "rgba(248,250,248,0.9)",
}

const fieldStyle = {
  width: "100%",
  boxSizing: "border-box",
  padding: 9,
  border: "1px solid #cbd5e1",
  borderRadius: 8,
}

function messageOf(error) {
  const detail = error?.message || "A operação não foi concluída."
  return typeof detail === "string" ? detail : JSON.stringify(detail)
}

export default function SeriesNarrationPanel({ projectId, language, videoData }) {
  const scenes = useMemo(
    () => Array.isArray(videoData?.scenes) ? videoData.scenes : [],
    [videoData?.scenes],
  )
  const [sceneId, setSceneId] = useState(scenes[0]?.scene_id || "")
  const [voiceIdentityId, setVoiceIdentityId] = useState("")
  const [consentReference, setConsentReference] = useState("")
  const [consentRecordId, setConsentRecordId] = useState("")
  const [artifactId, setArtifactId] = useState("")
  const [file, setFile] = useState(null)
  const [reason, setReason] = useState("")
  const [busy, setBusy] = useState("")
  const [notice, setNotice] = useState("")
  const [latestPackage, setLatestPackage] = useState(null)
  const currentScenes = Array.isArray(latestPackage?.scenes) && latestPackage.scenes.length
    ? latestPackage.scenes
    : scenes

  const selectedScene = currentScenes.find((scene) => scene.scene_id === sceneId) || currentScenes[0] || null

  async function runAction(action, operation, successMessage) {
    setBusy(action)
    setNotice("")
    try {
      const result = await operation()
      setNotice(successMessage)
      return result
    } catch (error) {
      setNotice(messageOf(error))
      return null
    } finally {
      setBusy("")
    }
  }

  async function handleGrantConsent() {
    const result = await runAction(
      "consent",
      () => grantSeriesVoiceConsent(projectId, language, {
        voice_identity_id: voiceIdentityId,
        consent_reference: consentReference,
      }),
      "Referência de consentimento registada.",
    )
    if (result?.consent?.consent_record_id) {
      setConsentRecordId(result.consent.consent_record_id)
    }
  }

  async function handleUpload() {
    if (!selectedScene || !file || !consentRecordId || !voiceIdentityId) {
      setNotice("Seleciona uma cena, um áudio, uma identidade vocal e um consentimento ativo.")
      return
    }
    const result = await runAction(
      "upload",
      () => uploadSeriesSceneAudio(projectId, language, selectedScene.scene_id, file, voiceIdentityId, consentRecordId),
      "Áudio validado e registado. Continua pendente de aprovação editorial.",
    )
    if (result?.artifact?.artifact_id) setArtifactId(result.artifact.artifact_id)
  }

  async function handleApprove() {
    if (!selectedScene || !artifactId) {
      setNotice("É necessário um artifact ID carregado para esta cena.")
      return
    }
    await runAction(
      "approve",
      () => approveSeriesSceneAudio(projectId, language, selectedScene.scene_id, artifactId),
      "Aprovação editorial registada. A aprovação tem de ser feita por uma pessoa diferente de quem carregou o áudio.",
    )
  }

  async function handleRevokeAudio() {
    if (!selectedScene || !artifactId || !reason.trim()) {
      setNotice("Indica o artifact ID e a razão da revogação.")
      return
    }
    await runAction(
      "revoke-audio",
      () => revokeSeriesSceneAudio(projectId, language, selectedScene.scene_id, artifactId, reason),
      "Aprovação do áudio revogada.",
    )
  }

  async function handleRevokeConsent() {
    if (!consentRecordId || !reason.trim()) {
      setNotice("Indica o consent record ID e a razão da revogação.")
      return
    }
    await runAction(
      "revoke-consent",
      () => revokeSeriesVoiceConsent(projectId, language, consentRecordId, reason),
      "Consentimento vocal revogado. Os áudios associados deixam de ser elegíveis.",
    )
  }

  async function handleBuildPackage() {
    const result = await runAction(
      "package",
      () => exportMiniseriesVideo(projectId, language),
      "Pacote da minissérie atualizado.",
    )
    if (result?.result) setLatestPackage(result.result)
  }

  if (!currentScenes.length) return null

  const currentPackage = latestPackage || videoData
  const narrationStatus = currentPackage?.narration_status || "silent_animatic"

  return (
    <section style={cardStyle} aria-label="Narração aprovada por cena">
      <div>
        <strong>Narração da minissérie — {language}</strong>
        <div style={{ fontSize: 12, color: "#475569", marginTop: 4 }}>
          O resultado permanece sempre um animatic. A narração aprovada não transforma o vídeo num episódio final.
        </div>
      </div>

      <div style={{ display: "grid", gap: 5 }}>
        <label htmlFor={`series-scene-${projectId}-${language}`}>Cena / página</label>
        <select
          id={`series-scene-${projectId}-${language}`}
          value={sceneId || selectedScene?.scene_id || ""}
          onChange={(event) => {
            setSceneId(event.target.value)
            setArtifactId("")
            setFile(null)
          }}
          style={fieldStyle}
        >
          {currentScenes.map((scene) => (
            <option key={scene.scene_id} value={scene.scene_id}>
              Cena {scene.scene_number} — Página {scene.source_page_number}
            </option>
          ))}
        </select>
        {selectedScene ? (
          <div style={{ fontSize: 13, color: "#334155" }}>
            <div><strong>Texto de narração:</strong> {selectedScene.narration_text}</div>
            <div><strong>Ilustração:</strong> {selectedScene.illustration_frame_id}</div>
            <div><strong>Estado atual:</strong> {selectedScene.audio_status || "não aprovado"}</div>
          </div>
        ) : null}
      </div>

      <div style={{ display: "grid", gap: 6 }}>
        <strong>1. Registar consentimento vocal</strong>
        <label htmlFor={`voice-id-${projectId}-${language}`}>Identidade vocal</label>
        <input id={`voice-id-${projectId}-${language}`} value={voiceIdentityId} onChange={(event) => setVoiceIdentityId(event.target.value)} style={fieldStyle} />
        <label htmlFor={`consent-ref-${projectId}-${language}`}>Referência do documento de consentimento</label>
        <input id={`consent-ref-${projectId}-${language}`} value={consentReference} onChange={(event) => setConsentReference(event.target.value)} style={fieldStyle} />
        <button type="button" onClick={handleGrantConsent} disabled={Boolean(busy) || !voiceIdentityId.trim() || !consentReference.trim()}>
          {busy === "consent" ? "A registar..." : "Registar consentimento"}
        </button>
        {consentRecordId ? <div style={{ fontSize: 12, overflowWrap: "anywhere" }}>Consent record ID: {consentRecordId}</div> : null}
      </div>

      <div style={{ display: "grid", gap: 6 }}>
        <strong>2. Carregar áudio da cena</strong>
        <input
          type="file"
          accept=".wav,.mp3,.m4a,.aac,.ogg,.flac,audio/*"
          onChange={(event) => setFile(event.target.files?.[0] || null)}
        />
        <button type="button" onClick={handleUpload} disabled={Boolean(busy) || !file || !consentRecordId}>
          {busy === "upload" ? "A validar e carregar..." : "Carregar e validar áudio"}
        </button>
        {artifactId ? <div style={{ fontSize: 12, overflowWrap: "anywhere" }}>Artifact ID: {artifactId}</div> : null}
      </div>

      <div style={{ display: "grid", gap: 6 }}>
        <strong>3. Aprovação editorial</strong>
        <div style={{ fontSize: 12, color: "#475569" }}>
          A pessoa que aprova tem de ser diferente da pessoa que carregou o ficheiro.
        </div>
        <button type="button" onClick={handleApprove} disabled={Boolean(busy) || !artifactId}>
          {busy === "approve" ? "A aprovar..." : "Aprovar áudio desta cena"}
        </button>
      </div>

      <div style={{ display: "grid", gap: 6 }}>
        <strong>4. Revogação</strong>
        <label htmlFor={`revoke-reason-${projectId}-${language}`}>Razão</label>
        <input id={`revoke-reason-${projectId}-${language}`} value={reason} onChange={(event) => setReason(event.target.value)} style={fieldStyle} />
        <button type="button" onClick={handleRevokeAudio} disabled={Boolean(busy) || !artifactId || !reason.trim()}>
          Revogar áudio da cena
        </button>
        <button type="button" onClick={handleRevokeConsent} disabled={Boolean(busy) || !consentRecordId || !reason.trim()}>
          Revogar consentimento vocal
        </button>
      </div>

      <div style={{ display: "grid", gap: 6 }}>
        <strong>5. Atualizar pacote</strong>
        <div>Estado da narração: <strong>{narrationStatus}</strong></div>
        <div>Tipo: animatic_only · finalizable: false</div>
        {currentPackage?.audio_approval?.blockers?.length ? (
          <ul style={{ margin: 0, paddingLeft: 20, fontSize: 12 }}>
            {currentPackage.audio_approval.blockers.map((blocker) => (
              <li key={`${blocker.scene_id}-${blocker.reason}`}>
                {blocker.scene_id}: {blocker.reason}
              </li>
            ))}
          </ul>
        ) : null}
        <button type="button" onClick={handleBuildPackage} disabled={Boolean(busy)}>
          {busy === "package" ? "A gerar pacote..." : "Regenerar pacote da minissérie"}
        </button>
        {latestPackage?.file_path ? <div style={{ fontSize: 12, overflowWrap: "anywhere" }}>MP4: {latestPackage.file_path}</div> : null}
      </div>

      {notice ? <div role="status" aria-live="polite" style={{ padding: 8, borderRadius: 8, background: "#eef2f0", color: "#1f2937" }}>{notice}</div> : null}
    </section>
  )
}
