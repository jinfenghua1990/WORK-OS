import { CloudUploadOutlined, FileOutlined } from "@ant-design/icons";
import { Alert, Button, Modal } from "antd";
import { useEffect, useRef, useState, type ReactNode } from "react";

type DropProps = {
  accept?: string;
  multiple?: boolean;
  disabled?: boolean;
  files?: File[];
  onFiles: (files: File[]) => void;
};

function accepts(file: File, accept?: string): boolean {
  if (!accept) return true;
  const name = file.name.toLowerCase();
  const type = file.type.toLowerCase();
  return accept.split(",").map(s => s.trim().toLowerCase()).filter(Boolean).some(s =>
    s.startsWith(".") ? name.endsWith(s) :
    s.endsWith("/*") ? type.startsWith(s.slice(0, -1)) : type === s
  );
}

/** The focused zone handles clipboard files only; ordinary text paste remains untouched. */
export function FileDropZone({ accept, multiple = false, disabled = false, files, onFiles }: DropProps) {
  const input = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const [error, setError] = useState("");
  const receive = (incoming: File[]) => {
    if (disabled || incoming.length === 0) return;
    if (!multiple && incoming.length > 1) { setError("此入口一次只能导入一个文件"); return; }
    if (incoming.some(file => !file.size || !accepts(file, accept))) {
      setError("文件为空或格式不符合要求" + (accept ? "：" + accept : "")); return;
    }
    setError("");
    onFiles(incoming);
  };
  return <div className="wos-upload-wrap">
    <div role="group" aria-label="文件上传区域，支持拖入与粘贴" tabIndex={disabled ? -1 : 0}
      className={"wos-upload-zone" + (dragging ? " is-dragging" : "") + (disabled ? " is-disabled" : "")}
      onDragOver={event => { if (event.dataTransfer.types.includes("Files")) { event.preventDefault(); event.dataTransfer.dropEffect = disabled ? "none" : "copy"; if (!disabled) setDragging(true); } }}
      onDragLeave={event => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setDragging(false); }}
      onDrop={event => { event.preventDefault(); event.stopPropagation(); setDragging(false); receive(Array.from(event.dataTransfer.files)); }}
      onPaste={event => { const pasted = Array.from(event.clipboardData.files); if (pasted.length) { event.preventDefault(); event.stopPropagation(); receive(pasted); } }}>
      <input ref={input} type="file" hidden accept={accept} multiple={multiple} disabled={disabled}
        onChange={event => { const selected = Array.from(event.target.files ?? []); event.target.value = ""; receive(selected); }} />
      <CloudUploadOutlined className="wos-upload-icon" />
      <strong>将文件拖入此处</strong>
      <span>点击此区域后按 Ctrl+V（Mac：⌘V）粘贴文件或截图</span>
      <Button htmlType="button" disabled={disabled} onClick={() => input.current?.click()}>选择文件</Button>
      <small>{accept ? "支持 " + accept : "支持原件附件"} · {multiple ? "可选择多个文件" : "每次选择一个文件"}</small>
    </div>
    {error && <Alert showIcon type="error" message={error}/>}
    {!!files?.length && <div className="wos-upload-files">{files.map((file, i) => <div key={i}><FileOutlined/> <span title={file.name}>{file.name}</span><small>{Math.ceil(file.size / 1024)} KB</small></div>)}</div>}
  </div>;
}

type DialogProps = Omit<DropProps, "files" | "onFiles"> & {
  title: string;
  primary?: boolean;
  children?: ReactNode;
  onFiles: (files: File[]) => void | Promise<void>;
};

/** Dedicated centered picker; no file leaves the browser before confirmation. */
export function FileUploadButton({ title, accept, multiple, disabled, primary, children, onFiles }: DialogProps) {
  const [open, setOpen] = useState(false);
  const [files, setFiles] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const lock = useRef(false);
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (open) root.current?.querySelector<HTMLElement>(".wos-upload-zone")?.focus();
  }, [open]);
  async function submit() {
    if (!files.length || lock.current || disabled) return;
    lock.current = true;
    setBusy(true);
    setError("");
    try { await onFiles(files); setOpen(false); setFiles([]); }
    catch (e) { setError(e instanceof Error ? e.message : "上传失败"); }
    finally { lock.current = false; setBusy(false); }
  }
  return <>
    <button type="button" className={"btn" + (primary ? " btn-primary" : "")} disabled={disabled || busy}
      onClick={() => { setFiles([]); setError(""); setOpen(true); }}><CloudUploadOutlined/> {children ?? title}</button>
    <Modal centered open={open} title={title} width={520} okText="确认上传" cancelText="取消"
      confirmLoading={busy} okButtonProps={{disabled: !files.length || disabled}} cancelButtonProps={{disabled:busy}}
      closable={!busy} maskClosable={!busy} keyboard={!busy} onCancel={() => { if (!busy) setOpen(false); }}
      onOk={() => void submit()} afterOpenChange={value => { if (value) root.current?.querySelector<HTMLElement>(".wos-upload-zone")?.focus(); }}>
      <div ref={root}>
        <FileDropZone accept={accept} multiple={multiple} disabled={disabled || busy} files={files} onFiles={setFiles}/>
        {files.length > 0 && <Button type="link" htmlType="button" disabled={busy} onClick={() => setFiles([])}>清空选择</Button>}
        {error && <Alert showIcon type="error" message={error}/>}
      </div>
    </Modal>
  </>;
}
