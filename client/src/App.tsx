import { useState } from 'react';
import Header from './components/Header';
import ErrorBoundary from './components/ErrorBoundary';
import SearchActionBar from './components/SearchActionBar';
import StyleStrip from './components/StyleStrip';
import BrandExcludeBar from './components/BrandExcludeBar';
import KeywordSuggestions from './components/KeywordSuggestions';
import PreferencesPanel from './components/preferences/PreferencesPanel';
import ProductGrid from './components/product/ProductGrid';
import TraitSheet from './components/product/TraitSheet';
import LoadingIndicator from './components/LoadingIndicator';
import { useActions } from './state/actions';
import {
  selectLoading,
  selectRatingsUntilNewResults,
  selectRefreshingWithNewResults,
  selectUndoing,
  selectUndoPreview,
} from './state/search';
import { useStore } from './state/store';
import './styles/index.css';
import './styles/generic.css';

/** The view reads one state tree and sends intents; it owns no state and no effects. */
function App() {
  const { state } = useStore();
  const actions = useActions();
  const { analysis, filters, search, ui } = state;
  const [brandExcludeOpen, setBrandExcludeOpen] = useState(false);

  const loading = selectLoading(search);
  const refreshingWithNewResults = selectRefreshingWithNewResults(search);
  const ratingsUntilNewResults = selectRatingsUntilNewResults(search);
  const undoing = selectUndoing(search);
  const undoPreview = selectUndoPreview(search);
  const screen = ui.screen;

  const tunedItem = ui.traitSheetUrl
    ? search.products.find(product => product.url === ui.traitSheetUrl) ?? null
    : null;

  const errorMessage = (err: unknown) => (err instanceof Error ? err.message : String(err));

  const handleImageUpload = async (file: File | null) => {
    if (!file) return;
    try { await actions.analyzeImage(file); } catch (err) { actions.showError(errorMessage(err)); }
  };
  const handleScrape = async () => {
    try { await actions.search(); } catch (err) { actions.showError(errorMessage(err)); }
  };
  const handleToggleAesthetic = async (phrase: string) => {
    try { await actions.toggleAesthetic(phrase); } catch (err) { actions.showError(errorMessage(err)); }
  };
  const handleToggleExcludedBrand = async (brand: string) => {
    try { await actions.toggleExcludedBrand(brand); } catch (err) { actions.showError(errorMessage(err)); }
  };
  const handleClearExcludedBrands = async () => {
    try { await actions.clearExcludedBrands(); } catch (err) { actions.showError(errorMessage(err)); }
  };
  const handleFeedback = async (itemUrl: string, feedbackType: 'MORE' | 'LESS') => {
    try { await actions.submitFeedback(itemUrl, feedbackType); } catch (err) { actions.showError(errorMessage(err)); }
  };
  const handleConfirmUndo = async () => {
    try { await actions.confirmUndo(); } catch (err) { actions.showError(errorMessage(err)); }
  };

  return (
    <ErrorBoundary>
      <div className="app-shell day-mode">
        <Header />

        {screen === 'setup' ? (
          <main className="setup-screen">
            <section className="setup-stage" aria-label="Set up your search">
              {search.sessionToken != null && (
                <button type="button" className="setup-back" onClick={actions.backToResults}>← Back to results</button>
              )}
              <h1 className="setup-headline">Find something like it.</h1>
              <p className="setup-sub">Add a photo for an image search, or just type a word.</p>

              <div className="reference-row">
                <SearchActionBar
                  mode={analysis.mode}
                  confirmedKeyword={analysis.confirmedKeyword}
                  setConfirmedKeyword={actions.setConfirmedKeyword}
                  onImageUpload={handleImageUpload}
                  analyzing={analysis.loading}
                />

                {analysis.mode === 'image' && analysis.showSuggestions && (
                  <KeywordSuggestions
                    keywords={analysis.suggestedKeywords}
                    confirmedKeyword={analysis.confirmedKeyword}
                    onSelectKeyword={actions.selectKeyword}
                  />
                )}
              </div>

              <PreferencesPanel
                selectedSizes={filters.selectedSizes}
                toggleSize={actions.toggleSize}
                maxPrice={filters.maxPrice}
                setMaxPrice={actions.setMaxPrice}
                selectedCategory={filters.selectedCategory}
                setSelectedCategory={actions.setSelectedCategory}
                selectedColors={filters.selectedColors}
                toggleColour={actions.toggleColour}
                selectedConditions={filters.selectedConditions}
                toggleCondition={actions.toggleCondition}
                onScrape={handleScrape}
                onClearFilters={actions.clearFilters}
              />

              <p className="setup-footnote">A new search resets your ratings.</p>
            </section>
          </main>
        ) : (
          <main className="results-screen">
            <div className="results-topbar" role="status">
              <b>
                {screen === 'loading'
                  ? 'Loading results…'
                  : screen === 'empty'
                    ? 'No results'
                    : `${search.products.length} results for ${analysis.confirmedKeyword}`}
              </b>
              <div className="results-topbar-actions">
                {screen !== 'loading' && (
                  <button
                    type="button"
                    className={`results-exclude-brands${brandExcludeOpen || filters.excludedBrands.length > 0 ? ' is-active' : ''}`}
                    aria-expanded={brandExcludeOpen}
                    onClick={() => setBrandExcludeOpen(open => !open)}
                  >
                    Exclude brands
                    {filters.excludedBrands.length > 0 && (
                      <span className="results-exclude-badge">{filters.excludedBrands.length}</span>
                    )}
                  </button>
                )}
                <button type="button" className="results-edit" onClick={actions.editSearch}>Edit</button>
              </div>
            </div>

            {screen !== 'loading' && (
              <BrandExcludeBar
                open={brandExcludeOpen}
                excludedBrands={filters.excludedBrands}
                disabled={loading}
                onToggleBrand={handleToggleExcludedBrand}
                onClearAll={handleClearExcludedBrands}
              />
            )}

            {screen === 'loading' ? (
              <LoadingIndicator />
            ) : screen === 'empty' ? (
              <div className="empty-state">
                <h2>No listings matched these filters</h2>
                {filters.excludedBrands.length > 0 ? (
                  <p>
                    Excluded brands ({filters.excludedBrands.join(', ')}) may have filtered out all listings.
                  </p>
                ) : (
                  <p>Try a broader size, price or colour — or edit your search.</p>
                )}
                {filters.excludedBrands.length > 0 && (
                  <>
                    <button type="button" className="chip on" onClick={handleClearExcludedBrands}>
                      Clear brand exclusions
                    </button>{' '}
                  </>
                )}
                <button type="button" className="chip" onClick={actions.editSearch}>Edit search</button>{' '}
                <button type="button" className="chip" onClick={actions.clearFilters}>Clear filters</button>
              </div>
            ) : (
              <>
                <StyleStrip
                  active={search.aesthetics}
                  disabled={search.products.length === 0}
                  busy={loading}
                  onToggle={handleToggleAesthetic}
                />
                <ProductGrid products={search.products} onOpen={actions.openTraitSheet} disabled={loading} />
              </>
            )}

            <div className="fixed-status-bar results-bottom" role="status" aria-live="polite">
              {screen === 'loading' ? (
                <span>Searching Vinted…</span>
              ) : loading ? (
                <span><span className="loading-spinner loading-spinner--sm" aria-hidden="true" /> {refreshingWithNewResults ? 'Refreshing with new results…' : 'Reranking…'}</span>
              ) : search.undoStage === 'preview' ? (
                <span>↩ Undo last rating: {undoPreview} <button className="undo-bar-action" onClick={actions.requestUndo}>Undo</button></span>
              ) : (search.undoStage === 'confirming' || search.undoStage === 'undoing') ? (
                <span role="alert">Confirm undo: {undoPreview}?{' '}
                  {search.undoStage === 'confirming' && <button className="undo-bar-action" onClick={actions.cancelUndo}>Cancel</button>}
                  <button className="undo-bar-action undo-bar-action--confirm" onClick={handleConfirmUndo} disabled={undoing}>{undoing ? 'Undoing…' : 'Confirm'}</button>
                </span>
              ) : (
                <span>{search.products.length && ratingsUntilNewResults !== null
                  ? `${ratingsUntilNewResults} ${ratingsUntilNewResults === 1 ? 'rating' : 'ratings'} until new results`
                  : 'Tap a listing to rate it'}{' '}
                  <button className="undo-bar-action" disabled={!search.feedbacksSinceFetch} onClick={actions.requestUndo}>↩ Undo</button>
                </span>
              )}
            </div>
          </main>
        )}

        {tunedItem && (
          <TraitSheet
            item={tunedItem}
            appliedPicks={search.traitPicks[tunedItem.url]}
            profile={search.traitProfile}
            profileError={search.profileError}
            onClose={actions.closeTraitSheet}
            onApply={(picks) => actions.applyTraitPicks(tunedItem.url, picks)}
            onFeedback={(direction) => handleFeedback(tunedItem.url, direction)}
            onExcludeBrand={handleToggleExcludedBrand}
          />
        )}

        {ui.errorMessage && (
          <div className="toast toast-error" role="alert" onClick={actions.clearError}>
            {ui.errorMessage}
            <button className="toast-close" aria-label="Dismiss">×</button>
          </div>
        )}

      </div>
    </ErrorBoundary>
  );
}

export default App;
