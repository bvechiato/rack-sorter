import React, { useRef, useState } from 'react';
import { warmBackend } from '../api';
import { useFocusTrap } from '../useFocusTrap';
import type { SearchMode } from '../state/mode';

type Props = {
  mode: SearchMode;
  confirmedKeyword: string;
  setConfirmedKeyword: (v: string) => void;
  onImageUpload: (file: File | null) => void;
  analyzing: boolean;
};

const SearchActionBar: React.FC<Props> = ({ mode, confirmedKeyword, setConfirmedKeyword, onImageUpload, analyzing }) => {
  const [backgroundImage, setBackgroundImage] = useState<string | null>(null);
  const [previewOpen, setPreviewOpen] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  // Focus target captured in state; restoring focus is the only imperative DOM call left.
  const [returnFocusTo, setReturnFocusTo] = useState<HTMLElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const lightboxRef = useRef<HTMLDivElement | null>(null);
  useFocusTrap(lightboxRef, previewOpen);

  // Keep keyword-only search working; hide the keyword field only when an image
  // anchor is actually usable (a photo is set and a keyword is present).
  const keywordHidden = Boolean(backgroundImage) && confirmedKeyword.trim().length > 0;

  const readAsDataUrl = (file: File) => {
    const reader = new FileReader();
    reader.onloadend = () => {
      setBackgroundImage(String(reader.result));
    };
    reader.readAsDataURL(file);
  };

  const openPicker = () => fileInputRef.current?.click();

  const handleImageUpload = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0] || null;
    // Allow re-picking the same file: without this, choosing it again fires no change.
    event.target.value = '';
    if (!file) return;
    // Non-image picks must not become a preview anchor; analysis errors still surface.
    if (file.type.startsWith('image/')) readAsDataUrl(file);
    onImageUpload(file);
  };

  const handleDrop = (event: React.DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragOver(false);
    if (analyzing) return;
    const file = event.dataTransfer.files?.[0] || null;
    if (!file || !file.type.startsWith('image/')) return;
    readAsDataUrl(file);
    onImageUpload(file);
  };

  // autoFocus moves focus in; onKeyDown(Escape) + backdrop click close; focus restored on close.
  const openPreview = () => {
    if (!backgroundImage) return;
    setReturnFocusTo(document.activeElement as HTMLElement | null);
    setPreviewOpen(true);
  };

  const closePreview = () => {
    setPreviewOpen(false);
    returnFocusTo?.focus();
  };

  const labelText = keywordHidden
    ? 'Reference image'
    : mode === 'image'
      ? 'Reference image & keyword'
      : 'Lookup keyword';

  return (
    <div>
      <label>{labelText}</label>
      <div className="search-action-bar">
        <div
          className={`upload-c3${dragOver ? ' dragover' : ''}`}
          onDragOver={(event) => { event.preventDefault(); if (!analyzing) setDragOver(true); }}
          onDragEnter={(event) => { event.preventDefault(); }}
          onDragLeave={(event) => { event.preventDefault(); setDragOver(false); }}
          onDrop={handleDrop}
        >
          {backgroundImage ? (
            <div className="upload-image-set">
              <button
                type="button"
                className="upload-zone-btn image-forward"
                aria-label="View image"
                title="View image"
                onClick={openPreview}
                style={{
                  backgroundImage: `url(${backgroundImage})`,
                  backgroundSize: 'cover',
                  backgroundPosition: 'center',
                }}
              />
              <div className="upload-actions">
                <button
                  type="button"
                  className="replace-btn"
                  aria-label="Replace image"
                  title="Replace image"
                  onPointerDown={warmBackend}
                  onFocus={warmBackend}
                  onClick={openPicker}
                  disabled={analyzing}
                >
                  🔁 Replace
                </button>
                <button
                  type="button"
                  className="view-btn"
                  aria-label="View image"
                  title="View image"
                  onClick={openPreview}
                >
                  🔍 View
                </button>
              </div>
            </div>
          ) : (
            <button
              type="button"
              className="upload-zone-btn"
              aria-label="Upload image"
              title="Upload image"
              onPointerDown={warmBackend}
              onFocus={warmBackend}
              onClick={openPicker}
              disabled={analyzing}
            >
              <span style={{ fontSize: '18px' }}>📸</span>
            </button>
          )}
          <input
            ref={fileInputRef}
            type="file"
            accept="image/*"
            hidden
            disabled={analyzing}
            onChange={handleImageUpload}
          />
        </div>
        {!keywordHidden && (
          <div className="keyword-wrapper">
            <input
              type="text"
              aria-label={labelText}
              value={confirmedKeyword}
              onPointerDown={warmBackend}
              onFocus={warmBackend}
              onChange={(e) => setConfirmedKeyword(e.target.value)}
              placeholder="striped"
            />
          </div>
        )}
      </div>
      {analyzing && (
        <p className="analysis-progress" role="status" aria-live="polite">
          <span className="loading-spinner" aria-hidden="true" />
          Analyzing image… this can take a few seconds.
        </p>
      )}
      {previewOpen && backgroundImage && (
        <div
          className="lightbox-overlay"
          onClick={(event) => { if (event.target === event.currentTarget) closePreview(); }}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-label="Uploaded image preview"
            className="lightbox"
            ref={lightboxRef}
            tabIndex={-1}
            onKeyDown={(event) => { if (event.key === 'Escape') { event.preventDefault(); closePreview(); } }}
          >
            <button type="button" className="lightbox-close" aria-label="Close preview" onClick={closePreview} autoFocus>
              ×
            </button>
            <img src={backgroundImage} alt="Original uploaded photo, full size" />
          </div>
        </div>
      )}
    </div>
  );
}

export default SearchActionBar;
