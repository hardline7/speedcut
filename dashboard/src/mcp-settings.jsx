import React, { useEffect, useState } from "react";
import { api } from "./model";

const levels = { read: "조회", edit: "제작·편집", publish: "제작·편집·업로드·공유" };
const tokenName = "SPEEDCUT_MCP_TOKEN";
const keysUrl = "/api/mcp/keys";

export function McpSettings() {
  const [catalog, setCatalog] = useState(null);
  const [label, setLabel] = useState("");
  const [permission, setPermission] = useState("read");
  const [issued, setIssued] = useState(null);
  const [client, setClient] = useState("codex");
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const endpoint = `${location.origin}/mcp`;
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
  async function copy(text, label) {
    try {
      await navigator.clipboard.writeText(text);
      setStatus(`${label}를 복사했습니다.`);
    } catch {
      setStatus("복사할 텍스트를 직접 선택해 주세요.");
    }
  }

  const setup = client === "codex"
    ? `[mcp_servers.speedcut]\nurl = "${endpoint}"\nbearer_token_env_var = "${tokenName}"`
    : JSON.stringify({ mcpServers: { speedcut: { type: "http", url: endpoint,
        headers: { Authorization: "Bearer ${SPEEDCUT_MCP_TOKEN}" } } } }, null, 2);

  return <section className="mcp-settings" aria-label="스피드컷 MCP 연결">
    <label className="mcp-url">MCP 서버 주소
      <span><input readOnly value={endpoint} /><button type="button" className="button soft"
        onClick={() => copy(endpoint, "서버 주소")}>복사</button></span>
    </label>
    {!catalog && !error && <p className="muted">연결 키를 불러오는 중입니다.</p>}
    {catalog?.enabled === false && <p className="muted">로그인이 설정된 스튜디오에서 연결 키를 발급할 수 있습니다.</p>}
    {catalog?.enabled && <>
      <form className="mcp-key-form" onSubmit={event => {
        event.preventDefault();
        void change(async () => {
          setIssued(await api(keysUrl, { label: label.trim(), permission }));
          setLabel("");
        });
      }}>
        <label>연결 이름<input placeholder="예: 내 Codex" value={label} maxLength={60}
          onChange={event => setLabel(event.target.value)} required /></label>
        <label>권한<select value={permission} onChange={event => setPermission(event.target.value)}>
          {Object.entries(levels).map(([value, name]) => <option key={value} value={value}>{name}</option>)}
        </select></label>
        <button className="button primary" disabled={busy || !label.trim()}>연결 키 만들기</button>
      </form>
      {issued && <label className="mcp-issued">연결 키 · 이 화면에서 한 번만 표시됩니다.
        <span><input aria-label="발급된 MCP 연결 키" readOnly value={issued.token} onFocus={event => event.target.select()} />
          <button type="button" className="button soft" onClick={() => copy(issued.token, "연결 키")}>복사</button></span>
      </label>}
      {catalog.keys.length > 0 && <ul className="mcp-key-list">
        {catalog.keys.map(key => <li key={key.id}><div><strong>{key.label}</strong>
          <small>{levels[key.permission]} · {new Date(key.expires_at).toLocaleDateString("ko-KR")} 만료</small></div>
          <button className="button soft" type="button" disabled={busy} onClick={() => void change(async () => {
            await api(`${keysUrl}/${key.id}/revoke`, {});
            if (issued?.id === key.id) setIssued(null);
          })}>키 해제</button></li>)}
      </ul>}
      <div className="mcp-config">
        <label>연결할 프로그램<select value={client} onChange={event => setClient(event.target.value)}>
          <option value="codex">Codex</option><option value="claude">Claude Code</option>
        </select></label>
        <button type="button" className="button soft" onClick={() => copy(setup, "설정")}>설정 복사</button>
        <small>연결 키를 <code>{tokenName}</code> 환경 변수에 넣고, 설정을 {client === "codex" ? "Codex의 config.toml" : "프로젝트의 .mcp.json"}에 추가하세요.</small>
        <pre aria-label="MCP 설정 예시">{setup}</pre>
      </div>
    </>}
    {status && <small role="status">{status}</small>}
    {error && <p role="alert" className="error-inline">{error}</p>}
  </section>;
}
