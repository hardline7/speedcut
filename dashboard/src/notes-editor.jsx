import React, { useEffect, useRef } from "react";
import DOMPurify from "dompurify";
import editorStyles from "./notes-editor.css?inline";

const RASTER = /^data:image\/(?:png|jpe?g|gif|webp|avif|bmp);base64,/i;
const IMAGE_LIMIT = 5 * 1024 * 1024;
const CONTENT_LIMIT = 8 * 1024 * 1024;
const CSS_LAYOUT = /^(?:background-color|color|display|position|box-sizing|aspect-ratio|(?:min-|max-)?(?:width|height)|(?:margin|padding|inset|border(?!-image)|gap|row-gap|column-gap|align|justify|place|grid|flex|float|clear|line-height|white-space|word-break|overflow-wrap|vertical-align|font|text|letter-spacing|list-style-type|table-layout|border-collapse|border-spacing|column-count|transform)(?:-|$))/;

function urlFor(value, base, image) {
  if (image && RASTER.test(value || "")) return value;
  try {
    const url = new URL(value, base);
    if (!value || url.username || url.password) return "";
    if (image) return /^https?:$/.test(url.protocol) && url.origin !== location.origin ? url.href : "";
    return /^(https?|mailto|tel):$/.test(url.protocol) ? url.href : "";
  } catch {
    return "";
  }
}

function cleanMarkup(html, base) {
  const fragment = DOMPurify.sanitize(html, {
    USE_PROFILES: { html: true },
    RETURN_DOM_FRAGMENT: true,
    FORBID_TAGS: ["script", "style", "form", "input", "button", "select", "textarea", "audio", "video", "source",
      "iframe", "object", "embed", "base", "meta", "link", "template", "canvas", "map", "area"],
    FORBID_ATTR: ["srcset", "background", "poster", "autofocus", "contenteditable", "ping", "download", "target", "tabindex", "name"],
    ALLOW_DATA_ATTR: false,
    SANITIZE_NAMED_PROPS: true,
  });
  for (const element of fragment.querySelectorAll("[style]")) {
    const { style } = element;
    for (const key of Array.from(style)) {
      if (!CSS_LAYOUT.test(key) || /\b(?:url|src|image-set)\s*\(/i.test(style.getPropertyValue(key))) style.removeProperty(key);
    }
    if (["fixed", "sticky"].includes(style.position)) style.removeProperty("position");
  }
  for (const link of fragment.querySelectorAll("a[href]")) {
    const url = urlFor(link.getAttribute("href"), base, false);
    if (url) link.setAttribute("href", url);
    else link.removeAttribute("href");
  }
  for (const image of fragment.querySelectorAll("img")) {
    const url = urlFor(image.getAttribute("src"), base, true);
    if (url) {
      image.setAttribute("src", url);
      image.setAttribute("referrerpolicy", "no-referrer");
    } else image.removeAttribute("src");
  }
  return fragment;
}

async function clipboardFragment(doc, data) {
  const clipHTML = data.getData("text/html");
  const plain = data.getData("text/plain");
  if (new Blob([clipHTML || plain]).size > CONTENT_LIMIT) throw new Error("붙여넣을 내용은 8MB까지 넣을 수 있습니다.");
  const html = clipHTML.replace(/^Version:[\s\S]*?(?=<html\b)/i, "");
  const base = clipHTML.match(/^SourceURL:\s*(https?:\/\/[^\r\n]+)/im)?.[1]?.trim();
  const fragment = html ? doc.importNode(cleanMarkup(html, base), true) : doc.createDocumentFragment();
  const files = Array.from(data.files).filter((file) => /^image\/(?:png|jpe?g|gif|webp|avif|bmp)$/.test(file.type));
  if (files.length && !fragment.querySelector("img[src]")) {
    const placeholders = [...fragment.querySelectorAll("img:not([src])")];
    for (const file of files) {
      if (file.size > IMAGE_LIMIT) throw new Error("클립보드 이미지는 한 장에 5MB까지 넣을 수 있습니다.");
      const url = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result);
        reader.onerror = () => reject(new Error("클립보드 이미지를 읽을 수 없습니다."));
        reader.readAsDataURL(file);
      });
      const placeholder = placeholders.shift();
      const image = placeholder || doc.createElement("img");
      image.setAttribute("src", url);
      if (!placeholder) fragment.append(image);
    }
  }
  if (fragment.childNodes.length) return fragment;
  if (plain) {
    const paragraph = doc.createElement("div");
    paragraph.style.whiteSpace = "pre-wrap";
    paragraph.textContent = plain;
    fragment.append(paragraph);
  }
  return fragment;
}

function selectionRange(root, selection) {
  const snapshot = selection.getComposedRanges?.({ shadowRoots: [root] })?.[0];
  if (snapshot) {
    const range = document.createRange();
    range.setStart(snapshot.startContainer, snapshot.startOffset);
    range.setEnd(snapshot.endContainer, snapshot.endOffset);
    return range;
  }
  return selection.rangeCount ? selection.getRangeAt(0).cloneRange() : null;
}

function insert(doc, editor, selection, range, contents) {
  if (!range || !editor.contains(range.commonAncestorContainer)) {
    range = doc.createRange();
    range.selectNodeContents(editor);
    range.collapse(false);
  }
  editor.focus();
  selection.removeAllRanges();
  selection.addRange(range);
  const markup = doc.createElement("div");
  markup.append(contents);
  if (!doc.execCommand("insertHTML", false, markup.innerHTML)) {
    const tail = markup.lastChild;
    const replacement = doc.createDocumentFragment();
    replacement.append(...markup.childNodes);
    range.deleteContents();
    range.insertNode(replacement);
    if (tail) range.setStartAfter(tail);
    range.collapse(true);
    selection.removeAllRanges();
    selection.addRange(range);
  }
}

export function RichNoteEditor({ html, disabled, onChange, onSave, onError }) {
  const host = useRef(null);
  const content = useRef(null);
  const latest = useRef({});
  latest.current = { html, disabled, onChange, onSave, onError };

  useEffect(() => {
    const element = host.current;
    if (!element) return;
    const doc = element.ownerDocument;
    const root = element.shadowRoot || element.attachShadow({ mode: "open", delegatesFocus: true });
    const stylesheet = doc.createElement("style");
    stylesheet.textContent = editorStyles;
    const editor = doc.createElement("div");
    editor.id = "note-editor";
    editor.setAttribute("role", "textbox");
    editor.setAttribute("aria-label", "메모 내용");
    editor.setAttribute("aria-multiline", "true");
    editor.dataset.placeholder = "여기에 웹에서 복사한 내용을 붙여넣거나 글을 입력하세요.";
    editor.contentEditable = String(!latest.current.disabled);
    editor.append(cleanMarkup(latest.current.html));
    root.replaceChildren(stylesheet, editor);
    content.current = editor;
    if (!latest.current.disabled) editor.focus();
    const listeners = new AbortController();
    const options = { signal: listeners.signal };
    const changed = () => latest.current.onChange(editor.innerHTML);
    const transfer = async (event, data) => {
      event.preventDefault();
      if (!data || latest.current.disabled) return;
      const selection = root.getSelection?.() || doc.getSelection();
      try {
        const range = selectionRange(root, selection);
        const fragment = await clipboardFragment(doc, data);
        if (!editor.isConnected || latest.current.disabled || !fragment.childNodes.length) return;
        insert(doc, editor, selection, range, fragment);
        changed();
      } catch (error) {
        latest.current.onError(error.message);
      }
    };
    editor.addEventListener("input", changed, options);
    editor.addEventListener("paste", (event) => transfer(event, event.clipboardData), options);
    editor.addEventListener("drop", (event) => transfer(event, event.dataTransfer), options);
    editor.addEventListener("click", (event) => {
      const anchor = event.target.closest?.("a[href]");
      if (!anchor) return;
      event.preventDefault();
      const url = urlFor(anchor.getAttribute("href"), undefined, false);
      if (url && (event.ctrlKey || event.metaKey)) window.open(url, "_blank", "noopener,noreferrer");
    }, options);
    editor.addEventListener("keydown", (event) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") {
        event.preventDefault();
        latest.current.onSave();
      }
    }, options);
    return () => {
      listeners.abort();
      content.current = null;
    };
  }, []);
  useEffect(() => {
    if (content.current) content.current.contentEditable = String(!disabled);
  }, [disabled]);

  return <div className="notes-editor-surface" tabIndex={disabled ? -1 : 0} ref={host} />;
}
