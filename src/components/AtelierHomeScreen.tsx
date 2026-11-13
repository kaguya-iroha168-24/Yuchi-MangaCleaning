import React, { useEffect, useState } from 'react';
import {
  ArrowRight,
  FolderOpen,
  ImagePlus,
  Settings2,
  Sparkles,
  Upload,
  X,
} from 'lucide-react';
import type { Api, DocumentState, State } from '../api';
import { MangaCleanLogo } from './MangaCleanIcons';
import {
  loadRecentProjects,
  removeRecentProject,
  resolveCoverUrl,
  validateRecentProjects,
  type MangaProject,
} from '../utils/recentProjectsStorage';

export interface AtelierHomeScreenProps {
  currentProject: DocumentState | null;
  state: State;
  connected: boolean;
  api: Api | null;
  activeProjectId?: string | null;
  onOpenProject: () => void;
  onOpenFolder: () => void;
  onNewProject: (details: {
    series: string;
    chapter: string;
    sourceLang: string;
    targetLang: string;
    preset: string;
    coverImage?: string;
    folderPath?: string;
    files?: File[];
  }) => void;
  onResumeSession: () => void;
  onSelectProjectCard: (project: MangaProject) => void;
  onOpenSettings: () => void;
  onDropFiles?: (files: File[]) => void;
}

const IMAGE_EXT_RE = /\.(png|jpe?g|webp|mangaclean)$/i;

function naturalSortFiles(files: File[]): File[] {
  return [...files].sort((a, b) =>
    a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: 'base' }),
  );
}

async function readEntryFiles(entry: FileSystemEntry): Promise<File[]> {
  if (entry.isFile) {
    const file = await new Promise<File>((resolve, reject) => {
      (entry as FileSystemFileEntry).file(resolve, reject);
    });
    return IMAGE_EXT_RE.test(file.name) ? [file] : [];
  }
  if (entry.isDirectory) {
    const reader = (entry as FileSystemDirectoryEntry).createReader();
    const entries: FileSystemEntry[] = [];
    while (true) {
      const batch = await new Promise<FileSystemEntry[]>((resolve, reject) => {
        reader.readEntries(resolve, reject);
      });
      if (!batch.length) break;
      entries.push(...batch);
    }
    const nested = await Promise.all(entries.map(readEntryFiles));
    return nested.flat();
  }
  return [];
}

async function extractDroppedFiles(dataTransfer: DataTransfer): Promise<File[]> {
  const items = dataTransfer.items ? Array.from(dataTransfer.items) : [];
  const entries = items
    .map(item => (typeof item.webkitGetAsEntry === 'function' ? item.webkitGetAsEntry() : null))
    .filter((entry): entry is FileSystemEntry => entry !== null);

  if (entries.length > 0 && entries.some(entry => entry.isDirectory)) {
    const nested = await Promise.all(entries.map(readEntryFiles));
    return naturalSortFiles(nested.flat());
  }

  const rawFiles = Array.from(dataTransfer.files || []).filter(file => IMAGE_EXT_RE.test(file.name));
  return naturalSortFiles(rawFiles);
}

export const AtelierHomeScreen: React.FC<AtelierHomeScreenProps> = ({
  currentProject,
  api,
  activeProjectId,
  onOpenProject,
  onOpenFolder,
  onResumeSession,
  onSelectProjectCard,
  onOpenSettings,
  onDropFiles,
}) => {
  const [projects, setProjects] = useState<MangaProject[]>(() => loadRecentProjects());
  const [isDragOver, setIsDragOver] = useState(false);

  useEffect(() => {
    setProjects(loadRecentProjects());
  }, [currentProject?.pageId, activeProjectId]);

  useEffect(() => {
    const saved = loadRecentProjects();
    if (!api || !saved.length) return;
    let cancelled = false;
    void validateRecentProjects(saved, api).then(validated => {
      if (!cancelled) setProjects(validated);
    });
    return () => {
      cancelled = true;
    };
  }, [api]);

  const handleDragOver = (e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setIsDragOver(true);
  };

  const handleDragLeave = (e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setIsDragOver(false);
  };

  const handleDrop = async (e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setIsDragOver(false);
    const collected = await extractDroppedFiles(e.dataTransfer);
    if (collected.length > 0) {
      onDropFiles?.(collected);
    }
  };

  const handleRemoveProject = (e: React.MouseEvent, id: string) => {
    e.stopPropagation();
    setProjects(removeRecentProject(id));
  };

  return (
    <div className="h-screen w-screen bg-[#0E1015] text-[#F3F4F6] flex flex-col select-none overflow-y-auto">
      {/* Minimal Header (48px) */}
      <header className="h-12 shrink-0 px-5 bg-[#111319] border-b border-[#1E222B] flex items-center justify-between">
        <div className="flex items-center gap-3">
          <MangaCleanLogo size={20} />
          <div className="flex items-center gap-2.5">
            <strong className="text-[14px] font-bold tracking-tight text-white">Yuchi</strong>
            <span className="hidden sm:inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-medium bg-[#181B24] border border-[#252A36] text-[#9BA1AE]">
              Digital Image Processing — Manga OCR, Inpainting &amp; Typesetting
            </span>
          </div>
        </div>

        <div className="flex items-center gap-2">
          {currentProject && (
            <button
              type="button"
              onClick={onResumeSession}
              className="h-8 px-3 rounded-md bg-[#E11D48]/15 hover:bg-[#E11D48]/25 border border-[#E11D48]/40 text-[#FDA4AF] hover:text-white text-[12px] font-medium flex items-center gap-1.5 transition-colors cursor-pointer"
            >
              <span>Return to Workspace</span>
              <ArrowRight size={13} />
            </button>
          )}
          <button
            type="button"
            onClick={onOpenSettings}
            aria-label="Settings"
            className="h-8 px-3 rounded-md bg-[#171A22] hover:bg-[#1E222D] border border-[#262A36] text-[#D1D5DB] hover:text-white text-[12px] font-medium flex items-center gap-1.5 transition-colors cursor-pointer"
          >
            <Settings2 size={14} />
            <span>Settings</span>
          </button>
        </div>
      </header>

      {/* Main Content */}
      <main className="flex-1 flex flex-col items-center px-6 pb-10">
        {/* Pipeline overview eyebrow */}
        <div className="max-w-[680px] w-full mx-auto mt-10 mb-4 flex flex-wrap items-center justify-center gap-1.5 text-[11px] text-[#8A909E]">
          {['Input', 'Detection & Segmentation', 'Inpainting Restoration', 'Translation Overlay', 'Export'].map(
            (stage, idx, arr) => (
              <React.Fragment key={stage}>
                <span className="px-2 py-0.5 rounded bg-[#14171F] border border-[#20242F] text-[#C8CDD6]">
                  {stage}
                </span>
                {idx < arr.length - 1 && <span className="text-[#525866]">→</span>}
              </React.Fragment>
            ),
          )}
        </div>

        {/* Hero Input Action Zone */}
        <div
          onDragOver={handleDragOver}
          onDragLeave={handleDragLeave}
          onDrop={handleDrop}
          data-testid="home-dropzone"
          className={`max-w-[680px] w-full mx-auto border-2 border-dashed rounded-2xl p-10 flex flex-col items-center text-center transition-all ${
            isDragOver
              ? 'border-[#E11D48] bg-[#E11D48]/8 shadow-xl shadow-[#E11D48]/10'
              : 'border-[#252A36] hover:border-[#E11D48]/50 bg-[#12151D]'
          }`}
        >
          <div
            className={`w-12 h-12 rounded-xl grid place-items-center mb-4 border transition-colors ${
              isDragOver
                ? 'bg-[#E11D48]/20 border-[#E11D48]/50 text-[#FB7185]'
                : 'bg-[#181C26] border-[#262B38] text-[#E11D48]'
            }`}
          >
            {isDragOver ? <Upload size={22} /> : <Sparkles size={22} />}
          </div>

          <h1 className="text-[18px] font-semibold tracking-tight text-white m-0 mb-1.5">
            Drop Manga Pages or a Chapter Folder Here
          </h1>
          <p className="text-[12px] text-[#8A909E] m-0 mb-6 max-w-[440px]">
            Supports single or multi-page <span className="text-[#D1D5DB] font-mono">PNG</span>,{' '}
            <span className="text-[#D1D5DB] font-mono">JPG</span>,{' '}
            <span className="text-[#D1D5DB] font-mono">WEBP</span> images and{' '}
            <span className="text-[#D1D5DB] font-mono">.mangaclean</span> projects. Batch folders sort naturally (01, 02, 03…).
          </p>

          <div className="flex flex-wrap items-center justify-center gap-3">
            <button
              type="button"
              onClick={onOpenProject}
              className="h-10 px-4 rounded-lg bg-[#E11D48] hover:bg-[#BE123C] text-white text-[13px] font-semibold flex items-center gap-2 transition-colors border-0 cursor-pointer shadow-sm"
            >
              <ImagePlus size={16} />
              <span>Select Images...</span>
            </button>
            <button
              type="button"
              onClick={onOpenFolder}
              className="h-10 px-4 rounded-lg bg-[#1A1E28] hover:bg-[#232836] border border-[#2C3242] text-[#E5E7EB] text-[13px] font-medium flex items-center gap-2 transition-colors cursor-pointer"
            >
              <FolderOpen size={16} />
              <span>Select Folder (Batch)...</span>
            </button>
          </div>
        </div>

        {/* Real Recent Projects Row (Zero Mock Data) */}
        {projects.length > 0 && (
          <section className="max-w-[680px] w-full mx-auto mt-7">
            <div className="flex items-center justify-between mb-2.5">
              <h2 className="text-[11px] font-bold uppercase tracking-[0.08em] text-[#8A909E] m-0">
                Recent Projects
              </h2>
              <span className="text-[11px] text-[#666C7C]">{projects.length} saved locally</span>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-2.5">
              {projects.slice(0, 6).map(project => {
                const cover = resolveCoverUrl(project.coverImage);
                return (
                  <div
                    key={project.id}
                    role="button"
                    tabIndex={0}
                    onClick={() => onSelectProjectCard(project)}
                    onKeyDown={event => {
                      if (event.key === 'Enter' || event.key === ' ') {
                        event.preventDefault();
                        onSelectProjectCard(project);
                      }
                    }}
                    className="group relative flex items-center gap-2.5 p-2 rounded-lg bg-[#13161E] hover:bg-[#191D28] border border-[#212531] hover:border-[#323848] transition-colors cursor-pointer text-left"
                  >
                    <div className="w-10 h-12 rounded bg-[#0B0D12] border border-[#232730] overflow-hidden shrink-0 grid place-items-center">
                      {cover ? (
                        <img src={cover} alt="" className="w-full h-full object-cover" />
                      ) : (
                        <ImagePlus size={14} className="text-[#525866]" />
                      )}
                    </div>
                    <div className="min-w-0 flex-1 pr-4">
                      <div className="text-[12px] font-semibold text-[#E5E7EB] truncate" title={project.seriesTitle}>
                        {project.seriesTitle}
                      </div>
                      <div className="text-[11px] text-[#8A909E] truncate">
                        {project.pagesCount} {project.pagesCount === 1 ? 'page' : 'pages'}
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={e => handleRemoveProject(e, project.id)}
                      aria-label={`Remove ${project.seriesTitle} from recent projects`}
                      title="Remove from recent list"
                      className="opacity-0 group-hover:opacity-100 focus:opacity-100 absolute top-1.5 right-1.5 w-5 h-5 rounded grid place-items-center text-[#8A909E] hover:text-white hover:bg-[#262B38] bg-transparent border-0 cursor-pointer transition-opacity"
                    >
                      <X size={12} />
                    </button>
                  </div>
                );
              })}
            </div>
          </section>
        )}
      </main>
    </div>
  );
};
