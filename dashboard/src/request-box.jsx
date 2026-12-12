import React, { useEffect, useRef, useState } from "react";
import { api } from "./model";

// 녹음 → 업로드 → 이 컴퓨터에서 받아쓰기. 결과 글을 돌려줍니다.
function useVoiceNote(onText) {
  const recorder = useRef(null);
  const mounted = useRef(true);
  const [state, setState] = useState("");   // "", "rec", "busy"
  const [error, setError] = useState("");
  useEffect(() => {
    mounted.current = true;
    const cancel = () => {
      const rec = recorder.current;
      if (rec?.state !== "recording") return;
      rec.onstop = null;
      rec.stop();
      rec.stream.getTracks().forEach(track => track.stop());
      if (mounted.current) setState("");
    };
    window.addEventListener("speedcut-panel-hidden", cancel);
    return () => {
      mounted.current = false;
      window.removeEventListener("speedcut-panel-hidden", cancel);
      cancel();
    };
  }, []);
  const start = async () => {
    setError("");
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (!mounted.current) { stream.getTracks().forEach(track => track.stop()); return; }
      const chunks = [];
      const rec = new MediaRecorder(stream);
      rec.ondataavailable = (event) => event.data.size && chunks.push(event.data);
      rec.onstop = async () => {
        stream.getTracks().forEach((track) => track.stop());
        setState("busy");
        try {
          const blob = new Blob(chunks, { type: rec.mimeType || "audio/webm" });
          const up = await api(`/api/uploads?filename=voice-note.webm`, undefined, {
            method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: blob });
          const result = await api("/api/film/transcribe", { token: up.token });
          if (mounted.current) onText(result.text);
        } catch (err) { if (mounted.current) setError(err.message); }
        finally { if (mounted.current) setState(""); }
      };
      recorder.current = rec; rec.start(); setState("rec");
    } catch (err) { setError("마이크를 쓸 수 없습니다. 브라우저의 마이크 권한을 확인해 주세요."); }
  };
  const stop = () => recorder.current?.state === "recording" && recorder.current.stop();
  return { state, error, start, stop };
}

export function RequestBox({ value, setValue, label, placeholder, examples, rows = 5, autoFocus = true, voiceHint = "녹음 내용을 글로 바꿉니다." }) {
  const note = useVoiceNote((text) => setValue((old) => (old ? `${old} ${text}` : text).slice(0, 2000)));
  return <div className="request-box">
    <textarea aria-label={label} rows={rows} maxLength={2000} value={value} placeholder={placeholder} onChange={(event) => setValue(event.target.value)} autoFocus={autoFocus} />
    <div className="request-tools">
      {note.state === "rec" ? <button type="button" className="button primary tiny" onClick={note.stop}>■ 녹음 끝내고 받아쓰기</button>
        : <button type="button" className="button soft tiny" disabled={note.state === "busy"} onClick={note.start}>
          🎤 {note.state === "busy" ? "받아쓰는 중…" : "말로 입력"}</button>}
      <small className="muted">{voiceHint}</small>
    </div>
    {note.error && <div className="error-inline">{note.error}</div>}
    {examples?.length > 0 && <div className="request-examples">{examples.map((text) =>
      <button type="button" key={text} className="button soft tiny" onClick={() => setValue(text)}>{text}</button>)}</div>}
  </div>;
}

