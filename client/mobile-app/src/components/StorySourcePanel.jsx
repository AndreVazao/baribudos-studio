import { useEffect, useMemo, useState } from "react"
import {
  getStorySource,
  getStorySourceGate,
  getStoryRevisionDiff,
  importStorySource,
  previewStorySource,
  fetchPrivateMediaBlob,
  listProjects,
  lockStorySource,
  runFactory,
  saveStorySource,
} from "../api.js"
import StoryFlowGuidanceCard from "./StoryFlowGuidanceCard.jsx"

function Card({ title, children }) {
  return (
    <div style={{ border: "1px solid rgba(255,255,255,0.25)", borderRadius: 16, background: "rgba(255,255,255,0.84)", backdropFilter: "blur(8px)", padding: 16, display: "grid", gap: 12, boxShadow: "0 10px 24px rgba(0,0,0,0.10)" }}>
      <h3 style={{ margin: 0, color: "#2F5E2E" }}>{title}</h3>
      {children}
    </div>
  )
}

const EMPTY_SOURCE = {
  story_source_text: "",
  story_source_language: "pt-PT",
  story_source_type: "pasted_text",
  story_source_notes: "",
  text_locked: false,
  text_approved: false,
}

const MODE_HELP = {
  manual: "Entrada manual livre. Escreve ou cola o texto final à mão.",
  paste: "Fluxo orientado a cópia/cola. Ideal para textos vindos de outro chat ou rascunho externo.",
  local_first: "Preferência por ferramentas locais simples para tratamento/geração do texto.",
  free_api: "Preferência por API grátis quando existir, com fallback humano/local.",
  assisted: "Fluxo assistido: tu introduces a base e o Studio ajuda a estruturar e validar.",
  auto: "Fluxo automático: o Studio deve tentar fechar esta etapa com mínima intervenção.",
}

const SOURCE_TYPE_BY_MODE = {
  manual: ["pasted_text", "imported_text"],
  paste: ["pasted_text", "external_chat_origin", "imported_text"],
  local_first: ["imported_text", "pasted_text"],
  free_api: ["external_chat_origin", "pasted_text"],
  assisted: ["pasted_text", "imported_text", "external_chat_origin"],
  auto: ["external_chat_origin", "imported_text", "pasted_text"],
}

const REWORK_MODES = [
  ["preserve_format", "Preservar conteúdo e formatar"],
  ["light_revision", "Revisão editorial leve"],
  ["deep_revision", "Revisão editorial profunda"],
  ["canon_adaptation", "Adaptação ao cânone Baribudos"],
  ["full_rebuild", "Reconstrução editorial e visual"],
]

const ORIGIN_OPTIONS = [
  ["baribudos_cross_conversation", "Obra Baribudos criada noutra conversa"],
  ["baribudos_external_edition", "Edição Baribudos já exportada noutra plataforma"],
  ["third_party_source", "Obra genuinamente de terceiros"],
]

function labelForSourceType(value) {
  return value === "pasted_text" ? "Texto colado" : value === "imported_text" ? "Texto importado" : value === "external_chat_origin" ? "Origem Baribudos / outra conversa" : value
}

export default function StorySourcePanel({ user }) {
  const [projects, setProjects] = useState([])
  const [selectedProjectId, setSelectedProjectId] = useState("")
  const [storySource, setStorySource] = useState(EMPTY_SOURCE)
  const [gate, setGate] = useState(null)
  const [revisionDiff, setRevisionDiff] = useState(null)
  const [importFile, setImportFile] = useState(null)
  const [importPreview, setImportPreview] = useState(null)
  const [previewFileKey, setPreviewFileKey] = useState("")
  const [originType, setOriginType] = useState("baribudos_cross_conversation")
  const [sourcePlatform, setSourcePlatform] = useState("ChatGPT")
  const [rightsBasis, setRightsBasis] = useState("")
  const [importNotes, setImportNotes] = useState("")
  const [reworkMode, setReworkMode] = useState("preserve_format")
  const [busy, setBusy] = useState("")

  useEffect(() => { loadProjects() }, [])
  useEffect(() => { if (selectedProjectId) refresh(selectedProjectId) }, [selectedProjectId])

  const selectedProject = useMemo(() => projects.find((project) => project.id === selectedProjectId) || null, [projects, selectedProjectId])
  const storyInputMode = selectedProject?.stage_modes?.story_input_mode || "manual"
  const allowedSourceTypes = SOURCE_TYPE_BY_MODE[storyInputMode] || SOURCE_TYPE_BY_MODE.manual
  const importedOriginal = Boolean(storySource.intake_id && storySource.text_locked)

  async function loadProjects() {
    const res = await listProjects(user)
    const list = res?.projects || []
    setProjects(list)
    if (!selectedProjectId && list.length) setSelectedProjectId(list[0].id)
  }

  async function refresh(projectId) {
    const language = selectedProject?.language || "pt-PT"
    const [sourceRes, gateRes, diffRes] = await Promise.all([
      getStorySource(projectId).catch(() => ({ story_source: {} })),
      getStorySourceGate(projectId).catch(() => ({ story_source_gate: null })),
      getStoryRevisionDiff(projectId, language).catch(() => null),
    ])
    setStorySource({ ...EMPTY_SOURCE, ...(sourceRes?.story_source || {}) })
    setGate(gateRes?.story_source_gate || null)
    setRevisionDiff(diffRes?.ok ? diffRes : null)
  }

  async function handleSave() {
    if (!selectedProjectId) return
    if (storySource.text_locked) return alert("A origem está bloqueada e não pode ser sobrescrita. Importa uma nova versão para preservar o histórico.")
    try {
      const res = await saveStorySource(selectedProjectId, storySource)
      setStorySource({ ...EMPTY_SOURCE, ...(res?.story_source || {}) })
      await refresh(selectedProjectId)
      alert("Texto base guardado.")
    } catch (error) {
      alert(error?.message || "Erro ao guardar texto base.")
    }
  }

  async function handleLock(approved = false) {
    if (!selectedProjectId) return
    if (storySource.text_locked) return alert("A origem já está bloqueada. A aprovação da edição final é feita separadamente.")
    try {
      await lockStorySource(selectedProjectId, approved)
      await refresh(selectedProjectId)
      alert(approved ? "Origem bloqueada e validada. Isto não aprova a edição final." : "Origem bloqueada.")
    } catch (error) {
      alert(error?.message || "Erro ao bloquear origem.")
    }
  }

  function filePreviewKey(file) {
    return file ? `${file.name}:${file.size}:${file.lastModified}` : ""
  }

  async function handlePreview() {
    if (!selectedProjectId) return alert("Seleciona primeiro o projeto.")
    if (!importFile) return alert("Seleciona o ficheiro original.")
    setBusy("preview")
    setImportPreview(null)
    setPreviewFileKey("")
    try {
      const result = await previewStorySource(selectedProjectId, importFile)
      setImportPreview(result?.preview || null)
      setPreviewFileKey(filePreviewKey(importFile))
    } catch (error) {
      alert(error?.message || "Não foi possível analisar o ficheiro.")
    } finally {
      setBusy("")
    }
  }

  async function handleImport() {
    if (!selectedProjectId) return alert("Seleciona primeiro o projeto.")
    if (!importFile) return alert("Seleciona o ficheiro original.")
    if (!importPreview || previewFileKey !== filePreviewKey(importFile)) return alert("Analisa primeiro o ficheiro e confirma a pré-visualização.")
    if (originType === "third_party_source" && !rightsBasis.trim()) {
      return alert("Para uma obra de terceiros é obrigatório declarar a base de direitos.")
    }
    setBusy("import")
    try {
      const result = await importStorySource(selectedProjectId, {
        file: importFile,
        language: storySource.story_source_language || selectedProject?.language || "pt-PT",
        originType,
        sourcePlatform,
        rightsBasis,
        notes: importNotes,
      })
      setImportFile(null)
      setImportPreview(null)
      setPreviewFileKey("")
      await refresh(selectedProjectId)
      await loadProjects()
      alert(`Original preservado. ${result?.preview?.word_count || 0} palavras extraídas. SHA-256: ${result?.intake?.original_sha256 || "registado"}.`)
    } catch (error) {
      alert(error?.message || "Não foi possível importar o manuscrito.")
    } finally {
      setBusy("")
    }
  }

  async function handleDownloadOriginal() {
    const assetId = storySource.source_asset_id
    if (!assetId) return
    try {
      const blob = await fetchPrivateMediaBlob(`/api/assets/${encodeURIComponent(assetId)}/file`)
      const url = URL.createObjectURL(blob)
      const link = document.createElement("a")
      link.href = url
      link.download = storySource.original_filename || "baribudos-original"
      document.body.appendChild(link)
      link.click()
      link.remove()
      window.setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch (error) {
      alert(error?.message || "Não foi possível descarregar o original.")
    }
  }

  async function handleCreateWorkingEdition() {
    if (!selectedProjectId) return alert("Seleciona primeiro o projeto.")
    if (!String(storySource.story_source_text || "").trim()) return alert("Importa ou guarda primeiro o texto original.")
    if (!storySource.text_locked) return alert("Bloqueia a origem antes de criar a edição de trabalho.")
    setBusy("rework")
    try {
      const result = await runFactory(selectedProjectId, {
        userName: user?.name || "André",
        languages: [storySource.story_source_language || selectedProject?.language || "pt-PT"],
        createStory: true,
        createTranslations: false,
        createCover: false,
        createEpub: false,
        createAudiobook: false,
        createSeries: false,
        createGuide: false,
        rework_mode: reworkMode,
        creative_brief: storySource.story_source_notes || "",
      })
      const output = result?.result || result
      await loadProjects()
      await refresh(selectedProjectId)
      const mediaBlocked = Boolean(output?.summary?.media_blocked)
      alert(mediaBlocked
        ? "Edição de trabalho criada e registada como revisão pendente. O original permanece intacto. A aprovação editorial é uma etapa separada."
        : "Execução concluída. Confirma o estado da revisão e os ficheiros antes de avançar.")
    } catch (error) {
      alert(error?.message || "Não foi possível criar a edição de trabalho.")
    } finally {
      setBusy("")
    }
  }

  return (
    <Card title="Story Intake / Rework Engine">
      <label>Projeto</label>
      <select value={selectedProjectId} onChange={(e) => setSelectedProjectId(e.target.value)} style={{ padding: 12, borderRadius: 12, border: "1px solid #d1d5db", outline: "none" }}>
        <option value="">Selecionar projeto</option>
        {projects.map((project) => <option key={project.id} value={project.id}>{project.title} — {project.saga_name}</option>)}
      </select>

      {selectedProject ? (
        <div style={{ padding: 12, borderRadius: 12, border: "1px solid #e5e7eb", background: "rgba(255,255,255,0.55)", display: "grid", gap: 6 }}>
          <div><strong>Modo de texto desta etapa:</strong> {storyInputMode}</div>
          <div style={{ color: "#475569" }}>{MODE_HELP[storyInputMode] || MODE_HELP.manual}</div>
          <div><strong>Modo estrutural:</strong> {selectedProject.project_mode || "official"}</div>
        </div>
      ) : null}

      <div style={{ padding: 12, borderRadius: 12, border: "1px solid #cbd5e1", display: "grid", gap: 10 }}>
        <strong>Importar obra original</strong>
        <div style={{ color: "#475569" }}>Por defeito, uma obra criada por ti e pelo ChatGPT noutra conversa continua a ser uma obra original Baribudos. O ficheiro é guardado em privado e nunca é sobrescrito.</div>
        <label>Origem criativa</label>
        <select value={originType} onChange={(e) => setOriginType(e.target.value)} style={{ padding: 10, borderRadius: 12, border: "1px solid #d1d5db" }}>
          {ORIGIN_OPTIONS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
        <label>Plataforma / conversa de origem</label>
        <input value={sourcePlatform} onChange={(e) => setSourcePlatform(e.target.value)} placeholder="ChatGPT, Canva, outra plataforma..." style={{ padding: 10, borderRadius: 12, border: "1px solid #d1d5db" }} />
        {originType === "third_party_source" ? (
          <>
            <label>Base de direitos declarada</label>
            <input value={rightsBasis} onChange={(e) => setRightsBasis(e.target.value)} placeholder="Licença, autorização ou outra base de direitos" style={{ padding: 10, borderRadius: 12, border: "1px solid #d1d5db" }} />
          </>
        ) : null}
        <label>Ficheiro original (TXT, Markdown, DOCX, EPUB ou PDF)</label>
        <input type="file" accept=".txt,.md,.docx,.epub,.pdf" onChange={(e) => { setImportFile(e.target.files?.[0] || null); setImportPreview(null); setPreviewFileKey("") }} />
        <textarea value={importNotes} onChange={(e) => setImportNotes(e.target.value)} rows={2} placeholder="Notas sobre a versão, conversa de origem ou instruções de importação" style={{ width: "100%", padding: 10, borderRadius: 12, border: "1px solid #d1d5db", resize: "vertical" }} />
        <button disabled={!importFile || busy !== ""} onClick={handlePreview} style={{ padding: "10px 12px", borderRadius: 12, border: "1px solid #2F5E2E", background: "#fff", color: "#2F5E2E", fontWeight: 700, cursor: "pointer", opacity: !importFile || busy !== "" ? 0.6 : 1 }}>
          {busy === "preview" ? "A analisar..." : "Analisar e pré-visualizar"}
        </button>
        {importPreview && previewFileKey === filePreviewKey(importFile) ? (
          <div style={{ border: "1px solid #94a3b8", borderRadius: 10, padding: 10, display: "grid", gap: 6 }}>
            <strong>Pré-visualização — ainda não foi guardado</strong>
            <div>{importPreview.filename} · {importPreview.word_count} palavras · {importPreview.character_count} caracteres</div>
            <div>{importPreview.page_count} páginas · {importPreview.chapter_count} capítulos · {importPreview.parser}</div>
            <div style={{ fontSize: 12, overflowWrap: "anywhere" }}>SHA-256: {importPreview.original_sha256}</div>
            {importPreview.preview_truncated ? <div style={{ color: "#92400e" }}>Pré-visualização limitada aos primeiros 12.000 caracteres.</div> : null}
            <pre style={{ maxHeight: 280, overflow: "auto", whiteSpace: "pre-wrap", overflowWrap: "anywhere", padding: 10, borderRadius: 8, background: "#f1f5f9", color: "#0f172a", fontSize: 12 }}>{importPreview.text_preview}</pre>
          </div>
        ) : null}
        <button disabled={!importFile || !importPreview || previewFileKey !== filePreviewKey(importFile) || busy !== ""} onClick={handleImport} style={{ padding: "10px 12px", borderRadius: 12, border: "none", background: "#2F5E2E", color: "#fff", fontWeight: 700, cursor: "pointer", opacity: !importFile || !importPreview || previewFileKey !== filePreviewKey(importFile) || busy !== "" ? 0.6 : 1 }}>
          {busy === "import" ? "A importar..." : "Confirmar importação e preservar original"}
        </button>
      </div>

      {storySource.intake_id ? (
        <div style={{ padding: 12, borderRadius: 12, border: "1px solid #d1d5db", background: "rgba(255,255,255,0.55)", display: "grid", gap: 5 }}>
          <strong>Original preservado</strong>
          <div>Ficheiro: {storySource.original_filename || "-"}</div>
          <div>Origem: {storySource.provenance?.origin_type || "-"}</div>
          <div>Plataforma: {storySource.provenance?.source_platform || "-"}</div>
          <div>SHA-256: <code>{storySource.original_sha256 || "-"}</code></div>
          <div>Asset privado: {storySource.source_asset_id || "-"}</div>
          <div>Estado: {storySource.text_locked ? "Imutável" : "Editável"}</div>
          <button onClick={handleDownloadOriginal} style={{ padding: "8px 10px", borderRadius: 10, border: "1px solid #94a3b8", background: "#fff", color: "#1e293b", fontWeight: 700, cursor: "pointer" }}>Descarregar original preservado</button>
        </div>
      ) : null}

      {selectedProject?.story_source_history?.length ? (
        <div style={{ padding: 12, border: "1px solid #cbd5e1", borderRadius: 12, display: "grid", gap: 6 }}>
          <strong>Histórico de originais preservados</strong>
          {selectedProject.story_source_history.map((item, index) => (
            <div key={item.intake_id || item.source_asset_id || index} style={{ borderTop: "1px solid #e2e8f0", paddingTop: 6 }}>
              <div>{item.original_filename || "Original anterior"}</div>
              <div style={{ color: "#64748b", fontSize: 12 }}>Origem: {item.origin_type || "-"} · SHA-256: {item.original_sha256 || "-"}</div>
              <div style={{ color: "#64748b", fontSize: 12 }}>Asset: {item.source_asset_id || "-"} · Intake: {item.intake_id || "-"}</div>
            </div>
          ))}
        </div>
      ) : null}

      {gate ? (
        <div style={{ padding: 12, borderRadius: 12, border: "1px solid #e5e7eb", background: gate.ready_for_text_first_pipeline ? "rgba(220,252,231,0.65)" : "rgba(254,243,199,0.8)", display: "grid", gap: 6 }}>
          <div><strong>{gate.label}</strong></div>
          <div>Tem texto: {gate.has_text ? "Sim" : "Não"}</div>
          <div>Origem bloqueada: {gate.text_locked ? "Sim" : "Não"}</div>
          <div>Origem validada: {gate.text_approved ? "Sim" : "Não"}</div>
          <div style={{ color: "#475569" }}>A validação da origem não aprova a edição final. Cada edição de trabalho tem a sua própria revisão e aprovação.</div>
        </div>
      ) : null}

      <StoryFlowGuidanceCard
        storyText={storySource.story_source_text || ""}
        layoutInfo={null}
        lastAction={storySource.text_locked || storySource.text_approved ? "updated" : ""}
        stageMode={storyInputMode}
      />

      <label>Tipo de origem manual</label>
      <select disabled={importedOriginal} value={storySource.story_source_type || allowedSourceTypes[0]} onChange={(e) => setStorySource((current) => ({ ...current, story_source_type: e.target.value }))} style={{ padding: 10, borderRadius: 12, border: "1px solid #d1d5db", outline: "none" }}>
        {allowedSourceTypes.map((option) => <option key={option} value={option}>{labelForSourceType(option)}</option>)}
      </select>

      <label>Língua do texto original</label>
      <input disabled={importedOriginal} value={storySource.story_source_language || "pt-PT"} onChange={(e) => setStorySource((current) => ({ ...current, story_source_language: e.target.value }))} placeholder="Língua do texto base" style={{ padding: 10, borderRadius: 12, border: "1px solid #d1d5db", outline: "none" }} />

      <label>Texto original / base</label>
      <textarea disabled={storySource.text_locked} value={storySource.story_source_text || ""} onChange={(e) => setStorySource((current) => ({ ...current, story_source_text: e.target.value }))} rows={12} placeholder={storyInputMode === "manual" ? "Escreve ou cola aqui o texto base da história" : storyInputMode === "paste" ? "Cola aqui o texto vindo do outro chat ou origem externa" : storyInputMode === "local_first" ? "Cola ou prepara aqui o texto que será trabalhado localmente" : storyInputMode === "free_api" ? "Descreve/cola aqui a base que a API grátis deverá usar" : storyInputMode === "assisted" ? "Cola aqui o rascunho para o Studio te ajudar a estruturar" : "Texto base para pipeline automática"} style={{ width: "100%", padding: 10, borderRadius: 12, border: "1px solid #d1d5db", outline: "none", resize: "vertical", opacity: storySource.text_locked ? 0.75 : 1 }} />

      <textarea disabled={importedOriginal} value={storySource.story_source_notes || ""} onChange={(e) => setStorySource((current) => ({ ...current, story_source_notes: e.target.value }))} rows={3} placeholder="Notas sobre a origem do texto, prompt usado, referência externa ou instruções" style={{ width: "100%", padding: 10, borderRadius: 12, border: "1px solid #d1d5db", outline: "none", resize: "vertical" }} />

      <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
        <button disabled={storySource.text_locked} onClick={handleSave} style={{ padding: "10px 12px", borderRadius: 12, border: "none", background: "#2F5E2E", color: "#fff", fontWeight: 700, cursor: "pointer", opacity: storySource.text_locked ? 0.6 : 1 }}>Guardar texto base</button>
        <button disabled={storySource.text_locked} onClick={() => handleLock(false)} style={{ padding: "10px 12px", borderRadius: 12, border: "none", background: "#7c3aed", color: "#fff", fontWeight: 700, cursor: "pointer", opacity: storySource.text_locked ? 0.6 : 1 }}>Bloquear origem</button>
        <button disabled={storySource.text_locked} onClick={() => handleLock(true)} style={{ padding: "10px 12px", borderRadius: 12, border: "none", background: "#0f766e", color: "#fff", fontWeight: 700, cursor: "pointer", opacity: storySource.text_locked ? 0.6 : 1 }}>Bloquear e validar origem</button>
      </div>

      {revisionDiff ? (
        <div style={{ padding: 12, border: "1px solid #cbd5e1", borderRadius: 12, display: "grid", gap: 8 }}>
          <strong>Comparação: original vs edição de trabalho</strong>
          <div>Revisão: {revisionDiff.revision_id}</div>
          <div>Modo: {revisionDiff.rework_mode}</div>
          <div>Palavras: {revisionDiff.source_word_count} → {revisionDiff.working_word_count}</div>
          <div>Linhas adicionadas: {revisionDiff.added_lines} · removidas: {revisionDiff.removed_lines}</div>
          {revisionDiff.diff_truncated ? <div style={{ color: "#92400e" }}>Diff limitado às primeiras 5.000 linhas.</div> : null}
          <pre style={{ maxHeight: 420, overflow: "auto", whiteSpace: "pre-wrap", overflowWrap: "anywhere", padding: 10, borderRadius: 8, background: "#0f172a", color: "#e2e8f0", fontSize: 12 }}>{revisionDiff.diff || "Sem diferenças textuais entre o original e esta edição."}</pre>
          <div style={{ color: "#475569" }}>A comparação é informativa. A revisão continua pendente até aprovação autenticada owner/admin.</div>
        </div>
      ) : null}

      <div style={{ padding: 12, border: "1px solid #cbd5e1", borderRadius: 12, display: "grid", gap: 10 }}>
        <strong>Criar edição de trabalho Baribudos</strong>
        <label>Modo de rework</label>
        <select value={reworkMode} onChange={(e) => setReworkMode(e.target.value)} style={{ padding: 10, borderRadius: 12, border: "1px solid #d1d5db" }}>
          {REWORK_MODES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
        <div style={{ color: "#475569" }}>O original nunca é alterado. O Studio cria uma nova revisão pendente, que terá de ser comparada e aprovada antes de gerar os formatos oficiais. Sem provider real configurado, a execução fica identificada como protótipo determinístico e não promete revisão editorial profunda.</div>
        <button disabled={!storySource.text_locked || !String(storySource.story_source_text || "").trim() || busy === "rework"} onClick={handleCreateWorkingEdition} style={{ padding: "10px 12px", borderRadius: 12, border: "none", background: "#0f766e", color: "#fff", fontWeight: 700, cursor: "pointer", opacity: !storySource.text_locked || busy === "rework" ? 0.6 : 1 }}>
          {busy === "rework" ? "A criar edição..." : "Criar edição de trabalho"}
        </button>
      </div>
    </Card>
  )
}
