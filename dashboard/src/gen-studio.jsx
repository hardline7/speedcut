import React, { useEffect, useState } from "react";
import { api, clock, link, num } from "./model";
import { Icon, Modal } from "./widgets";

const PROFILES = { shorts: "쇼츠 · 9:16", reels: "릴스 · 9:16", longform: "롱폼 · 16:9" };
const CAPTIONS = { sentence: "문장", word_highlight: "단어 강조", pop: "단어 팝" };

export function GenStudio({ project, busy, seek, onUpdate, notify, onGallery, onTts }) {
  const setup = project.gen;
  const [materials, setMaterials] = useState([]);
  const [scene, setScene] = useState(setup.scenes[0].id);
  const [form, setForm] = useState({
    profile: setup.profile, caption_style: setup.caption_style, sfx: setup.sfx,
    bgm: setup.bgm?.path || "", gain: setup.bgm?.gain_db ?? -24,
  });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const selected = setup.scenes.find((row) => row.id === scene);
  const [asset, setAsset] = useState(selected.media?.path || "");
  const timeline = setup.timeline.beats || [];
  const recorded = timeline.filter((row) => row.scene_id === scene);
  const beats = recorded.length ? recorded : selected.beats;
  useEffect(() => {
    api(`${link(project.id)}/gen/materials`).then(setMaterials).catch((err) => setError(err.message));
  }, [project.id]);
  const update = (event) => setForm((previous) => ({ ...previous, [event.target.name]: event.target.value }));
  const save = async (payload, message) => {
    setSaving(true); setError("");
    try { onUpdate(await api(`${link(project.id)}/gen/settings`, payload)); notify(message); }
    catch (err) { setError(err.message); }
    finally { setSaving(false); }
  };
  const choose = (row) => { setScene(row.id); setAsset(row.media?.path || ""); };
  return <section className="panel gen-studio" aria-label="GEN 스토리보드">
    <header className="section-head">
      <h2><Icon name="film" />스토리보드</h2>
      <button className="text-link push" onClick={onGallery}>템플릿 갤러리</button>
      <button className="button soft tiny" disabled={busy} onClick={onTts}><Icon name="mic" size={14} />TTS 생성</button>
    </header>
    <div className="gen-grid">
      <div className="gen-scenes">
        {setup.scenes.map((row, index) => <button key={row.id} aria-pressed={row.id === scene} onClick={() => choose(row)}>
          <span className="micro">{num(index + 1)} · {row.template}</span>
          <span>{row.caption || row.narration}</span>
        </button>)}
      </div>
      <div className="gen-beat-view">
        <div className="micro">BEAT TIMELINE {recorded.length > 0 && <small> · {PROFILES[setup.timeline.profile]}</small>}</div>
        <p>{selected.caption || selected.narration}</p>
        <ol>{beats.map((item, index) => <li key={item.beat_id || index}>
          {recorded.length > 0 ? <button className="text-link mono" onClick={() => seek(item.start)}>{clock(item.start)}–{clock(item.end)}</button> : <small className="mono">{num(index + 1)}</small>}
          <div><b>{item.visual || item.template || selected.template}</b><span>{item.text}</span></div>
        </li>)}</ol>
        {!beats.length && <p className="empty-small">렌더 후 단어 타이밍으로 나눈 비트가 표시됩니다.</p>}
        <div className="gen-material"><label>씬 소재<select aria-label="씬 소재" value={asset} onChange={(event) => setAsset(event.target.value)}>
          <option value="">소재 없음</option>
          {asset && !materials.some((item) => item.path === asset) && <option value={asset}>{asset}</option>}
          {materials.filter((item) => item.kind !== "audio").map((item) => <option key={item.path} value={item.path}>{item.name}</option>)}
        </select></label>
          <button className="button soft tiny" disabled={saving || busy} onClick={() => save({
            scene_id: scene, media_path: asset, ...(asset && !["media", "screen_focus", "split"].includes(selected.template) ? { template: "media" } : {}),
          }, "씬 소재를 저장했습니다.")}>소재 적용</button></div>
      </div>
    </div>
    <form className="gen-options" onSubmit={(event) => {
      event.preventDefault();
      save({
        profile: form.profile, caption_style: form.caption_style,
        ...(form.sfx === "custom" ? {} : { sfx: form.sfx }),
        bgm: form.bgm ? { path: form.bgm, gain_db: Number(form.gain), start: setup.bgm?.start || 0 } : null,
      }, "GEN 설정을 스토리보드에 저장했습니다.");
    }}>
      <label>렌더 프로필<select name="profile" value={form.profile} onChange={update}>{Object.entries(PROFILES).map(([key, value]) => <option key={key} value={key}>{value}</option>)}</select></label>
      <label>자막 스타일<select name="caption_style" value={form.caption_style} onChange={update}>{Object.entries(CAPTIONS).map(([key, value]) => <option key={key} value={key}>{value}</option>)}</select></label>
      <label>BGM<select name="bgm" value={form.bgm} onChange={update}><option value="">없음</option>
        {form.bgm && !materials.some((item) => item.path === form.bgm) && <option value={form.bgm}>{form.bgm}</option>}
        {materials.filter((item) => item.kind === "audio" && !item.path.startsWith("library:sfx/")).map((item) => <option key={item.path} value={item.path}>{item.name}</option>)}
      </select></label>
      <label>볼륨 (dB)<input name="gain" type="number" min="-60" max="6" step=".1" disabled={!form.bgm} value={form.gain} onChange={update} /></label>
      <label>효과음<select name="sfx" value={form.sfx} onChange={update}><option value="off">끄기</option><option value="auto">자동</option>{setup.sfx === "custom" && <option value="custom">직접 배치</option>}</select></label>
      <button className="button primary tiny" disabled={saving || busy}>설정 저장</button>
    </form>
    {error && <p role="alert" className="error-inline">{error}</p>}
  </section>;
}

export function TemplateGallery({ onClose, onBuild, busy }) {
  const [catalog, setCatalog] = useState({ templates: [], profiles: [] });
  const [profile, setProfile] = useState("shorts");
  const [template, setTemplate] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    api("/api/gen/gallery").then(setCatalog).catch((err) => setError(err.message));
  }, [busy]);
  const available = catalog.profiles.includes(profile);
  const href = (name, extension) => `/api/gen/gallery/${profile}/${encodeURIComponent(name)}.${extension}`;
  return <Modal title="템플릿 갤러리" onClose={onClose} wide>
    <div className="gallery-tools">
      <div className="tabs" role="tablist" aria-label="갤러리 비율">{["shorts", "longform"].map((key) =>
        <button key={key} role="tab" aria-selected={profile === key} onClick={() => { setProfile(key); setTemplate(""); }}>{PROFILES[key]}</button>)}</div>
      {!available && <button className="button primary tiny" onClick={onBuild} disabled={busy}>{busy ? "미리보기 생성 중" : "미리보기 생성"}</button>}
    </div>
    {template && <video className="gallery-player" controls autoPlay loop muted playsInline src={href(template, "mp4")} />}
    <div className="template-gallery">{catalog.templates.map((name) => <button key={name} disabled={!available} onClick={() => setTemplate(name)}>
      {available ? <img src={href(name, "png")} alt="" loading="lazy" /> : <Icon name="film" />}<span>{name}</span>
    </button>)}</div>
    {error && <p role="alert" className="error-inline">{error}</p>}
  </Modal>;
}
