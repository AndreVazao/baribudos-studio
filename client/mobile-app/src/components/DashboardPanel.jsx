import { useEffect, useMemo, useState } from "react"
import {
  createProject,
  createSaga,
  decideStoryRevision,
  createSponsor,
  diagnostics,
  exportAudiobook,
  exportEbook,
  exportVideo,
  getFactoryCapabilities,
  getSettings,
  listIps,
  listJobs,
  listProjects,
  listPublications,
  listSagas,
  listSponsors,
  listUsers,
  runFactory,
  saveSettings
} from "../api.js"
import AudioCastPanel from "./AudioCastPanel.jsx"
import CommerceGroupsPanel from "./CommerceGroupsPanel.jsx"
import ContinuityTypographyPanel from "./ContinuityTypographyPanel.jsx"
import EditorialStudioPanel from "./EditorialStudioPanel.jsx"
import GuidedWorkflowPanel from "./GuidedWorkflowPanel.jsx"
import IllustrationPipelinePanel from "./IllustrationPipelinePanel.jsx"
import IpBrandingEditorPanel from "./IpBrandingEditorPanel.jsx"
import IpCanonsEditorPanel from "./IpCanonsEditorPanel.jsx"
import IpCharactersEditorPanel from "./IpCharactersEditorPanel.jsx"
import IpCoverBuilderPanel from "./IpCoverBuilderPanel.jsx"
import IpCreatorPanel from "./IpCreatorPanel.jsx"
import IpMetadataEditorPanel from "./IpMetadataEditorPanel.jsx"
import IpPaletteEditorPanel from "./IpPaletteEditorPanel.jsx"
import LocalAiInstallerPanel from "./LocalAiInstallerPanel.jsx"
import LocalAudioInstallerPanel from "./LocalAudioInstallerPanel.jsx"
import OutputsPanel from "./OutputsPanel.jsx"
import ProductCreditsPanel from "./ProductCreditsPanel.jsx"
import ProductionPipelinePanel from "./ProductionPipelinePanel.jsx"
import ProjectCommercialEditorPanel from "./ProjectCommercialEditorPanel.jsx"
import ProjectCreationModePanel from "./ProjectCreationModePanel.jsx"
import ProjectIntegrityPanel from "./ProjectIntegrityPanel.jsx"
import PublicationPackagePanel from "./PublicationPackagePanel.jsx"
import PublishGatePanel from "./PublishGatePanel.jsx"
import PublishReadinessPanel from "./PublishReadinessPanel.jsx"
import SagaRuntimePanel from "./SagaRuntimePanel.jsx"
import StoryLayoutPanel from "./StoryLayoutPanel.jsx"
import StorySourcePanel from "./StorySourcePanel.jsx"
import StoryTranslationPanel from "./StoryTranslationPanel.jsx"
import SystemSmokePanel from "./SystemSmokePanel.jsx"
import SystemSmokeV1Panel from "./SystemSmokeV1Panel.jsx"
import UpdaterPanel from "./UpdaterPanel.jsx"
import V1ReadinessPanel from "./V1ReadinessPanel.jsx"
import VaultPanel from "./VaultPanel.jsx"
import VisualAssetsPanel from "./VisualAssetsPanel.jsx"
import VisualSetsPanel from "./VisualSetsPanel.jsx"
import VoiceCloningPanel from "./VoiceCloningPanel.jsx"
import VoiceProfilesPanel from "./VoiceProfilesPanel.jsx"
import WebsiteControlPanel from "./WebsiteControlPanel.jsx"
import WebsiteMarketingControlPanel from "./WebsiteMarketingControlPanel.jsx"

const DEFAULT_LANGUAGES = ["pt-PT", "pt-BR", "en", "es", "fr", "de", "it", "nl", "zh", "ja"]
const DEFAULT_STAGE_MODES = {
  story_input_mode: "manual",
  illustration_mode: "manual",
  audio_mode: "manual",
  video_mode: "manual",
}

function Card({ title, children }) {
  return <div style={{ border: "1px solid rgba(255,255,255,0.25)", borderRadius: 16, background: "rgba(255,255,255,0.84)", backdropFilter: "blur(8px)", padding: 16, display: "grid", gap: 12, boxShadow: "0 10px 24px rgba(0,0,0,0.10)" }}><h3 style={{ margin: 0, color: "#2F5E2E" }}>{title}</h3>{children}</div>
}
function ActionButton({ children, onClick }) {
  return <button onClick={onClick} style={{ padding: "10px 12px", borderRadius: 12, border: "none", background: "#2F5E2E", color: "#fff", fontWeight: 700, cursor: "pointer" }}>{children}</button>
}
function canEditorial(user) {
  const role = String(user?.role || "").toLowerCase()
  const name = String(user?.name || "").toLowerCase()
  return ["owner", "creator", "admin"].includes(role) || ["andré", "andre", "esposa", "wife", "mama"].includes(name)
}

export default function DashboardPanel({ user }) {
  const [settings, setSettings] = useState(null)
  const [diagnostic, setDiagnostic] = useState(null)
  const [factoryCaps, setFactoryCaps] = useState(null)
  const [users, setUsers] = useState([])
  const [projects, setProjects] = useState([])
  const [ips, setIps] = useState([])
  const [sagas, setSagas] = useState([])
  const [sponsors, setSponsors] = useState([])
  const [jobs, setJobs] = useState([])
  const [publications, setPublications] = useState([])
  const [newProjectTitle, setNewProjectTitle] = useState("")
  const [newProjectIpSlug, setNewProjectIpSlug] = useState("")
  const [newProjectLanguage, setNewProjectLanguage] = useState("pt-PT")
  const [newProjectConfig, setNewProjectConfig] = useState({ project_mode: "official", hidden_universe_name: "", hidden_saga_name: "", continuity_source_project_id: "", stage_modes: { ...DEFAULT_STAGE_MODES } })
  const [newSagaName, setNewSagaName] = useState("")
  const [newSponsorName, setNewSponsorName] = useState("")
  const [newSponsorIpSlug, setNewSponsorIpSlug] = useState("")
  const [factoryBriefs, setFactoryBriefs] = useState({})

  useEffect(() => { loadAll() }, [])
  const selectedProjectIp = useMemo(() => ips.find((item) => item.slug === newProjectIpSlug) || null, [ips, newProjectIpSlug])
  const selectedSponsorIp = useMemo(() => ips.find((item) => item.slug === newSponsorIpSlug) || null, [ips, newSponsorIpSlug])

  async function loadAll() {
    const [settingsRes, diagnosticRes, factoryRes, usersRes, projectsRes, ipsRes, sagasRes, sponsorsRes, jobsRes, publicationsRes] = await Promise.all([
      getSettings(), diagnostics(), getFactoryCapabilities(), listUsers(), listProjects(user), listIps(user), listSagas(), listSponsors(), listJobs(), listPublications()
    ])
    const ipsList = ipsRes?.ips || []
    setSettings(settingsRes || {})
    setDiagnostic(diagnosticRes?.diagnostics || diagnosticRes || null)
    setFactoryCaps(factoryRes?.capabilities || null)
    setUsers(usersRes?.users || [])
    setProjects(projectsRes?.projects || [])
    setIps(ipsList)
    setSagas(sagasRes || [])
    setSponsors(sponsorsRes || [])
    setJobs(jobsRes || [])
    setPublications(publicationsRes?.publications || [])
    if (!newProjectIpSlug && ipsList.length) setNewProjectIpSlug(ipsList[0].slug)
    if (!newSponsorIpSlug && ipsList.length) setNewSponsorIpSlug(ipsList[0].slug)
  }

  function handleCoverBuilt(projectId, coverResult) {
    setProjects((current) => current.map((project) => project.id === projectId ? { ...project, cover_image: coverResult?.file_path || project.cover_image, outputs: { ...(project.outputs || {}), covers: coverResult } } : project))
  }
  async function handleCreateProject() {
    if (!newProjectTitle.trim()) return
    if (!selectedProjectIp) return alert("Seleciona uma IP para o projeto.")
    await createProject({
      title: newProjectTitle,
      saga_slug: selectedProjectIp.slug,
      saga_name: selectedProjectIp.name,
      language: newProjectLanguage || selectedProjectIp.default_language || "pt-PT",
      output_languages: selectedProjectIp.output_languages || DEFAULT_LANGUAGES,
      created_by: user?.id || "",
      created_by_name: user?.name || "",
      visible_to_owner_only: true,
      project_mode: newProjectConfig.project_mode || "official",
      hidden_universe_name: newProjectConfig.hidden_universe_name || "",
      hidden_saga_name: newProjectConfig.hidden_saga_name || "",
      continuity_source_project_id: newProjectConfig.continuity_source_project_id || "",
      stage_modes: newProjectConfig.stage_modes || { ...DEFAULT_STAGE_MODES },
    })
    setNewProjectTitle("")
    setNewProjectConfig({ project_mode: "official", hidden_universe_name: "", hidden_saga_name: "", continuity_source_project_id: "", stage_modes: { ...DEFAULT_STAGE_MODES } })
    await loadAll()
  }
  async function handleCreateSaga() {
    if (!canEditorial(user)) return alert("Sem permissão editorial.")
    if (!newSagaName.trim()) return
    await createSaga({ slug: newSagaName.toLowerCase().replace(/\s+/g, "-"), name: newSagaName, exclusive_owner: user?.name || "", colors: { primary: "#2F5E2E", secondary: "#6FA86A", gold: "#D4A73C", cream: "#F5EED6", brown: "#8B5E3C" }, characters_locked: false, sponsors: [] })
    setNewSagaName("")
    await loadAll()
  }
  async function handleCreateSponsor() {
    if (!canEditorial(user)) return alert("Sem permissão editorial.")
    if (!newSponsorName.trim()) return
    if (!selectedSponsorIp) return alert("Seleciona uma IP para o patrocinador.")
    await createSponsor({ id: crypto.randomUUID(), name: newSponsorName, saga_slug: selectedSponsorIp.slug })
    setNewSponsorName("")
    await loadAll()
  }
  async function handleFactory(projectId) {
    if (!canEditorial(user)) return alert("Sem permissão editorial.")
    const project = projects.find((item) => item.id === projectId)
    const projectLanguage = project?.language || "pt-PT"
    const creativeBrief = String(factoryBriefs[projectId] || "").trim()
    try {
      const result = await runFactory(projectId, {
        userName: user?.name || "André",
        languages: [projectLanguage],
        createStory: true,
        createTranslations: false,
        createCover: true,
        createEpub: true,
        createAudiobook: true,
        createSeries: true,
        createGuide: true,
        publish: false,
        age_range: project?.commercial?.target_age || "4-10",
        creative_brief: creativeBrief,
      })
      const output = result?.result || result
      if (output?.summary?.media_blocked) {
        alert("História criada como rascunho. Revê e aprova o texto no Studio antes de gerar EPUB, audiobook ou minissérie.")
      } else {
        alert("Pipeline concluída. Confirma os artefactos e o respetivo estado editorial.")
      }
      await loadAll()
    } catch (error) {
      alert(error?.message || "Não foi possível executar a geração. Verifica o briefing, o texto de origem e a configuração do motor de histórias.")
    }
  }
  async function handleApproveStory(projectId) {
    const role = String(user?.role || "").toLowerCase()
    if (!["owner", "admin"].includes(role)) return alert("A aprovação editorial exige owner/admin.")
    const project = projects.find((item) => item.id === projectId)
    const language = project?.language || "pt-PT"
    const revision = project?.story_revisions?.[language]
    if (!revision?.revision_id) return alert("Ainda não existe uma revisão imutável para aprovar. Gera primeiro a história.")
    if (!window.confirm(`Confirmas a revisão ${revision.revision_id.slice(0, 8)} em ${language}? A decisão fica registada e vinculada ao conteúdo exato. Não publica nem vende o livro.`)) return
    try {
      await decideStoryRevision(projectId, language, revision.revision_id, "approve")
      alert("Aprovação autenticada registada. Já podes produzir os formatos desta revisão.")
      await loadAll()
    } catch (error) {
      alert(error?.message || "Não foi possível registar a aprovação editorial.")
    }
  }
  async function handleProduceApproved(projectId) {
    if (!canEditorial(user)) return alert("Sem permissão editorial.")
    const project = projects.find((item) => item.id === projectId)
    const language = project?.language || "pt-PT"
    const revision = project?.story_revisions?.[language]
    if (!revision?.revision_id || revision.status !== "approve") return alert("A revisão ainda não tem aprovação autenticada.")
    try {
      const result = await runFactory(projectId, {
        userName: user?.name || "André",
        languages: [language],
        createStory: false,
        createTranslations: false,
        createCover: true,
        createEpub: true,
        createAudiobook: true,
        createSeries: true,
        createGuide: false,
        publish: false,
      })
      const output = result?.result || result
      if (output?.summary?.media_blocked) {
        alert("A produção continua bloqueada. Confirma a revisão, o idioma e o registo de aprovação.")
      } else {
        alert("Formatos gerados para a revisão aprovada. Ainda falta validar os ficheiros e os respetivos gates de publicação.")
      }
      await loadAll()
    } catch (error) {
      alert(error?.message || "Não foi possível produzir os formatos aprovados.")
    }
  }
  async function handleExportEpub(projectId) { if (!canEditorial(user)) return alert("Sem permissão editorial."); const project = projects.find((item) => item.id === projectId); await exportEbook(projectId, { language: project?.language || "pt-PT" }); alert("EPUB exportado."); await loadAll() }
  async function handleExportAudio(projectId) { if (!canEditorial(user)) return alert("Sem permissão editorial."); const project = projects.find((item) => item.id === projectId); await exportAudiobook(projectId, { language: project?.language || "pt-PT" }); alert("Audiobook exportado."); await loadAll() }
  async function handleExportVideo(projectId) { if (!canEditorial(user)) return alert("Sem permissão editorial."); const project = projects.find((item) => item.id === projectId); await exportVideo(projectId, { language: project?.language || "pt-PT" }); alert("Vídeo exportado."); await loadAll() }
  async function handleToggleGuidedMode(enabled) { const nextSettings = { ...(settings || {}), guided_workflow_enabled: !!enabled }; setSettings(nextSettings); await saveSettings(nextSettings) }
  async function handleChangeGuidedMode(mode) { const nextSettings = { ...(settings || {}), guided_workflow_mode: mode }; setSettings(nextSettings); await saveSettings(nextSettings) }
  async function handleSaveSettings() { if (!canEditorial(user)) return alert("Sem permissão editorial."); await saveSettings(settings || {}); alert("Settings guardadas."); await loadAll() }

  const visibleSponsors = sponsors.filter((sponsor) => !newSponsorIpSlug || String(sponsor?.saga_slug || "") === String(newSponsorIpSlug))
  const guidedModeEnabled = settings?.guided_workflow_enabled !== false

  return (<div style={{ display: "grid", gap: 16 }}>
    {guidedModeEnabled ? <GuidedWorkflowPanel settings={settings || {}} onToggleGuidedMode={() => handleToggleGuidedMode(false)} onChangeGuidedMode={handleChangeGuidedMode} /> : null}
    <Card title="Sistema"><div><strong>App:</strong> {diagnostic?.app_name || "-"}</div><div><strong>Python:</strong> {diagnostic?.system?.python_version || "-"}</div><div><strong>Storage:</strong> {diagnostic?.storage_root || "-"}</div><div><strong>FFmpeg:</strong> {diagnostic?.commands?.ffmpeg?.ok ? "OK" : "FALTA"}</div><div><strong>eSpeak:</strong> {diagnostic?.commands?.espeak?.ok ? "OK" : "FALTA"}</div></Card>
    <Card title="Factory Capabilities"><div><strong>Engine:</strong> {factoryCaps?.engine || "-"}</div><div><strong>Geração narrativa:</strong> {factoryCaps?.provider_backed_story_generation ? "Motor IA configurado" : "Protótipo determinístico — motor IA por configurar"}</div><div><strong>Modo:</strong> {factoryCaps?.generation_mode || "-"}</div><div><strong>Minissérie:</strong> {factoryCaps?.miniseries_mode === "animatic_only" ? "Animatic disponível; animação final de personagens ainda não implementada" : "-"}</div><div><strong>Línguas:</strong> {(factoryCaps?.supported_languages || []).join(", ")}</div></Card>
    <WebsiteControlPanel user={user} projects={projects} onReload={loadAll} />
    <WebsiteMarketingControlPanel user={user} />
    <CommerceGroupsPanel user={user} />
    <VisualSetsPanel user={user} />
    <VaultPanel user={user} />
    <UpdaterPanel />
    <V1ReadinessPanel user={user} />
    <SystemSmokeV1Panel />
    <IpCreatorPanel user={user} />
    <SagaRuntimePanel user={user} />
    <LocalAiInstallerPanel />
    <LocalAudioInstallerPanel />
    <VisualAssetsPanel user={user} />
    <EditorialStudioPanel user={user} />
    <StorySourcePanel user={user} />
    <StoryTranslationPanel user={user} />
    <ContinuityTypographyPanel user={user} />
    <VoiceProfilesPanel user={user} />
    <VoiceCloningPanel user={user} />
    <AudioCastPanel user={user} />
    <ProductCreditsPanel user={user} />
    <StoryLayoutPanel user={user} />
    <ProductionPipelinePanel user={user} />
    <IllustrationPipelinePanel user={user} />
    <IpMetadataEditorPanel user={user} />
    <IpPaletteEditorPanel user={user} />
    <IpBrandingEditorPanel user={user} />
    <IpCharactersEditorPanel user={user} />
    <IpCanonsEditorPanel user={user} />
    <ProjectCommercialEditorPanel user={user} />
    <ProjectIntegrityPanel user={user} />
    <PublishReadinessPanel user={user} />
    <PublishGatePanel user={user} />
    <PublicationPackagePanel user={user} />
    <SystemSmokePanel user={user} />
    <IpCoverBuilderPanel user={user} onCoverBuilt={handleCoverBuilt} />
    <OutputsPanel projects={projects} />
    <Card title="Settings"><label>Língua default</label><input value={settings?.default_language || ""} onChange={(e) => setSettings((current) => ({ ...(current || {}), default_language: e.target.value }))} style={{ padding: 12, borderRadius: 12, border: "1px solid #d1d5db", outline: "none" }} /><label>Autor default</label><input value={settings?.author_default || ""} onChange={(e) => setSettings((current) => ({ ...(current || {}), author_default: e.target.value }))} style={{ padding: 12, borderRadius: 12, border: "1px solid #d1d5db", outline: "none" }} /><label><input type="checkbox" checked={guidedModeEnabled} onChange={(e) => setSettings((current) => ({ ...(current || {}), guided_workflow_enabled: e.target.checked }))} /> Modo guiado opcional ativo</label><ActionButton onClick={handleSaveSettings}>Guardar settings</ActionButton></Card>
    <Card title="Utilizadores">{users.map((item) => <div key={item.id}><strong>{item.name}</strong> — {item.role}</div>)}</Card>
    <Card title="Criar Saga"><input value={newSagaName} onChange={(e) => setNewSagaName(e.target.value)} placeholder="Nome da saga" style={{ padding: 12, borderRadius: 12, border: "1px solid #d1d5db", outline: "none" }} /><ActionButton onClick={handleCreateSaga}>Criar saga</ActionButton>{sagas.map((saga, index) => <div key={saga.id || saga.slug || index}><strong>{saga.name}</strong> ({saga.slug})</div>)}</Card>
    <Card title="Criar Sponsor"><label>IP / Saga do patrocinador</label><select value={newSponsorIpSlug} onChange={(e) => setNewSponsorIpSlug(e.target.value)} style={{ padding: 12, borderRadius: 12, border: "1px solid #d1d5db", outline: "none" }}><option value="">Selecionar IP</option>{ips.map((ip) => <option key={ip.id} value={ip.slug}>{ip.name}</option>)}</select><input value={newSponsorName} onChange={(e) => setNewSponsorName(e.target.value)} placeholder="Nome do patrocinador" style={{ padding: 12, borderRadius: 12, border: "1px solid #d1d5db", outline: "none" }} /><ActionButton onClick={handleCreateSponsor}>Criar sponsor</ActionButton>{visibleSponsors.map((sponsor, index) => <div key={sponsor.id || index}><strong>{sponsor.name}</strong> — {sponsor.saga_slug}</div>)}</Card>
    <Card title="Criar Projeto"><label>IP / Saga</label><select value={newProjectIpSlug} onChange={(e) => setNewProjectIpSlug(e.target.value)} style={{ padding: 12, borderRadius: 12, border: "1px solid #d1d5db", outline: "none" }}><option value="">Selecionar IP</option>{ips.map((ip) => <option key={ip.id} value={ip.slug}>{ip.name}</option>)}</select><label>Língua base</label><select value={newProjectLanguage} onChange={(e) => setNewProjectLanguage(e.target.value)} style={{ padding: 12, borderRadius: 12, border: "1px solid #d1d5db", outline: "none" }}>{DEFAULT_LANGUAGES.map((lang) => <option key={lang} value={lang}>{lang}</option>)}</select><input value={newProjectTitle} onChange={(e) => setNewProjectTitle(e.target.value)} placeholder="Título do projeto" style={{ padding: 12, borderRadius: 12, border: "1px solid #d1d5db", outline: "none" }} />
      <ProjectCreationModePanel value={newProjectConfig} onChange={setNewProjectConfig} />
      {selectedProjectIp ? <div style={{ padding: 12, borderRadius: 12, border: "1px solid #e5e7eb", background: "rgba(255,255,255,0.55)" }}><div><strong>IP selecionada:</strong> {selectedProjectIp.name}</div><div><strong>Slug:</strong> {selectedProjectIp.slug}</div><div><strong>Privada:</strong> {selectedProjectIp.visible_to_owner_only ? "Sim" : "Não"}</div><div><strong>Língua default da IP:</strong> {selectedProjectIp.default_language || "-"}</div><div><strong>Idiomas output da IP:</strong> {(selectedProjectIp.output_languages || []).join(", ")}</div><div><strong>Autor default:</strong> {selectedProjectIp.metadata?.author_default || "-"}</div><div><strong>Producer:</strong> {selectedProjectIp.metadata?.producer || "-"}</div></div> : null}<ActionButton onClick={handleCreateProject}>Criar projeto</ActionButton></Card>
    <Card title="Projetos visíveis para este user">{projects.map((project) => <div key={project.id} style={{ border: "1px solid #e5e7eb", borderRadius: 12, padding: 12, display: "grid", gap: 8, background: "rgba(255,255,255,0.55)" }}><div><strong>{project.title}</strong></div><div>Saga: {project.saga_name}</div><div>Slug IP: {project.saga_slug}</div><div>Língua: {project.language}</div><div>Dono: {project.created_by_name || "-"}</div><div>Modo: {project.project_mode || "official"}</div><div>Texto: {project.stage_modes?.story_input_mode || "manual"} · Imagens: {project.stage_modes?.illustration_mode || "manual"} · Áudio: {project.stage_modes?.audio_mode || "manual"} · Vídeo: {project.stage_modes?.video_mode || "manual"}</div><div>Universo oculto: {project.hidden_universe_name || "-"}</div><div>Ilustração base: {project.illustration_path || "-"}</div><div>Capa: {project.cover_image || "-"}</div><div>ISBN: {project.commercial?.isbn || "-"}</div><div>ASIN: {project.commercial?.asin || "-"}</div><div>Preço: {project.commercial?.price || "-"} {project.commercial?.currency || ""}</div><div>Status comercial: {project.commercial?.commercial_status || "-"}</div><div>Pronto para publicar: {project.ready_for_publish ? "Sim" : "Não"}</div><div>Estado editorial: {project.story_revisions?.[project.language]?.status || "sem revisão aprovada"}</div><div>Revisão: {project.story_revisions?.[project.language]?.revision_id || "ainda não gerada"}</div><label>Briefing da nova história (opcional se existir texto de origem bloqueado)</label><textarea value={factoryBriefs[project.id] || ""} onChange={(e) => setFactoryBriefs((current) => ({ ...current, [project.id]: e.target.value }))} rows={3} placeholder="Ex.: Uma história sobre paciência, em que Roko aprende a esperar e cuidar de uma semente." style={{ width: "100%", padding: 10, borderRadius: 10, border: "1px solid #d1d5db", resize: "vertical" }} /><div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}><ActionButton onClick={() => handleFactory(project.id)}>Gerar / rever história</ActionButton>{project.story_revisions?.[project.language]?.revision_id && project.story_revisions?.[project.language]?.status !== "approve" ? <ActionButton onClick={() => handleApproveStory(project.id)}>Aprovar versão editorial</ActionButton> : null}{project.story_revisions?.[project.language]?.status === "approve" ? <ActionButton onClick={() => handleProduceApproved(project.id)}>Produzir formatos aprovados</ActionButton> : null}<ActionButton onClick={() => handleExportEpub(project.id)}>EPUB</ActionButton><ActionButton onClick={() => handleExportAudio(project.id)}>Audiobook</ActionButton><ActionButton onClick={() => handleExportVideo(project.id)}>Vídeo</ActionButton></div></div>)}</Card>
    <Card title="Jobs">{jobs.map((job) => <div key={job.id}><strong>{job.type}</strong> — {job.status}</div>)}</Card>
    <Card title="Publicações">{publications.map((item) => <div key={item.id}><strong>{item.project_id}</strong> — {item.language} — {item.channel} — {item.status}</div>)}</Card>
  </div>)
}
