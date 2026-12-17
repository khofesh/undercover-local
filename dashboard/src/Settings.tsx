import { useState } from "react";
import { api, type SettingMeta, type Settings as SettingsData } from "./api";
import { ConfirmDialog } from "./ConfirmDialog";
import { label } from "./format";
import { useData } from "./hooks";
import { PageHeader } from "./PageHeader";
import { useHandler } from "./session";
import { applyTheme, storedTheme, type ThemeChoice } from "./theme";

interface PendingSave {
  key: string;
  label: string;
  value: unknown;
}

const SETTING_LABELS: Record<string, string> = {
  approval_limit: "Approval limit",
  objectives: "Objectives",
  noise: "Noise",
  tolerance: "Tolerance",
  spending_limit: "Spending limit per round",
  evaluation_concurrency: "Evaluation concurrency",
};

function LastChanged({ meta }: Readonly<{ meta: SettingMeta | undefined }>) {
  if (!meta) return null;
  return (
    <p className="muted small">
      Last changed by {meta.updated_by} on{" "}
      <span className="mono">{meta.updated_at}</span>
    </p>
  );
}

function NumberSetting({
  name,
  title,
  value,
  canEdit,
  meta,
  onSave,
  step = "0.01",
  min = 0,
  max,
}: Readonly<{
  name: string;
  title: string;
  value: number;
  canEdit: boolean;
  meta: SettingMeta | undefined;
  onSave: (name: string, value: number) => void;
  step?: string;
  min?: number;
  max?: number;
}>) {
  const [draft, setDraft] = useState(String(value));
  const parsed = Number(draft);
  const valid = draft.trim() !== "" && Number.isFinite(parsed);
  return (
    <section className="panel" aria-label={`${title} panel`}>
      <h2>{title}</h2>
      <div className="setting-row">
        <label>
          {title}
          <input
            type="number"
            aria-label={title}
            value={draft}
            min={min}
            max={max}
            step={step}
            disabled={!canEdit}
            onChange={(event) => {
              setDraft(event.target.value);
            }}
          />
        </label>
        {canEdit && (
          <button
            type="button"
            disabled={!valid || parsed === value}
            onClick={() => {
              onSave(name, parsed);
            }}
          >
            Save
          </button>
        )}
      </div>
      <LastChanged meta={meta} />
    </section>
  );
}

function GroupSetting({
  name,
  title,
  fields,
  value,
  canEdit,
  meta,
  onSave,
}: Readonly<{
  name: string;
  title: string;
  fields: { key: string; label: string }[];
  value: Record<string, number>;
  canEdit: boolean;
  meta: SettingMeta | undefined;
  onSave: (name: string, value: Record<string, number>) => void;
}>) {
  const [draft, setDraft] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      fields.map((field) => [field.key, String(value[field.key])]),
    ),
  );
  const parsed = Object.fromEntries(
    fields.map((field) => [field.key, Number(draft[field.key])]),
  ) as Record<string, number>;
  const valid = fields.every(
    (field) => draft[field.key] !== "" && Number.isFinite(parsed[field.key]),
  );
  const unchanged = fields.every(
    (field) => parsed[field.key] === value[field.key],
  );
  return (
    <section className="panel" aria-label={`${title} panel`}>
      <h2>{title}</h2>
      <div className="setting-grid">
        {fields.map((field) => (
          <label key={field.key}>
            {field.label}
            <input
              type="number"
              aria-label={field.label}
              step="0.01"
              min="0"
              value={draft[field.key] ?? ""}
              disabled={!canEdit}
              onChange={(event) => {
                setDraft((current) => ({
                  ...current,
                  [field.key]: event.target.value,
                }));
              }}
            />
          </label>
        ))}
      </div>
      {canEdit && (
        <button
          type="button"
          disabled={!valid || unchanged}
          onClick={() => {
            onSave(name, parsed);
          }}
        >
          Save
        </button>
      )}
      <LastChanged meta={meta} />
    </section>
  );
}

function ModelsPanel({ settings }: Readonly<{ settings: SettingsData }>) {
  return (
    <section className="panel" aria-label="Allowed models panel">
      <h2>Allowed models</h2>
      <p className="muted">
        Read only from the data files. Prices are in US dollars per million
        tokens.
      </p>
      <table>
        <thead>
          <tr>
            <th>Model</th>
            <th>Reasoning efforts</th>
            <th className="right">Input price (USD per million tokens)</th>
            <th className="right">Output price (USD per million tokens)</th>
          </tr>
        </thead>
        <tbody>
          {settings.models.map((model) => (
            <tr key={model.model}>
              <td className="mono">{model.model}</td>
              <td>{model.reasoning_efforts.join(", ")}</td>
              <td className="right mono">${model.input_price.toFixed(2)}</td>
              <td className="right mono">${model.output_price.toFixed(2)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

function AppearancePanel() {
  const [theme, setTheme] = useState<ThemeChoice>(storedTheme);
  return (
    <section className="panel" aria-label="Appearance panel">
      <h2>Appearance</h2>
      <label>
        Appearance
        <select
          aria-label="Appearance"
          value={theme}
          onChange={(event) => {
            const choice = event.target.value as ThemeChoice;
            setTheme(choice);
            applyTheme(choice);
          }}
        >
          <option value="system">Same as computer</option>
          <option value="light">Light</option>
          <option value="dark">Dark</option>
        </select>
      </label>
      <p className="muted small">
        Saved in this browser and applied to every page.
      </p>
    </section>
  );
}

const OBJECTIVE_FIELDS = [
  { key: "accuracy", label: "Accuracy floor" },
  { key: "grade", label: "Grade floor" },
];

const RATIO_FIELDS = [
  { key: "accuracy", label: "Accuracy noise" },
  { key: "grade", label: "Grade noise" },
  { key: "cost_per_claim", label: "Cost per claim noise" },
  { key: "seconds_per_claim", label: "Time per claim noise" },
];

const TOLERANCE_FIELDS = [
  { key: "accuracy", label: "Accuracy tolerance" },
  { key: "grade", label: "Grade tolerance" },
  { key: "cost_per_claim", label: "Cost per claim tolerance" },
  { key: "seconds_per_claim", label: "Time per claim tolerance" },
];

function SettingPanels({
  settings,
  canEdit,
  onSave,
}: Readonly<{
  settings: SettingsData;
  canEdit: boolean;
  onSave: (key: string, value: unknown) => void;
}>) {
  const objectives: Record<string, number> = { ...settings.objectives };
  const noise: Record<string, number> = { ...settings.noise };
  const tolerance: Record<string, number> = { ...settings.tolerance };
  return (
    <>
      <NumberSetting
        key={`approval-${settings.updated.approval_limit.updated_at}`}
        name="approval_limit"
        title="Approval limit"
        value={settings.approval_limit}
        canEdit={canEdit}
        meta={settings.updated.approval_limit}
        onSave={onSave}
      />
      <GroupSetting
        key={`objectives-${settings.updated.objectives.updated_at}`}
        name="objectives"
        title="Objectives"
        fields={OBJECTIVE_FIELDS}
        value={objectives}
        canEdit={canEdit}
        meta={settings.updated.objectives}
        onSave={onSave}
      />
      <GroupSetting
        key={`noise-${settings.updated.noise.updated_at}`}
        name="noise"
        title="Noise"
        fields={RATIO_FIELDS}
        value={noise}
        canEdit={canEdit}
        meta={settings.updated.noise}
        onSave={onSave}
      />
      <GroupSetting
        key={`tolerance-${settings.updated.tolerance.updated_at}`}
        name="tolerance"
        title="Tolerance"
        fields={TOLERANCE_FIELDS}
        value={tolerance}
        canEdit={canEdit}
        meta={settings.updated.tolerance}
        onSave={onSave}
      />
      <NumberSetting
        key={`spending-${settings.updated.spending_limit.updated_at}`}
        name="spending_limit"
        title="Spending limit per round"
        value={settings.spending_limit}
        canEdit={canEdit}
        meta={settings.updated.spending_limit}
        onSave={onSave}
      />
      <NumberSetting
        key={`concurrency-${settings.updated.evaluation_concurrency.updated_at}`}
        name="evaluation_concurrency"
        title="Evaluation concurrency"
        value={settings.evaluation_concurrency}
        canEdit={canEdit}
        meta={settings.updated.evaluation_concurrency}
        onSave={onSave}
        step="1"
        min={1}
        max={25}
      />
    </>
  );
}

function SettingsForm({
  settings,
  reload,
}: Readonly<{ settings: SettingsData; reload: () => void }>) {
  const handler = useHandler();
  const [pending, setPending] = useState<PendingSave>();
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string>();
  const canEdit = handler.can_approve_over_limit;

  const requestSave = (key: string, value: unknown) => {
    setSaveError(undefined);
    setPending({ key, label: SETTING_LABELS[key], value });
  };
  const confirmSave = () => {
    if (!pending) return;
    setSaving(true);
    api
      .updateSetting(pending.key, pending.value)
      .then(() => {
        setPending(undefined);
        setSaving(false);
        reload();
      })
      .catch((reason: unknown) => {
        setSaving(false);
        setSaveError(String(reason));
      });
  };

  return (
    <>
      <PageHeader
        title="Settings"
        description="The rules the platform and the improver work to. Changes are recorded with who made them and when."
      />
      {!canEdit && (
        <p className="notice">
          {handler.name} cannot change settings. Only a handler who can sign off
          payouts over the limit can change them.
        </p>
      )}
      {saveError && <p className="alert">{saveError}</p>}
      <SettingPanels
        settings={settings}
        canEdit={canEdit}
        onSave={requestSave}
      />
      <ModelsPanel settings={settings} />
      <AppearancePanel />
      <section className="panel" aria-label="Settings history panel">
        <h2>Change history</h2>
        {settings.history.length === 0 ? (
          <>
            <p className="muted">No settings have been changed yet.</p>
            <p className="muted">
              Change a setting above to add a record here.
            </p>
          </>
        ) : (
          <table>
            <thead>
              <tr>
                <th>Setting</th>
                <th>From</th>
                <th>To</th>
                <th>Changed by</th>
                <th>When</th>
              </tr>
            </thead>
            <tbody>
              {settings.history.map((change, index) => (
                <tr key={`${change.key}-${String(index)}`}>
                  <td>{label(change.key)}</td>
                  <td className="mono">{JSON.stringify(change.old_value)}</td>
                  <td className="mono">{JSON.stringify(change.new_value)}</td>
                  <td>{change.updated_by}</td>
                  <td className="mono">{change.updated_at}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
      {pending && (
        <ConfirmDialog
          title={`Change ${pending.label}?`}
          message={`Save the new ${pending.label.toLowerCase()}? The change applies to future work and is recorded with your name and the time.`}
          confirmLabel="Save change"
          busy={saving}
          onConfirm={confirmSave}
          onCancel={() => {
            setPending(undefined);
          }}
        />
      )}
    </>
  );
}

export function Settings() {
  const { data: settings, error, reload } = useData(api.getSettings);
  if (error) {
    return (
      <>
        <PageHeader
          title="Settings"
          description="The rules the platform and the improver work to. Changes are recorded with who made them and when."
        />
        <p className="alert">{error}</p>
        <button type="button" onClick={reload}>
          Try again
        </button>
      </>
    );
  }
  if (!settings) {
    return (
      <>
        <PageHeader
          title="Settings"
          description="The rules the platform and the improver work to. Changes are recorded with who made them and when."
        />
        <p className="muted">Loading settings</p>
      </>
    );
  }
  return <SettingsForm settings={settings} reload={reload} />;
}
