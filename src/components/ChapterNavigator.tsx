import type { ChapterState } from '../api';

export function ChapterNavigator({
  chapter,
  disabled,
  pendingPageId,
  processingPageId,
  onExpand,
  onPage,
  onAdd,
}: {
  pendingPageId?: string | null;
  processingPageId?: string | null;
  chapter: ChapterState;
  selected: Set<string>;
  expanded: boolean;
  disabled: boolean;
  onExpand: () => void;
  onPage: (id: string) => void;
  onSelected: (id: string, checked: boolean) => void;
  onAdd: () => void;
  onFolder: () => void;
}) {
  const activeIndex = chapter.pages.findIndex(page => page.id === (pendingPageId ?? chapter.activePageId));
  return (
    <aside className="chapter-navigator" aria-label="Page Strip">
      <div className="chapter-heading">
        <button
          type="button"
          className="chapter-title-btn"
          onClick={onExpand}
          title="Page list"
        >
          Pages ({activeIndex >= 0 ? activeIndex + 1 : 1}/{chapter.pages.length})
        </button>
        <button
          type="button"
          className="chapter-add-btn"
          disabled={disabled}
          onClick={onAdd}
          aria-label="Add pages"
          title="Add images"
        >
          +
        </button>
      </div>
      <div className="chapter-pages">
        {chapter.pages.map((page, index) => {
          const isActive = (pendingPageId ?? chapter.activePageId) === page.id;
          const isBusy = processingPageId === page.id || pendingPageId === page.id;
          const isTranslated = Boolean(page.translated);
          const isCleaned = Boolean(page.cleaned) || page.bubbles > 0;
          const statusClass = isTranslated ? 'status-done' : isCleaned ? 'status-draft' : 'status-raw';
          const statusTitle = isTranslated ? 'Translated' : isCleaned ? 'Scanned & Cleaned' : 'Raw / Unprocessed';
          return (
            <div key={page.id} aria-busy={isBusy} className={`chapter-page ${isActive ? 'active' : ''}`}>
              <button
                type="button"
                disabled={disabled && !pendingPageId}
                aria-current={chapter.activePageId === page.id ? 'page' : undefined}
                aria-label={`Open page ${index + 1}: ${page.name}`}
                onClick={() => onPage(page.id)}
              >
                <div className="chapter-page-thumb">
                  <img loading="lazy" src={`data:image/png;base64,${page.thumbnail}`} alt="" />
                  <span className={`page-status-dot ${statusClass}`} title={statusTitle} />
                </div>
                <span className="chapter-page-label">
                  <strong>Page {index + 1}</strong>
                  <small title={page.name}>{statusTitle}</small>
                </span>
              </button>
            </div>
          );
        })}
      </div>
    </aside>
  );
}
