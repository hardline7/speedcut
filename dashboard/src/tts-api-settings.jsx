import React, { useEffect, useState } from "react";
import { api } from "./model";

const keysUrl = "/api/tts/keys";

export function TtsApiSettings() {
  const [catalog, setCatalog] = useState(null);
  const [label, setLabel] = useState("");
  const [issued, setIssued] = useState(null);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const endpoint = location.origin + "/api/tts/v1";
  const bgmEndpoint = location.origin + "/api/bgm/v1";
  const refresh = () => api(keysUrl).then(setCatalog);

  useEffect(() => { refresh().catch(reason => setError(reason.message)); }, []);

  async function change(task) {
    setBusy(true);
    setError("");
    setStatus("");
    try {
      await task();
      await refresh();
    } catch (reason) {
      setError(reason.message);
    } finally {
      setBusy(false);
    }
  }

  async function copy(value) {
    try {
      await navigator.clipboard.writeText(value);
      setStatus("복사했습니다.");
    } catch {
      setStatus("입력란에서 직접 복사해 주세요.");
    }
  }

  return <section className="mcp-settings" aria-label="TTS · BGM API">
    <label className="mcp-url">TTS API 주소
      <span><input readOnly value={endpoint} /><button type="button" className="button soft"
        onClick={() => copy(endpoint)}>복사</button></span>
    </label>
    <label className="mcp-url">BGM API 주소
      <span><input readOnly value={bgmEndpoint} /><button type="button" className="button soft"
        onClick={() => copy(bgmEndpoint)}>복사</button></span>
    </label>
    {!catalog && !error && <p className="muted">API 키를 불러오는 중입니다.</p>}
    {catalog?.enabled === false && <p className="muted">PC 워커를 사용하는 스튜디오에서 API 키를 발급할 수 있습니다.</p>}
    {catalog?.enabled && <>
      <form className="mcp-url" onSubmit={event => {
        event.preventDefault();
        void change(async () => {
          setIssued(await api(keysUrl, { label: label.trim() }));
          setLabel("");
        });
      }}>
        <label className="mcp-url">연결 이름
          <span><input placeholder="예: 외부 서비스명" value={label} maxLength={60}
            onChange={event => setLabel(event.target.value)} required />
          <button className="button primary" disabled={busy || !label.trim()}>키 발급</button></span>
        </label>
      </form>
      {issued && <label className="mcp-issued">발급된 키 · 이 화면에서 한 번만 표시합니다.
        <span><input readOnly value={issued.token} onFocus={event => event.target.select()} />
          <button type="button" className="button soft" onClick={() => copy(issued.token)}>복사</button></span>
      </label>}
      {catalog.keys.length > 0 && <ul className="mcp-key-list">
        {catalog.keys.map(key => <li key={key.id}><div><strong>{key.label}</strong>
          <small>{new Date(key.created_at).toLocaleDateString("ko-KR")} 발급</small></div>
          <button className="button soft" type="button" disabled={busy} onClick={() => void change(async () => {
            await api(keysUrl + "/" + key.id + "/revoke", {});
            if (issued?.id === key.id) setIssued(null);
          })}>키 해제</button></li>)}
      </ul>}
      <p className="muted">TTS와 BGM에 같은 키를 씁니다. HTTPS 요청에 <code>Authorization: Bearer &lt;API 키&gt;</code>를 넣으세요.</p>
      <p className="muted">각 API의 <code>POST /jobs</code>로 생성 요청을 보낸 뒤 <code>status_url</code>을 조회하세요.
        완료되면 <code>audio_url</code>에서 WAV 파일을 받을 수 있습니다.</p>
    </>}
    {status && <small role="status">{status}</small>}
    {error && <p role="alert" className="error-inline">{error}</p>}
  </section>;
}
