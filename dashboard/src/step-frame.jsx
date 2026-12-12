import React from "react";
import { Icon, Modal } from "./widgets";

export function StepFrame({ title, page, onClose, headerActions, children }) {
  if (!page) return <Modal title={title} onClose={onClose} large headerActions={headerActions}>{children}</Modal>;
  return <main className="film-step-page">
    <header className="film-step-page-head">
      <div>
        <button type="button" className="button soft tiny" onClick={onClose}><Icon name="chevron" size={14} />제작으로 돌아가기</button>
        <h1>{title}</h1>
      </div>
      {headerActions && <div className="film-step-page-actions">{headerActions}</div>}
    </header>
    <div className="panel film-step-page-body">{children}</div>
  </main>;
}
