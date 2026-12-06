import { useEffect, useState } from 'react';
import { Check, X } from 'lucide-react';
import type { Job } from '../api';

type StepDef = { id: string; label: string };

function stepsForJob(job: Job | null): StepDef[] {
  if (!job) return [];
  if (job.type === 'translate') {
    return [
      { id: 'prepare', label: 'Prepare' },
      { id: 'translate', label: 'Translate' },
      { id: 'typeset', label: 'Typeset' },
    ];
  }
  if (job.type === 'detect-text') {
    return [
      { id: 'detect', label: 'Detect' },
      { id: 'clean', label: 'Clean' },
    ];
  }
  if (job.type === 'detect-bubbles') {
    return [{ id: 'detect', label: 'Detect' }];
  }
  if (job.type === 'process' || job.type === 'scan-detect') {
    return [
      { id: 'detect', label: 'Detect' },
      { id: 'clean', label: 'Clean' },
    ];
  }
  return [];
}

function activeStepIndex(job: Job | null, steps: StepDef[]): number {
  if (!job || steps.length === 0) return -1;
  const phase = (job.phase || job.stage || '').toLowerCase();
  if (job.type === 'translate') {
    if (phase === 'done') return steps.length;
    if ((job.itemTotal ?? 0) > 0) return 1;
    return 0;
  }
  if (phase === 'done') return steps.length;
  if (phase === 'clean' || phase === 'inpaint') return steps.findIndex(s => s.id === 'clean');
  if (phase === 'ocr') return Math.max(0, steps.findIndex(s => s.id === 'detect'));
  return 0;
}

export function formatLiveCounter(job: Job | null): string | null {
  if (!job) return null;
  const total = typeof job.itemTotal === 'number' ? job.itemTotal : 0;
  if (total <= 0) return null;
  const current = Math.max(0, Math.min(total, typeof job.itemCurrent === 'number' ? job.itemCurrent : 0));
  const unit = job.itemUnit || 'bubble';
  return `${current} / ${total} ${unit}`;
}

export function LiveProgressDock({
  job,
  operationMessage,
  operationProgress,
  onCancel,
}: {
  job: Job | null;
  operationMessage: string | null;
  operationProgress?: number;
  onCancel?: () => void;
}) {
  const [nowMs, setNowMs] = useState(() => Date.now());
  const active = Boolean(job || operationMessage);

  useEffect(() => {
    if (!active) return;
    setNowMs(Date.now());
    const id = setInterval(() => setNowMs(Date.now()), 250);
    return () => clearInterval(id);
  }, [active, job?.id]);

  if (!active) return null;

  const rawProgress =
    job && typeof job.progress === 'number' && Number.isFinite(job.progress)
      ? Math.max(0, Math.min(1, job.progress))
      : typeof operationProgress === 'number' && Number.isFinite(operationProgress)
        ? Math.max(0, Math.min(1, operationProgress))
        : null;

  const indeterminate = rawProgress === null || (rawProgress <= 0.01 && !job?.itemTotal);
  const pct = rawProgress === null ? null : Math.round(rawProgress * 100);
  const counterLabel = formatLiveCounter(job);
  const pageCurrent = job?.pageCurrent && job.pageCurrent > 0 ? job.pageCurrent : null;
  const pageTotal = job?.pageTotal && job.pageTotal > 1 ? job.pageTotal : null;
  const steps = stepsForJob(job);
  const currentStepIdx = activeStepIndex(job, steps);

  const primaryTitle =
    job?.phaseLabel?.trim() ||
    operationMessage?.replace(/…$/, '').trim() ||
    'Processing…';

  const elapsedSec =
    job?.startedAt && nowMs >= job.startedAt
      ? (nowMs - job.startedAt) / 1000
      : null;

  const ariaSummary = [
    primaryTitle,
    counterLabel,
    pageCurrent && pageTotal ? `Page ${pageCurrent} of ${pageTotal}` : null,
    pct !== null ? `${pct}%` : null,
  ]
    .filter(Boolean)
    .join(' · ');

  return (
    <div
      className="hf-progress-backdrop"
      role="presentation"
      onPointerDown={e => e.stopPropagation()}
    >
      <aside
        className="hf-progress-dock is-centered"
        role="dialog"
        aria-modal="false"
        aria-label="Live pipeline progress"
      >
        <div className="hf-progress-head">
          <div className="hf-progress-title-block">
            <div className="hf-progress-title-wrap">
              <span className="hf-progress-pulse" aria-hidden="true" />
              <span className="hf-progress-title" role="status" aria-atomic="true">
                {primaryTitle}
              </span>
            </div>
            {(job?.engineLabel || (pageCurrent && pageTotal)) && (
              <div className="hf-progress-subline">
                {job?.engineLabel && <span className="hf-progress-engine">{job.engineLabel}</span>}
                {job?.engineLabel && pageCurrent && pageTotal && <span aria-hidden="true">·</span>}
                {pageCurrent && pageTotal && (
                  <span className="hf-progress-page">
                    Page {pageCurrent}/{pageTotal}
                  </span>
                )}
              </div>
            )}
          </div>

          <div className="hf-progress-badges">
            {counterLabel && (
              <span className="hf-progress-counter" title="Active item progress">
                {counterLabel}
              </span>
            )}
            <span className="hf-progress-pct">
              {indeterminate ? '···' : `${pct}%`}
            </span>
          </div>
        </div>

        {steps.length > 0 && (
          <div className="hf-progress-steps" aria-label="Pipeline stages">
            {steps.map((step, idx) => {
              const isDone = currentStepIdx > idx;
              const isActive = currentStepIdx === idx;
              return (
                <div
                  key={step.id}
                  className={`hf-progress-step-item ${isDone ? 'is-done' : isActive ? 'is-active' : ''}`}
                >
                  <span className={`hf-progress-step ${isDone ? 'is-done' : isActive ? 'is-active' : ''}`}>
                    {isDone ? (
                      <Check size={12} strokeWidth={2.2} aria-hidden="true" />
                    ) : (
                      <span className="hf-progress-step-dot" aria-hidden="true" />
                    )}
                    <span>{step.label}</span>
                  </span>
                  {idx < steps.length - 1 && (
                    <span className={`hf-progress-step-line ${isDone ? 'is-done' : ''}`} aria-hidden="true" />
                  )}
                </div>
              );
            })}
          </div>
        )}

        <div className="hf-progress-track-row">
          <div
            className={`hf-progress-track ${indeterminate ? 'is-indeterminate' : ''}`}
            role="progressbar"
            aria-label={ariaSummary}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={pct ?? undefined}
          >
            <div
              className="hf-progress-fill"
              style={indeterminate ? undefined : { width: `${Math.max(4, pct ?? 0)}%` }}
            />
          </div>
        </div>

        <div className="hf-progress-foot">
          <div className="hf-progress-meta">
            <span className="hf-progress-detail">
              {job?.cancelRequested
                ? 'Stopping safely after current step…'
                : operationMessage || 'Working locally on your device'}
            </span>
            {elapsedSec !== null && elapsedSec >= 1 && (
              <span className="hf-progress-elapsed">{elapsedSec.toFixed(1)}s</span>
            )}
          </div>

          {job && onCancel && (
            <button
              type="button"
              className="hf-progress-cancel"
              disabled={job.cancelRequested}
              onClick={onCancel}
              title={job.cancelRequested ? 'Cancelling…' : 'Cancel active operation'}
              aria-label={job.cancelRequested ? 'Cancelling operation' : 'Cancel operation'}
            >
              <X size={13} strokeWidth={1.75} aria-hidden="true" />
              <span>{job.cancelRequested ? 'Stopping…' : 'Cancel'}</span>
            </button>
          )}
        </div>
      </aside>
    </div>
  );
}
