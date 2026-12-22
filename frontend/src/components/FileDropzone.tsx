import React, { useState, useRef } from 'react';
import { useNotice } from '../context/NoticeContext';
import { useTranslation } from '../i18n';
import { apiClient } from '../services/apiClient';
import { UploadCloud, AlertCircle, FileCheck2, Loader2, X } from 'lucide-react';

export const FileDropzone: React.FC = () => {
  const { setRawNoticeText, setUploadedImage, clearBuffer, setOriginalSource, setDocumentId, openOriginalNoticeModal } = useNotice();
  const { t } = useTranslation();
  const [isDragging, setIsDragging] = useState(false);
  const [isUploading, setIsUploading] = useState(false);
  const [selectedFile, setSelectedFile] = useState<{ name: string; sizeLabel: string } | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const formatUploadError = (rawMessage?: string): string => {
    const msg = (rawMessage || '').toLowerCase();
    if (msg.includes('unsupported file type') || msg.includes('unsupported document')) {
      return 'Unsupported file format. Please upload a PDF, PNG, JPG, WEBP, DOCX, or TXT file.';
    }
    if (msg.includes('10mb') || msg.includes('too large') || msg.includes('size')) {
      return 'File size exceeds the 10MB limit. Please choose a smaller document under 10 MB.';
    }
    if (msg.includes('network') || msg.includes('fetch') || msg.includes('failed to fetch')) {
      return 'Processing service is temporarily unavailable. Check that the backend is running and try again.';
    }
    return rawMessage || 'Unable to read this document. Try another file or paste the notice text directly.';
  };

  const handleFiles = async (files: FileList | null) => {
    if (!files || files.length === 0) return;
    const file = files[0];
    setUploadError(null);

    // Max 10MB limit enforced by backend configuration
    if (file.size > 10 * 1024 * 1024) {
      setUploadError('File size exceeds the 10MB limit. Please choose a smaller document under 10 MB.');
      return;
    }

    const kb = Math.max(1, Math.round(file.size / 1024));
    const sizeLabel = kb >= 1024 ? `${(kb / 1024).toFixed(1)} MB` : `${kb} KB`;
    setIsUploading(true);
    try {
      const res = await apiClient.uploadFile(file);
      const ext = (file.name.split('.').pop() || res.source_type || '').toLowerCase();
      const blobUrl = URL.createObjectURL(file);
      if (res.document_id) {
        setDocumentId(res.document_id);
      }
      setOriginalSource({
        kind: 'uploaded',
        url: res.document_id ? apiClient.getDocumentFileUrl(res.document_id) : blobUrl,
        filename: file.name,
        format: ext,
        title: file.name,
      });
      if (res.source_type === 'text' || res.source_type === 'pdf' || res.source_type === 'docx') {
        setRawNoticeText(res.raw_text || '');
        setUploadedImage(null, null);
        setSelectedFile({ name: file.name, sizeLabel });
      } else if (res.source_type === 'image') {
        setUploadedImage(blobUrl, file);
        setSelectedFile({ name: file.name, sizeLabel });
      } else {
        setUploadError(formatUploadError(`Unsupported document type: ${res.source_type}`));
      }
    } catch (err: any) {
      setUploadError(formatUploadError(err.message));
    } finally {
      setIsUploading(false);
    }
  };

  const handleClearFile = () => {
    setSelectedFile(null);
    setUploadError(null);
    setOriginalSource(null);
    clearBuffer();
    if (fileInputRef.current) {
      fileInputRef.current.value = '';
    }
  };

  const onDragOver = (e: React.DragEvent) => {
    e.preventDefault();
    setIsDragging(true);
  };

  const onDragLeave = () => {
    setIsDragging(false);
  };

  const onDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setIsDragging(false);
    handleFiles(e.dataTransfer.files);
  };

  return (
    <div className="space-y-2">
      <div
        onDragOver={onDragOver}
        onDragLeave={onDragLeave}
        onDrop={onDrop}
        onClick={() => fileInputRef.current?.click()}
        className={`border-2 border-dashed rounded-2xl p-8 sm:p-10 text-center cursor-pointer transition-colors ${
          isDragging
            ? 'border-[#08785D] bg-[#ECFDF5]'
            : 'border-[#CBD5E1] hover:border-[#08785D] bg-[#F8FAFC]'
        }`}
      >
        <input
          ref={fileInputRef}
          type="file"
          accept=".pdf,.png,.jpg,.jpeg,.webp,.txt,.docx,.tif,.tiff,application/pdf,image/png,image/jpeg,image/webp,image/tiff,text/plain,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
          className="hidden"
          aria-label="Upload notice image or document"
          onChange={(e) => handleFiles(e.target.files)}
        />
        <div className="flex flex-col items-center justify-center gap-3">
          <div className="w-12 h-12 rounded-xl bg-[#ECFDF5] border border-[#B7E7D2] flex items-center justify-center text-[#08785D]">
            {isUploading ? <Loader2 className="w-6 h-6 animate-spin" /> : <UploadCloud className="w-6 h-6" />}
          </div>
          <div>
            <div className="text-base font-bold text-[#0F172A]">
              {isUploading ? 'Uploading & extracting text...' : (t('dropzoneTitle') || 'Drag & Drop notice document, image, or PDF')}
            </div>
            <div className="text-sm text-[#475569] mt-1">
              {t('dropzoneSubtitle') || 'Supports PDF, PNG, JPG, WEBP, TXT, DOCX up to 10MB'}
            </div>
          </div>
          <span className="inline-flex items-center px-3.5 py-1.5 rounded-lg text-xs font-semibold text-[#08785D] bg-[#E8F7F0] border border-[#B7E7D2]">
            Browse Files
          </span>
        </div>
      </div>

      {selectedFile && !isUploading && (
        <div className="p-3 rounded-xl bg-[#E8F7F0] border border-[#B7E7D2] flex items-center justify-between gap-2 text-xs">
          <div className="flex items-center gap-2 min-w-0">
            <FileCheck2 className="w-4 h-4 text-[#08785D] shrink-0" />
            <span className="font-bold text-[#12233D] truncate">{selectedFile.name}</span>
            <span className="text-[#526176] shrink-0">({selectedFile.sizeLabel})</span>
          </div>
          <div className="flex items-center gap-1.5 shrink-0">
            <button
              type="button"
              onClick={openOriginalNoticeModal}
              className="px-2.5 py-1 rounded-md font-semibold text-[#08785D] bg-white border border-[#B7E7D2] hover:bg-[#D1FAE5] transition cursor-pointer"
            >
              View Uploaded Original
            </button>
            <button
              type="button"
              onClick={() => fileInputRef.current?.click()}
              className="px-2 py-1 rounded-md font-semibold text-[#08785D] hover:bg-white/60 transition cursor-pointer"
            >
              Change
            </button>
            <button
              type="button"
              onClick={handleClearFile}
              aria-label="Remove selected file"
              className="p-1 rounded-md text-[#B42318] hover:bg-[#FEE8E7] transition cursor-pointer"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      )}

      {uploadError && (
        <div className="p-3 rounded-xl bg-[#FEE8E7] border border-[#FCA5A5] text-xs text-[#B42318] flex items-center gap-2">
          <AlertCircle className="w-4 h-4 text-[#B42318] shrink-0" />
          <span>{uploadError}</span>
        </div>
      )}
    </div>
  );
};
