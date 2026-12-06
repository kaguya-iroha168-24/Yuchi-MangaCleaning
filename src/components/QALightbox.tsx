import { useMemo, useState } from 'react';
import { AlertTriangle, Check, Download, ImagePlus } from 'lucide-react';
import type { ChapterPage } from '../api';
import type { PageRailStat } from './ChapterNavigator';
import { HfButton, HfSegmented } from './ui/HyperFlowControls';

type QAFilter = 'all' | 'approved' | 'check' | 'error';

function classifyPage(page: ChapterPage, stat?: PageRailStat): 'approved' | 'check' | 'error' {
  const errors = stat?.errors ?? 0;
  if (errors > 0) return 'error';
  const total = stat ? stat.total : page.bubbles;
  const done = stat ? stat.done : (page.translated ? total : 0);
  if ((total > 0 && done >= total) || (Boolean(page.translated) && total === 0)) {
    return 'approved';
  }
  return 'check';
}

export function QALightbox({
  pages,
  activePageId,
  pageStats,
  disabled,
  onOpenPage,
  onExportChapter,
}: {
  pages: ChapterPage[];
  activePageId: string;
  pageStats?: Record<string, PageRailStat>;
  disabled?: boolean;
  onOpenPage: (pageId: string) => void;
  onExportChapter: () => void;
}) {
  const [filter, setFilter] = useState<QAFilter>('all');

  const counts = useMemo(() => {
    let approved = 0;
    let check = 0;
    let error = 0;
    for (const p of pages) {
      const status = classifyPage(p, pageStats?.[p.id]);
      if (status === 'approved') approved += 1;
      else if (status === 'error') error += 1;
      else check += 1;
    }
    return { all: pages.length, approved, check, error };
  }, [pages, pageStats]);

  const visible = useMemo(() => {
    return pages
      .map((page, index) => ({
        page,
        index,
        status: classifyPage(page, pageStats?.[page.id]),
        stat: pageStats?.[page.id],
      }))
      .filter(entry => filter === 'all' || entry.status === filter);
  }, [pages, pageStats, filter]);

  return (
    <section className="hf-qa-lightbox" aria-label="QA Lightbox">
      <div className="hf-qa-header">
        <div className="hf-qa-header-left">
          <h1 className="hf-qa-title">QA Lightbox</h1>
          <HfSegmented<QAFilter>
            value={filter}
            ariaLabel="Filter QA pages"
            compact
            options={[
              { value: 'all', label: `All ${counts.all}` },
              { value: 'approved', label: `Approved ${counts.approved}` },
              { value: 'check', label: `Check ${counts.check}` },
              {
                value: 'error',
                label: (
                  <>
                    <AlertTriangle size={11} strokeWidth={1.75} style={{ color: 'var(--status-error)' }} aria-hidden="true" />
                    <span>{counts.error}</span>
                  </>
                ),
              },
            ]}
            onChange={setFilter}
          />
        </div>

        {/* Strictly 1 Primary Vermilion CTA on QA screen */}
        <HfButton
          variant="primary"
          shortcut="Ctrl+E"
          disabled={disabled || pages.length === 0}
          onClick={onExportChapter}
        >
          <Download size={15} strokeWidth={1.75} aria-hidden="true" />
          <span>Export Chapter</span>
        </HfButton>
      </div>

      <div className="hf-qa-grid">
        {visible.map(({ page, index, status, stat }) => {
          const isCurrent = page.id === activePageId;
          const total = stat ? stat.total : page.bubbles;
          const done = stat ? stat.done : (page.translated ? total : 0);
          return (
            <button
              key={page.id}
              type="button"
              className={`hf-qa-card ${status === 'error' ? 'is-error' : ''}`}
              style={isCurrent ? { boxShadow: 'inset 0 0 0 1.5px var(--ring-page-active)' } : undefined}
              onClick={() => onOpenPage(page.id)}
              aria-label={`Inspect Page ${String(index + 1).padStart(2, '0')} in Typeset`}
            >
              <div className="hf-qa-thumb">
                {page.thumbnail ? (
                  <img loading="lazy" decoding="async" src={`data:image/png;base64,${page.thumbnail}`} alt="" />
                ) : (
                  <ImagePlus size={20} strokeWidth={1.5} style={{ color: 'var(--text-muted)' }} />
                )}
                <div className="hf-qa-hover-meta">
                  {page.width} × {page.height} · {done}/{total} bubbles
                </div>
              </div>

              <div className="hf-qa-card-foot">
                <span>Page {String(index + 1).padStart(2, '0')}</span>
                {status === 'approved' ? (
                  <Check size={14} strokeWidth={2} style={{ color: 'var(--status-ok)' }} aria-label="Approved" />
                ) : status === 'error' ? (
                  <AlertTriangle size={14} strokeWidth={1.75} style={{ color: 'var(--status-error)' }} aria-label="Error" />
                ) : (
                  <span
                    aria-label="Needs check"
                    style={{
                      width: 7,
                      height: 7,
                      borderRadius: '50%',
                      background: 'var(--status-warn)',
                      display: 'inline-block',
                    }}
                  />
                )}
              </div>
            </button>
          );
        })}
      </div>
    </section>
  );
}
