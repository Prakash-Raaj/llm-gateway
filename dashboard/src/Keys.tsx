import { useCallback, useEffect, useState, type SubmitEvent } from "react";
import { createKey, listKeys, revokeKey, Unauthorized, updateKey } from "./api";
import { int } from "./format";
import { changes, DEFAULT_FORM, formFromKey, parseKeyForm, visibleKeys, type KeyFormValues } from "./keyForm";
import { Table } from "./Table";
import type { CreatedKey, KeyInfo, NewKey } from "./types";

type FormState = { mode: "create" } | { mode: "edit"; key: KeyInfo } | null;

const message = (e: unknown) => (e instanceof Error ? e.message : String(e));

// API keys: list, create (full key shown once), edit limits, revoke
export function Keys({ onLogout }: { onLogout: () => void }) {
  const [keys, setKeys] = useState<KeyInfo[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showRevoked, setShowRevoked] = useState(false);
  const [form, setForm] = useState<FormState>(null);
  const [created, setCreated] = useState<CreatedKey | null>(null);
  const [confirming, setConfirming] = useState<number | null>(null);

  // Run an API call; a 401 signs out, other errors show above the table
  const run = useCallback(async <T,>(call: () => Promise<T>): Promise<T | undefined> => {
    try {
      return await call();
    } catch (e) {
      if (e instanceof Unauthorized) onLogout();
      else throw e;
    }
  }, [onLogout]);

  const load = useCallback(async () => {
    setError(null);
    try {
      const list = await run(listKeys);
      if (list) setKeys(list);
    } catch (e) {
      setError(message(e));
    }
  }, [run]);

  useEffect(() => {
    load();
  }, [load]);

  async function save(next: Required<NewKey>) {
    if (form?.mode === "edit") {
      const body = changes(form.key, next);
      if (Object.keys(body).length > 0) await run(() => updateKey(form.key.id, body));
    } else {
      const key = await run(() => createKey(next));
      if (key) setCreated(key);
    }
    setForm(null);
    await load();
  }

  async function revoke(id: number) {
    setConfirming(null);
    try {
      await run(() => revokeKey(id));
    } catch (e) {
      setError(message(e));
    }
    await load();
  }

  const revokedCount = keys?.filter((k) => k.revoked_at).length ?? 0;

  return (
    <>
      <div className="toolbar">
        <label className="check">
          <input type="checkbox" checked={showRevoked} onChange={(e) => setShowRevoked(e.target.checked)} />
          Show revoked ({revokedCount})
        </label>
        <button onClick={() => { setCreated(null); setForm({ mode: "create" }); }} disabled={form !== null}>
          New key
        </button>
      </div>

      {created && <NewKeyNotice created={created} onDone={() => setCreated(null)} />}

      {form && (
        <KeyForm
          key={form.mode === "edit" ? form.key.id : "new"}
          title={form.mode === "edit" ? `Edit limits: ${form.key.name}` : "New API key"}
          initial={form.mode === "edit" ? formFromKey(form.key) : DEFAULT_FORM}
          editing={form.mode === "edit"}
          onSubmit={save}
          onCancel={() => setForm(null)}
        />
      )}

      <section>
        <h2>API keys</h2>
        {error && <p className="error" role="alert">{error}</p>}
        {!keys && !error && <p className="muted">Loading…</p>}
        {keys && (
          <Table rows={visibleKeys(keys, showRevoked)} empty="No active keys. Create one with New key." columns={[
            { label: "Name", value: (k) => <>{k.name} {k.revoked_at && <span className="tag">revoked</span>}</> },
            { label: "Prefix", value: (k) => <code>{k.key_prefix}…</code> },
            { label: "RPM limit", value: (k) => int(k.rpm_limit), numeric: true },
            { label: "TPM limit", value: (k) => int(k.tpm_limit), numeric: true },
            { label: "Semantic threshold", value: (k) => k.semantic_threshold ?? "default", numeric: true },
            { label: "Created", value: (k) => new Date(k.created_at).toLocaleDateString(undefined, { dateStyle: "medium" }) },
            { label: "Actions", value: (k) => k.revoked_at ? <span className="muted">—</span> : confirming === k.id ? (
              <span className="actions">
                <button className="danger small" onClick={() => revoke(k.id)}>Confirm revoke</button>
                <button className="secondary small" onClick={() => setConfirming(null)}>Cancel</button>
              </span>
            ) : (
              <span className="actions">
                <button className="secondary small" onClick={() => setForm({ mode: "edit", key: k })}
                        aria-label={`Edit ${k.name}`}>Edit</button>
                <button className="secondary small" onClick={() => setConfirming(k.id)}
                        aria-label={`Revoke ${k.name}`}>Revoke</button>
              </span>
            ) },
          ]} />
        )}
      </section>
    </>
  );
}

// Create or edit form; the name can't change after creation (the API has no rename)
function KeyForm({ title, initial, editing, onSubmit, onCancel }: {
  title: string;
  initial: KeyFormValues;
  editing: boolean;
  onSubmit: (key: Required<NewKey>) => Promise<void>;
  onCancel: () => void;
}) {
  const [values, setValues] = useState(initial);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const field = (name: keyof KeyFormValues) => ({
    id: `key-${name}`,
    value: values[name],
    onChange: (e: { target: { value: string } }) => setValues({ ...values, [name]: e.target.value }),
  });

  async function submit(e: SubmitEvent) {
    e.preventDefault();
    const parsed = parseKeyForm(values);
    if (!parsed.ok) return setError(parsed.error);
    setBusy(true);
    setError(null);
    try {
      await onSubmit(parsed.key);
    } catch (err) {
      setError(message(err)); // server-side validation, e.g. 422 from the API
      setBusy(false);
    }
  }

  return (
    <section>
      <form className="key-form" onSubmit={submit}>
        <h2>{title}</h2>
        <div className="fields">
          <label htmlFor="key-name">Name</label>
          <input {...field("name")} disabled={editing} autoFocus={!editing} placeholder="e.g. billing-service" />
          <label htmlFor="key-rpm">Requests per minute</label>
          <input {...field("rpm")} inputMode="numeric" autoFocus={editing} />
          <label htmlFor="key-tpm">Tokens per minute</label>
          <input {...field("tpm")} inputMode="numeric" />
          <label htmlFor="key-threshold">Semantic cache threshold</label>
          <input {...field("threshold")} inputMode="decimal" placeholder="default" aria-describedby="threshold-help" />
          <span />
          <span id="threshold-help" className="muted small">Empty uses the gateway default. Lower = more cache hits, more wrong answers.</span>
        </div>
        {error && <p className="error" role="alert">{error}</p>}
        <div className="actions">
          <button type="submit" disabled={busy}>{busy ? "Saving…" : editing ? "Save" : "Create key"}</button>
          <button type="button" className="secondary" onClick={onCancel}>Cancel</button>
        </div>
      </form>
    </section>
  );
}

// The only time the full key exists outside the client: the gateway stores just its hash
function NewKeyNotice({ created, onDone }: { created: CreatedKey; onDone: () => void }) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    await navigator.clipboard.writeText(created.key);
    setCopied(true);
  }
  return (
    <section className="new-key" role="status">
      <h2>Key created: {created.name}</h2>
      <p>Copy it now. The gateway keeps only a hash, so it can't be shown again.</p>
      <div className="actions">
        <code className="secret">{created.key}</code>
        <button onClick={copy}>{copied ? "Copied" : "Copy"}</button>
        <button className="secondary" onClick={onDone}>Done</button>
      </div>
    </section>
  );
}
