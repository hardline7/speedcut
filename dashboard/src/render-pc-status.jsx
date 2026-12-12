import React, { useEffect, useState } from "react";
import { api } from "./model";

const labels = {
  checking: "확인 중",
  online: "연결됨",
  offline: "연결 끊김",
  unconfigured: "미설정",
  unknown: "확인 불가",
};

const contactTime = new Intl.DateTimeFormat("ko-KR", {
  timeZone: "Asia/Seoul", month: "numeric", day: "numeric",
  hour: "2-digit", minute: "2-digit", second: "2-digit",
});

export function RenderPcStatus() {
  const [status, setStatus] = useState({ state: "checking" });

  useEffect(() => {
    const controller = new AbortController();
    let timer;

    async function refresh() {
      try {
        const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(8000)]);
        const result = await api("/api/render-pc/status", undefined, { cache: "no-store", signal });
        if (!controller.signal.aborted) setStatus(result);
      } catch {
        if (!controller.signal.aborted) setStatus({ state: "unknown" });
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(refresh, 20000);
      }
    }

    refresh();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, []);

  const { state, online_count: count, last_seen: lastSeen } = status;
  const label = labels[state] || labels.unknown;
  const tooltip = lastSeen
    ? `마지막 응답 ${contactTime.format(new Date(lastSeen))} (한국 시간)`
    : state === "offline" ? "등록된 렌더 PC의 응답을 기다리고 있습니다." : undefined;

  return <span className={`render-pc-status ${state}`} role="status" title={tooltip}>
    <i aria-hidden="true" />
    <span>렌더 PC <strong>{label}{count > 1 && ` ${count}대`}</strong></span>
  </span>;
}
