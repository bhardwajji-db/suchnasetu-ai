import React, { useState, useEffect } from 'react';
import { useNotice, type HistoryRecord } from '../context/NoticeContext';
import { useTranslation } from '../i18n';
import { apiClient, apiFetch, BASE_URL } from '../services/apiClient';
import {
  Bookmark,
  Search,
  Filter,
  Trash2,
  Clock,
  Building,
  ArrowRight,
  Download,
  Compass,
  Calendar,
  Sparkles,
  AlertCircle,
  X,
} from 'lucide-react';

interface WeeklyPlanData {
  summary: string;
  due_this_week_count: number;
  tasks: Array<{
    task_title: string;
    parsed_date?: string;
    raw_deadline: string;
    urgency?: string;
    notice_title?: string;
    is_ambiguous_date?: boolean;
    ambiguity_reason?: string;
    days_remaining?: number;
  }>;
  ambiguous_tasks?: Array<{
    task_title: string;
    raw_deadline: string;
    ambiguity_reason?: string;
  }>;
  week_window?: {
    start_date: string;
    end_date: string;
  };
}

const getDaysUntilDeadline = (deadlineStr?: string): number | null => {
  if (!deadlineStr || !deadlineStr.trim()) return null;
  const match = deadlineStr.match(
    /(\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{4}|[A-Za-z]+\s+\d{1,2},?\s+\d{4}|\d{1,2}\s+[A-Za-z]+\s+\d{4})/
  );
  if (!match) return null;
  const d = new Date(match[1]);
  if (isNaN(d.getTime())) return null;
  const now = new Date();
  now.setHours(0, 0, 0, 0);
  return Math.round((d.getTime() - now.getTime()) / (1000 * 60 * 60 * 24));
};

export const NoticeHistoryView: React.FC = () => {
  const { t } = useTranslation();
  const {
    history,
    loadFromHistory,
    clearHistory,
    setActiveTab,
    savedNoticeIds,
    toggleSaveNotice,
    isNoticeSaved,
  } = useNotice();

  const [searchQuery, setSearchQuery] = useState<string>('');
  const [activeFilter, setActiveFilter] = useState<'ALL' | 'BOOKMARKED' | 'DUE_THIS_WEEK' | 'APPROACHING' | 'PENDING'>('ALL');
  const [weeklyPlan, setWeeklyPlan] = useState<WeeklyPlanData | null>(null);
  const [isLoadingWeeklyPlan, setIsLoadingWeeklyPlan] = useState<boolean>(false);
  const [weeklyQueryText] = useState<string>('What do I need to complete this week?');
  const [archivedRecords, setArchivedRecords] = useState<any[]>([]);
  const [selectedArchiveDetail, setSelectedArchiveDetail] = useState<any | null>(null);
  const [isLoadingArchive, setIsLoadingArchive] = useState<boolean>(false);

  const loadArchivedRecords = async () => {
    setIsLoadingArchive(true);
    try {
      const resp = await apiFetch(`${BASE_URL}/api/test-archive?limit=25`);
      if (resp.ok) {
        const data = await resp.json();
        setArchivedRecords(Array.isArray(data?.records) ? data.records : []);
      }
    } catch {
      // Ignore in offline/unit-test environments
    } finally {
      setIsLoadingArchive(false);
    }
  };

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const resp = await apiFetch(`${BASE_URL}/api/test-archive?limit=25`);
        if (resp.ok && !cancelled) {
          const data = await resp.json();
          setArchivedRecords(Array.isArray(data?.records) ? data.records : []);
        }
      } catch {
        // Ignore in offline/unit-test environments
      } finally {
        if (!cancelled) {
          setIsLoadingArchive(false);
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const handleOpenArchiveDetail = async (recordId: string) => {
    try {
      const resp = await apiFetch(`${BASE_URL}/api/test-archive/${recordId}`);
      if (resp.ok) {
        const data = await resp.json();
        setSelectedArchiveDetail(data);
      }
    } catch (e) {
      console.error('Failed to load archived record detail', e);
    }
  };

  const handleDownloadNoticeText = (item: HistoryRecord) => {
    const blob = new Blob([item.rawText], { type: 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `notice_${item.id}.txt`;
    link.click();
    URL.revokeObjectURL(url);
  };

  const handleRunWeeklyQuery = async (queryToRun?: string) => {
    setIsLoadingWeeklyPlan(true);
    try {
      const q = queryToRun || weeklyQueryText || 'What do I need to complete this week?';
      const res = await apiClient.queryWeeklyTasks(q);
      setWeeklyPlan(res);
      setActiveFilter('DUE_THIS_WEEK');
    } catch (e) {
      console.error('Failed to query weekly tasks', e);
    } finally {
      setIsLoadingWeeklyPlan(false);
    }
  };

  // Filter history based on search query and time-based filters
  const filteredHistory = history.filter((item) => {
    // 1. Text Search matching title, authority, deadline, referenceNumber, or text
    const q = searchQuery.toLowerCase().trim();
    if (q) {
      const matchText = (
        item.title.toLowerCase().includes(q) ||
        item.authority.toLowerCase().includes(q) ||
        item.deadline.toLowerCase().includes(q) ||
        item.referenceNumber.toLowerCase().includes(q) ||
        item.rawText.toLowerCase().includes(q)
      );
      if (!matchText) return false;
    }

    // 2. Filter tabs
    if (activeFilter === 'BOOKMARKED') {
      return isNoticeSaved(item.id);
    }

    if (activeFilter === 'DUE_THIS_WEEK') {
      const diff = getDaysUntilDeadline(item.deadline);
      return diff !== null && diff >= 0 && diff <= 7;
    }

    if (activeFilter === 'APPROACHING') {
      const diff = getDaysUntilDeadline(item.deadline);
      return diff !== null && diff >= 0 && diff <= 14;
    }

    if (activeFilter === 'PENDING') {
      return item.deadline && !item.deadline.toLowerCase().includes('not stated');
    }

    return true;
  });

  return (
    <div className="space-y-6 animate-fadeIn pb-12">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 pb-4 border-b border-[#E1E7EE]">
        <div>
          <h1 className="text-xl sm:text-2xl font-bold text-[#12233D] tracking-tight flex items-center gap-2.5">
            <Bookmark className="w-5 h-5 text-[#08785D]" />
            <span>{t('savedNoticesTitle') || 'Saved Notices & Weekly Action Planner'}</span>
          </h1>
          <p className="text-xs sm:text-sm text-[#526176] mt-1">
            {t('savedNoticesSubtitle') || 'Search circulars, manage user-isolated bookmarks, and query tasks scheduled for this week.'}
          </p>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => handleRunWeeklyQuery('What do I need to complete this week?')}
            disabled={isLoadingWeeklyPlan}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-bold text-[#08785D] bg-[#E8F7F0] hover:bg-[#D4EFE3] border border-[#B7E7D2] transition shadow-xs cursor-pointer disabled:opacity-60"
            title="Ask: What do I need to complete this week?"
          >
            <Sparkles className="w-3.5 h-3.5" />
            <span>{isLoadingWeeklyPlan ? (t('loading') || 'Checking...') : (t('whatDoINeedThisWeek') || 'What do I need to complete this week?')}</span>
          </button>

          {history.length > 0 && (
            <button
              type="button"
              onClick={clearHistory}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold text-[#B42318] hover:bg-[#FEE8E7] border border-transparent hover:border-[#FCA5A5] transition self-start sm:self-auto cursor-pointer"
            >
              <Trash2 className="w-3.5 h-3.5" />
              <span>{t('clear') || 'Clear'}</span>
            </button>
          )}
        </div>
      </div>

      {/* WEEKLY ACTION PLANNER PANEL */}
      {weeklyPlan && (
        <div className="bg-gradient-to-r from-[#F0FDF4] to-[#F8FAFC] border-2 border-[#B7E7D2] rounded-2xl p-5 shadow-sm space-y-4">
          <div className="flex items-center justify-between gap-2 border-b border-[#B7E7D2]/60 pb-3">
            <div className="flex items-center gap-2.5">
              <div className="w-8 h-8 rounded-xl bg-[#08785D] text-white flex items-center justify-center shadow-xs">
                <Calendar className="w-4 h-4" />
              </div>
              <div>
                <h3 className="text-sm font-bold text-[#12233D] flex items-center gap-2">
                  <span>Weekly Action Schedule</span>
                  <span className="text-[11px] font-mono font-semibold px-2 py-0.5 rounded-full bg-[#08785D] text-white">
                    {weeklyPlan.due_this_week_count} Task{weeklyPlan.due_this_week_count === 1 ? '' : 's'} Due
                  </span>
                </h3>
                {weeklyPlan.week_window && (
                  <p className="text-[11px] text-[#526176]">
                    Window: {weeklyPlan.week_window.start_date} to {weeklyPlan.week_window.end_date} (Local Timezone)
                  </p>
                )}
              </div>
            </div>

            <button
              type="button"
              onClick={() => setWeeklyPlan(null)}
              className="text-[#68778B] hover:text-[#12233D] p-1.5 rounded-lg hover:bg-white/80 transition cursor-pointer"
              aria-label="Close weekly plan"
            >
              <X className="w-4 h-4" />
            </button>
          </div>

          <div className="p-3.5 rounded-xl bg-white border border-[#E1E7EE] text-xs text-[#12233D] leading-relaxed whitespace-pre-line shadow-xs">
            {weeklyPlan.summary}
          </div>

          {weeklyPlan.tasks && weeklyPlan.tasks.length > 0 && (
            <div className="space-y-2">
              <span className="text-[11px] font-bold uppercase tracking-wider text-[#526176] block">
                Tasks Ordered Chronologically (Earliest First):
              </span>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                {weeklyPlan.tasks.map((task, idx) => (
                  <div
                    key={idx}
                    className="p-3 bg-white rounded-xl border border-[#CBD5E1] shadow-xs space-y-1.5 hover:border-[#08785D] transition"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <span className="text-xs font-bold text-[#12233D] line-clamp-2">
                        {task.task_title}
                      </span>
                      <span
                        className={`text-[10px] font-bold px-2 py-0.5 rounded-md shrink-0 border ${
                          task.urgency === 'DUE_TODAY'
                            ? 'bg-[#FEE8E7] text-[#B42318] border-[#FCA5A5] animate-pulse'
                            : task.urgency === 'CRITICAL'
                            ? 'bg-[#FFF4D6] text-[#92500A] border-[#FDE68A]'
                            : 'bg-[#E8F7F0] text-[#08785D] border-[#B7E7D2]'
                        }`}
                      >
                        {task.urgency === 'DUE_TODAY' ? 'Due Today' : `Due: ${task.parsed_date || task.raw_deadline}`}
                      </span>
                    </div>

                    <div className="text-[11px] text-[#526176] truncate">
                      Source: {task.notice_title}
                    </div>

                    {task.is_ambiguous_date && (
                      <div className="flex items-center gap-1 text-[10px] text-[#92500A] bg-[#FFFBEB] px-2 py-0.5 rounded border border-[#FDE68A]">
                        <AlertCircle className="w-3 h-3 shrink-0" />
                        <span>{task.ambiguity_reason || 'Tentative date — requires confirmation'}</span>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      {/* Search and Time-Based Filter Bar */}
      {history.length > 0 && (
        <div className="bg-white border border-[#E1E7EE] rounded-xl p-4 space-y-3 shadow-xs">
          {/* Search Box */}
          <div className="relative">
            <Search className="w-4 h-4 text-[#68778B] absolute left-3.5 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search by subject, notice title, course, deadline, or assignment..."
              className="w-full pl-10 pr-4 py-2 rounded-lg bg-[#F8FAFC] border border-[#CBD5E1] text-xs text-[#12233D] focus:border-[#08785D] focus:outline-hidden transition"
            />
          </div>

          {/* Time-Based Filter Pills */}
          <div className="flex items-center gap-2 overflow-x-auto pb-1 text-xs">
            <span className="font-bold text-[#526176] flex items-center gap-1 mr-1 shrink-0">
              <Filter className="w-3.5 h-3.5 text-[#08785D]" /> Filter:
            </span>
            {[
              { key: 'ALL', label: `All Notices (${history.length})` },
              { key: 'BOOKMARKED', label: `Saved / Bookmarked (${savedNoticeIds.length})` },
              { key: 'DUE_THIS_WEEK', label: 'Due This Week (7 Days)' },
              { key: 'APPROACHING', label: 'Approaching (14 Days)' },
              { key: 'PENDING', label: 'Pending Tasks' },
            ].map((f) => (
              <button
                key={f.key}
                type="button"
                onClick={() => setActiveFilter(f.key as any)}
                className={`px-3 py-1.5 rounded-xl font-semibold transition cursor-pointer shrink-0 ${
                  activeFilter === f.key
                    ? 'bg-[#08785D] text-white shadow-xs'
                    : 'bg-[#F8FAFC] text-[#526176] hover:text-[#12233D] border border-[#CBD5E1]'
                }`}
              >
                {f.label}
              </button>
            ))}
          </div>
        </div>
      )}

      {/* Notices List */}
      {filteredHistory.length > 0 ? (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {filteredHistory.map((item) => {
            const isSaved = isNoticeSaved(item.id);
            const daysRemaining = getDaysUntilDeadline(item.deadline);

            return (
              <div
                key={item.id}
                className={`bg-white border rounded-xl p-5 space-y-3 transition shadow-xs flex flex-col justify-between ${
                  isSaved ? 'border-[#08785D] ring-1 ring-[#08785D]/20' : 'border-[#E1E7EE] hover:border-[#B7E7D2]'
                }`}
              >
                <div className="space-y-2">
                  <div className="flex items-start justify-between gap-2">
                    <div className="text-sm font-bold text-[#12233D] leading-snug line-clamp-2">
                      {item.title}
                    </div>

                    <div className="flex items-center gap-1.5 shrink-0">
                      <button
                        type="button"
                        onClick={() =>
                          toggleSaveNotice(item.id, {
                            title: item.title,
                            authority: item.authority,
                            deadline: item.deadline,
                            rawText: item.rawText,
                          })
                        }
                        className={`p-1.5 rounded-lg border transition cursor-pointer ${
                          isSaved
                            ? 'bg-[#E8F7F0] border-[#B7E7D2] text-[#08785D]'
                            : 'bg-[#F8FAFC] border-[#CBD5E1] text-[#68778B] hover:text-[#08785D]'
                        }`}
                        title={isSaved ? 'Remove from Saved' : 'Save Notice'}
                        aria-label={isSaved ? 'Unsave Notice' : 'Save Notice'}
                      >
                        <Bookmark className={`w-3.5 h-3.5 ${isSaved ? 'fill-[#08785D]' : ''}`} />
                      </button>

                      <span className="text-[10px] font-mono px-2 py-0.5 rounded-md bg-[#F8FAFC] text-[#526176] border border-[#CBD5E1]">
                        {item.charCount} chars
                      </span>
                    </div>
                  </div>

                  <div className="space-y-1 text-xs text-[#526176]">
                    <div className="flex items-center gap-2 truncate">
                      <Building className="w-3.5 h-3.5 text-[#08785D] shrink-0" />
                      <span className="truncate">{item.authority}</span>
                    </div>
                    <div className="flex items-center gap-2 truncate">
                      <Clock className="w-3.5 h-3.5 text-[#92500A] shrink-0" />
                      <span className="truncate">Deadline: {item.deadline}</span>
                      {daysRemaining !== null && (
                        <span
                          className={`text-[10px] font-bold px-1.5 py-0.2 rounded ${
                            daysRemaining < 0
                              ? 'bg-rose-100 text-rose-700'
                              : daysRemaining === 0
                              ? 'bg-amber-100 text-amber-800'
                              : daysRemaining <= 7
                              ? 'bg-emerald-100 text-emerald-800'
                              : 'bg-slate-100 text-slate-700'
                          }`}
                        >
                          {daysRemaining < 0
                            ? 'Expired'
                            : daysRemaining === 0
                            ? 'Due Today'
                            : `${daysRemaining}d left`}
                        </span>
                      )}
                    </div>
                    <div className="text-[11px] text-[#68778B] pt-1">
                      Recorded: {/^\d+(\.\d+)?$/.test(String(item.timestamp || '')) ? new Date(Number(item.timestamp) * 1000).toLocaleString() : item.timestamp} · Ref: {item.referenceNumber}
                    </div>
                  </div>
                </div>

                <div className="pt-3 border-t border-[#E1E7EE] flex flex-wrap items-center justify-between gap-2">
                  <button
                    type="button"
                    onClick={() => handleDownloadNoticeText(item)}
                    className="flex items-center gap-1 px-3 py-1.5 rounded-lg text-xs font-medium text-[#526176] hover:text-[#12233D] bg-[#F8FAFC] hover:bg-slate-200 border border-[#E1E7EE] transition cursor-pointer"
                    title="Download raw notice text"
                  >
                    <Download className="w-3 h-3 text-[#68778B]" />
                    <span>Download</span>
                  </button>

                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => {
                        loadFromHistory(item);
                        setActiveTab(7);
                      }}
                      className="flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs font-semibold text-[#08785D] bg-[#E8F7F0] hover:bg-[#D4EFE3] border border-[#B7E7D2] transition cursor-pointer"
                      title="View Action Plan"
                    >
                      <Compass className="w-3.5 h-3.5" />
                      <span>Roadmap</span>
                    </button>

                    <button
                      type="button"
                      onClick={() => loadFromHistory(item)}
                      className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-bold text-white bg-[#08785D] hover:bg-[#06664E] transition shadow-xs cursor-pointer"
                    >
                      <span>Open</span>
                      <ArrowRight className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      ) : history.length > 0 ? (
        <div className="bg-white border border-[#E1E7EE] rounded-2xl p-10 text-center space-y-3 shadow-xs">
          <div className="w-10 h-10 rounded-xl bg-slate-100 text-slate-500 flex items-center justify-center mx-auto">
            <Search className="w-5 h-5" />
          </div>
          <h2 className="text-sm font-bold text-[#12233D]">No Matching Notices or Tasks Found</h2>
          <p className="text-xs text-[#526176] max-w-md mx-auto">
            No saved notices or tasks match your current query or timeframe filter. Try clearing your search term or switching to "All Notices".
          </p>
          <button
            type="button"
            onClick={() => {
              setSearchQuery('');
              setActiveFilter('ALL');
            }}
            className="px-3.5 py-1.5 rounded-lg text-xs font-semibold text-[#08785D] bg-[#E8F7F0] border border-[#B7E7D2] hover:bg-[#D4EFE3] transition cursor-pointer"
          >
            Clear Filters
          </button>
        </div>
      ) : (
        <div className="bg-white border border-[#E1E7EE] rounded-2xl p-12 text-center space-y-4 shadow-xs">
          <div className="w-12 h-12 rounded-xl bg-[#E8F7F0] border border-[#B7E7D2] text-[#08785D] flex items-center justify-center mx-auto">
            <Bookmark className="w-6 h-6" />
          </div>
          <h2 className="text-base font-bold text-[#12233D]">No Saved Notices in This Session</h2>
          <p className="text-xs text-[#526176] max-w-md mx-auto">
            Notices analyzed or bookmarked during your session will appear here for fast retrieval and time-based task search.
          </p>
          <button
            type="button"
            onClick={() => setActiveTab(1)}
            className="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl text-xs font-bold text-white bg-[#08785D] hover:bg-[#06664E] transition shadow-xs cursor-pointer"
          >
            <span>Analyze a Notice Now</span>
            <ArrowRight className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {/* Persistent Archived Uploads & Original Files (SQLite) */}
      <div className="bg-white border border-[#E1E7EE] rounded-2xl p-5 space-y-4 shadow-xs">
        <div className="flex items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-bold text-[#12233D]">
              Persistent Archived Uploads ({archivedRecords.length})
            </h2>
            <p className="text-xs text-[#526176]">
              Original PDFs/images, OCR text, and linked AI analyses stored permanently in local SQLite & disk archive.
            </p>
          </div>
          <button
            type="button"
            onClick={loadArchivedRecords}
            disabled={isLoadingArchive}
            className="px-3 py-1.5 rounded-lg text-xs font-semibold text-[#08785D] bg-[#E8F7F0] border border-[#B7E7D2] hover:bg-[#D4EFE3] transition cursor-pointer disabled:opacity-50"
          >
            {isLoadingArchive ? 'Refreshing...' : 'Refresh Archive'}
          </button>
        </div>

        {selectedArchiveDetail && (
          <div className="bg-[#F8FAFC] border border-[#B7E7D2] rounded-xl p-4 space-y-2 text-xs">
            <div className="flex items-center justify-between gap-2">
              <span className="font-bold text-[#12233D]">
                {selectedArchiveDetail.original_filename} ({selectedArchiveDetail.detected_language} • {selectedArchiveDetail.status})
              </span>
              <button
                type="button"
                onClick={() => setSelectedArchiveDetail(null)}
                className="text-[#526176] hover:text-[#12233D] font-semibold cursor-pointer"
              >
                Close
              </button>
            </div>
            {selectedArchiveDetail.ocr_text && (
              <div>
                <div className="font-semibold text-[#08785D] mb-1">Saved OCR / Extracted Text:</div>
                <pre className="whitespace-pre-wrap max-h-40 overflow-y-auto bg-white border border-[#E1E7EE] rounded-lg p-2.5 text-[11px] text-[#12233D]">
                  {selectedArchiveDetail.ocr_text.slice(0, 1500)}
                </pre>
              </div>
            )}
            {selectedArchiveDetail.analysis?.structured_notice && (
              <div>
                <div className="font-semibold text-[#08785D] mb-1">
                  Linked AI Analysis ({selectedArchiveDetail.analysis.model_used}):
                </div>
                <div className="bg-white border border-[#E1E7EE] rounded-lg p-2.5 text-[11px] text-[#12233D] space-y-1">
                  <div><strong>Authority:</strong> {selectedArchiveDetail.analysis.structured_notice.issuing_authority?.value || 'Not stated'}</div>
                  <div><strong>Subject:</strong> {selectedArchiveDetail.analysis.structured_notice.main_subject?.value || 'Not stated'}</div>
                  <div><strong>Deadline:</strong> {selectedArchiveDetail.analysis.structured_notice.deadline?.value || 'Not stated'}</div>
                </div>
              </div>
            )}
          </div>
        )}

        {archivedRecords.length > 0 ? (
          <div className="divide-y divide-[#E1E7EE] max-h-72 overflow-y-auto">
            {archivedRecords.map((rec) => (
              <div key={rec.id} className="py-2.5 flex flex-wrap items-center justify-between gap-2 text-xs">
                <div className="min-w-0 flex-1">
                  <div className="font-semibold text-[#12233D] truncate">{rec.original_filename}</div>
                  <div className="text-[11px] text-[#526176]">
                    Lang: <span className="font-semibold">{rec.detected_language}</span> • Batch: {rec.testing_batch} • Status: <span className="font-semibold text-[#08785D]">{rec.status}</span> • {new Date((rec.created_at || 0) * 1000).toLocaleString()}
                  </div>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  <a
                    href={`${BASE_URL}/api/test-archive/${rec.id}/file`}
                    target="_blank"
                    rel="noreferrer"
                    className="px-2.5 py-1 rounded-lg text-[11px] font-semibold text-[#12233D] bg-[#F8FAFC] border border-[#CBD5E1] hover:border-[#08785D] transition"
                  >
                    Open Original File
                  </a>
                  <button
                    type="button"
                    onClick={() => handleOpenArchiveDetail(rec.id)}
                    className="px-2.5 py-1 rounded-lg text-[11px] font-semibold text-white bg-[#08785D] hover:bg-[#06664E] transition cursor-pointer"
                  >
                    View OCR &amp; Analysis
                  </button>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <div className="text-xs text-[#68778B]">No archived uploads loaded yet.</div>
        )}
      </div>
    </div>
  );
};
