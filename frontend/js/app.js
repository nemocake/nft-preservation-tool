/**
 * NFT Preservation Tool - Main Application
 */

function debounce(fn, delay) {
    let timer;
    return (...args) => {
        clearTimeout(timer);
        timer = setTimeout(() => fn(...args), delay);
    };
}

// Application State
const state = {
    mode: 'collection', // 'collection' is the root page; 'valuation' / 'single' are legacy hidden modes
    profile: {
        ethWallets: [],
        xtzWallets: [],
        alchemyKey: ''
    },
    walletNfts: [],
    hiddenNfts: new Set(),
    selectedNfts: new Set(),
    currentNetwork: 'ETH',
    candidatePairings: {},  // { "contract_tokenId": { tx_hash, amount, token, usd_value } }
    candidateData: null,    // response from /api/wallet/candidates
    collection: [],         // full collection metadata
    collectionFiltered: [], // filtered view
    collectionSort: { key: 'name', asc: true },
    valCurrency: 'crypto',  // 'crypto' or 'usd'
    valSort: { key: 'val_estimated_eth', dir: 'desc' },
    valCharts: {},
};

// Load state from localStorage
function loadState() {
    const saved = localStorage.getItem('nftToolState');
    if (saved) {
        const parsed = JSON.parse(saved);
        state.profile = parsed.profile || state.profile;
        state.hiddenNfts = new Set(parsed.hiddenNfts || []);
    }
}

// Save state to localStorage
function saveState() {
    localStorage.setItem('nftToolState', JSON.stringify({
        profile: state.profile,
        hiddenNfts: Array.from(state.hiddenNfts)
    }));
}

// DOM Elements
const elements = {
    // Mode — only valuation (legacy, hidden) and single (legacy, null-guarded) survive.
    btnSingleMode: document.getElementById('btn-single-mode'),
    collectionFilters: document.getElementById('collection-filters'),
    collectionEmptyState: document.getElementById('collection-empty-state'),
    singleLookupForm: document.getElementById('single-lookup-form'),

    // Collection
    collectionDisplay: document.getElementById('collection-display'),
    collectionTableBody: document.getElementById('collection-table-body'),
    collectionSearch: document.getElementById('collection-search'),
    collectionChainFilter: document.getElementById('collection-chain-filter'),
    collectionMediumFilter: document.getElementById('collection-medium-filter'),
    collectionStorageFilter: document.getElementById('collection-storage-filter'),
    collectionTotal: document.getElementById('collection-total'),
    collectionShowing: document.getElementById('collection-showing'),
    preservationSummary: document.getElementById('preservation-summary'),
    btnExportCollection: document.getElementById('btn-export-collection'),

    // Single lookup
    singleNetwork: document.getElementById('single-network'),
    singleContract: document.getElementById('single-contract'),
    singleToken: document.getElementById('single-token'),
    btnFetchSingle: document.getElementById('btn-fetch-single'),

    // Wallet tracker
    alchemyKey: document.getElementById('alchemy-key'),
    ethWalletsList: document.getElementById('eth-wallets-list'),
    xtzWalletsList: document.getElementById('xtz-wallets-list'),
    newEthWallet: document.getElementById('new-eth-wallet'),
    newXtzWallet: document.getElementById('new-xtz-wallet'),
    btnAddEth: document.getElementById('btn-add-eth'),
    btnAddXtz: document.getElementById('btn-add-xtz'),

    // Main content
    statusContainer: document.getElementById('status-container'),
    statusHeader: document.getElementById('status-header'),
    statusText: document.getElementById('status-text'),
    statusDetails: document.getElementById('status-details'),
    welcomeMessage: document.getElementById('welcome-message'),
    singleNftDisplay: document.getElementById('single-nft-display'),
    walletNftsDisplay: document.getElementById('wallet-nfts-display'),
    nftCount: document.getElementById('nft-count'),
    showHiddenToggle: document.getElementById('show-hidden-toggle'),
    btnExportAll: document.getElementById('btn-export-all'),
    btnViewSelected: document.getElementById('btn-view-selected'),
    btnExportSelected: document.getElementById('btn-export-selected'),
    nftGrid: document.getElementById('nft-grid'),

    // Selected view
    selectedView: document.getElementById('selected-view'),
    btnCloseSelected: document.getElementById('btn-close-selected'),
    selectedTableBody: document.getElementById('selected-table-body'),
    btnDownloadSelected: document.getElementById('btn-download-selected'),

    // Candidate review
    btnReviewNA: document.getElementById('btn-review-na'),
    candidatePanel: document.getElementById('candidate-panel'),
    candidateTimeWindow: document.getElementById('candidate-time-window'),
    btnScanCandidates: document.getElementById('btn-scan-candidates'),
    btnCloseCandidates: document.getElementById('btn-close-candidates'),
    candidateStatus: document.getElementById('candidate-status'),
    candidateStatusText: document.getElementById('candidate-status-text'),
    candidateList: document.getElementById('candidate-list'),
    candidateFooter: document.getElementById('candidate-footer'),
    candidatePairingCount: document.getElementById('candidate-pairing-count'),
    btnApplyPairings: document.getElementById('btn-apply-pairings'),

    // Valuation
    btnValuationMode: document.getElementById('btn-valuation-mode'),
    valuationFilters: document.getElementById('valuation-filters'),
    valuationDisplay: document.getElementById('valuation-display'),
    valuationTableBody: document.getElementById('valuation-table-body'),
    valSearch: document.getElementById('val-search'),
    valEditionFilter: document.getElementById('val-edition-filter'),
    valSort: document.getElementById('val-sort'),
    valSummaryCards: document.getElementById('val-summary-cards'),
    valLastRun: document.getElementById('val-last-run'),
    valSidebarStats: document.getElementById('val-sidebar-stats'),

    // Modal
    modalOverlay: document.getElementById('modal-overlay'),
    modalContent: document.getElementById('modal-content'),
    modalClose: document.getElementById('modal-close')
};

// Initialize
function init() {
    loadState();
    setupEventListeners();
    renderProfile();
    startPriceTicker();
    // Load hot/vault wallet classes for the Owner column tier badges.
    // loadWalletClasses() populates both _walletClasses (the tiered view)
    // and _configuredVaults (flat legacy list) so older call sites still work.
    window._walletClasses = { hot: new Set(), vault: new Set() };
    window._configuredVaults = [];
    loadWalletClasses();
    // Collection is the root page. setMode() kicks off loadCollection(),
    // which chooses welcome / empty-state / table based on stats.total.
    setMode('collection');
    // Show onboarding on every visit unless the user has opted out.
    if (localStorage.getItem('nftToolOnboardingDismissed') !== '1') {
        openOnboarding();
    }
    // Instantly restore the "update available" dot if we had one last session,
    // then fire a fresh check — avoids a flicker between page load and
    // /api/db/version response.
    applyCachedUpdateDot();
    checkToolVersion();
}

// ---------------------------------------------------------------------------
// Version / auto-update check
// ---------------------------------------------------------------------------

const VERSION_DOT_CACHE_KEY = 'nftToolUpdateAvailable';

function applyCachedUpdateDot() {
    try {
        const raw = localStorage.getItem(VERSION_DOT_CACHE_KEY);
        if (!raw) return;
        const { updateAvailable, ts } = JSON.parse(raw);
        // Trust the cached indicator for 30 minutes, then re-check.
        if (Date.now() - ts > 30 * 60 * 1000) return;
        setUpdateDot(updateAvailable);
    } catch {}
}

function setUpdateDot(on) {
    const btn = document.getElementById('btn-show-onboarding');
    if (!btn) return;
    btn.classList.toggle('has-update', !!on);
}

async function checkToolVersion() {
    try {
        const r = await fetch(`${API_BASE}/db/version`);
        if (!r.ok) return renderVersionUnknown();
        const v = await r.json();
        renderVersion(v);
        try {
            localStorage.setItem(VERSION_DOT_CACHE_KEY, JSON.stringify({
                updateAvailable: !!v.update_available,
                ts: Date.now(),
            }));
        } catch {}
    } catch {
        renderVersionUnknown();
    }
}

function renderVersion(v) {
    const box = document.getElementById('onboarding-version');
    const shaEl = document.getElementById('version-sha');
    const dateEl = document.getElementById('version-date');
    const statusEl = document.getElementById('version-status');
    const hintEl = document.getElementById('version-update-hint');
    if (!box || !shaEl || !statusEl) return;

    // ZIP-download install: no git info to show at all.
    if (!v.is_git_repo) {
        box.style.display = 'none';
        setUpdateDot(false);
        return;
    }

    box.style.display = '';
    const localSha = (v.local && v.local.sha) ? v.local.sha.slice(0, 7) : '—';
    shaEl.textContent = localSha;

    const localDate = v.local && v.local.date ? v.local.date.slice(0, 10) : '';
    dateEl.textContent = localDate ? `(${localDate})` : '';

    statusEl.className = 'version-status';
    hintEl.style.display = 'none';

    if (v.error) {
        statusEl.classList.add('version-status-error');
        statusEl.textContent = v.error === 'network'
            ? '? Couldn\'t check — offline'
            : v.error === 'rate_limited'
                ? '? Couldn\'t check — GitHub rate-limited'
                : '? Couldn\'t check for updates';
        setUpdateDot(false);
        return;
    }

    if (v.update_available && v.behind_by > 0) {
        statusEl.classList.add('version-status-behind');
        const n = v.behind_by;
        const when = v.remote && v.remote.date ? ` · updated ${v.remote.date.slice(0, 10)}` : '';
        statusEl.textContent = `● ${n} commit${n === 1 ? '' : 's'} behind${when}`;
        hintEl.style.display = '';
        setUpdateDot(true);
    } else {
        statusEl.classList.add('version-status-ok');
        statusEl.textContent = '✓ Up to date';
        setUpdateDot(false);
    }
}

function renderVersionUnknown() {
    const box = document.getElementById('onboarding-version');
    const statusEl = document.getElementById('version-status');
    if (!box || !statusEl) return;
    box.style.display = '';
    statusEl.className = 'version-status version-status-error';
    statusEl.textContent = '? Couldn\'t check for updates';
    setUpdateDot(false);
}

// ---------------------------------------------------------------------------
// Onboarding modal
// ---------------------------------------------------------------------------
function openOnboarding() {
    const overlay = document.getElementById('onboarding-modal-overlay');
    const checkbox = document.getElementById('onboarding-dismiss-checkbox');
    if (!overlay) return;
    // Always reset the checkbox when opening so re-opens via the About button
    // don't show a pre-ticked state from a prior close.
    if (checkbox) checkbox.checked = false;
    overlay.style.display = 'flex';
}

function closeOnboarding() {
    const overlay = document.getElementById('onboarding-modal-overlay');
    const checkbox = document.getElementById('onboarding-dismiss-checkbox');
    if (!overlay) return;
    if (checkbox && checkbox.checked) {
        localStorage.setItem('nftToolOnboardingDismissed', '1');
    }
    overlay.style.display = 'none';
}

// ---------------------------------------------------------------------------
// Live Price Ticker
// ---------------------------------------------------------------------------
async function fetchLivePrices() {
    try {
        const resp = await fetch('https://api.coingecko.com/api/v3/simple/price?ids=ethereum,tezos&vs_currencies=usd&include_24hr_change=true');
        if (!resp.ok) return null;
        return await resp.json();
    } catch { return null; }
}

async function updatePriceTicker() {
    const data = await fetchLivePrices();
    if (!data) return;

    const ethEl = document.getElementById('ticker-eth-price');
    const ethChg = document.getElementById('ticker-eth-change');
    const xtzEl = document.getElementById('ticker-xtz-price');
    const xtzChg = document.getElementById('ticker-xtz-change');
    const updEl = document.getElementById('ticker-updated');

    if (data.ethereum) {
        const price = data.ethereum.usd;
        const change = data.ethereum.usd_24h_change;
        ethEl.textContent = '$' + price.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
        if (change != null) {
            const sign = change >= 0 ? '+' : '';
            ethChg.textContent = `${sign}${change.toFixed(2)}%`;
            ethChg.className = 'ticker-change ' + (change >= 0 ? 'up' : 'down');
        }
        state.livePrices = state.livePrices || {};
        state.livePrices.eth = price;
    }
    if (data.tezos) {
        const price = data.tezos.usd;
        const change = data.tezos.usd_24h_change;
        xtzEl.textContent = '$' + price.toFixed(4);
        if (change != null) {
            const sign = change >= 0 ? '+' : '';
            xtzChg.textContent = `${sign}${change.toFixed(2)}%`;
            xtzChg.className = 'ticker-change ' + (change >= 0 ? 'up' : 'down');
        }
        state.livePrices = state.livePrices || {};
        state.livePrices.xtz = price;
    }

    if (updEl) {
        const now = new Date();
        updEl.textContent = now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    }
}

function startPriceTicker() {
    updatePriceTicker();
    setInterval(updatePriceTicker, 60000); // refresh every 60s
}

// Event Listeners
function setupEventListeners() {
    // Legacy mode buttons (valuation is hidden; single was removed from UI).
    elements.btnValuationMode.addEventListener('click', () => setMode('valuation'));
    if (elements.btnSingleMode) {
        elements.btnSingleMode.addEventListener('click', () => setMode('single'));
    }

    // Collection filters
    elements.collectionSearch.addEventListener('input', debounce(filterCollection, 300));
    elements.collectionChainFilter.addEventListener('change', filterCollection);
    elements.collectionMediumFilter?.addEventListener('change', filterCollection);
    const platformFilter = document.getElementById('collection-platform-filter');
    if (platformFilter) platformFilter.addEventListener('change', filterCollection);
    const backupFilter = document.getElementById('collection-backup-filter');
    if (backupFilter) backupFilter.addEventListener('change', filterCollection);
    const categoryFilter = document.getElementById('collection-category-filter');
    if (categoryFilter) categoryFilter.addEventListener('change', filterCollection);
    const custodyFilter = document.getElementById('collection-custody-filter');
    if (custodyFilter) custodyFilter.addEventListener('change', filterCollection);
    const sortSelect = document.getElementById('collection-sort-select');
    if (sortSelect) sortSelect.addEventListener('change', filterCollection);
    elements.btnExportCollection.addEventListener('click', exportCollection);

    // Valuation filters
    if (elements.valSearch) elements.valSearch.addEventListener('input', debounce(loadValuation, 300));
    if (elements.valEditionFilter) elements.valEditionFilter.addEventListener('change', loadValuation);
    if (elements.valSort) elements.valSort.addEventListener('change', () => {
        state.valSort.key = elements.valSort.value;
        // Reset to sensible default direction
        state.valSort.dir = (elements.valSort.value === 'name' || elements.valSort.value === 'artist' || elements.valSort.value === 'acq_number') ? 'asc' : 'desc';
        _updateValSortArrows();
        loadValuation();
    });

    // Valuation table header sorting
    document.querySelectorAll('.val-sortable').forEach(th => {
        th.addEventListener('click', () => {
            const key = th.dataset.sort;
            if (state.valSort.key === key) {
                state.valSort.dir = state.valSort.dir === 'desc' ? 'asc' : 'desc';
            } else {
                state.valSort.key = key;
                state.valSort.dir = (key === 'name' || key === 'artist' || key === 'acq_number' || key === 'edition_type') ? 'asc' : 'desc';
            }
            _updateValSortArrows();
            loadValuation();
        });
    });

    // Currency toggle
    document.querySelectorAll('#val-currency-toggle .toggle-btn').forEach(btn => {
        btn.addEventListener('click', () => {
            document.querySelectorAll('#val-currency-toggle .toggle-btn').forEach(b => b.classList.remove('active'));
            btn.classList.add('active');
            state.valCurrency = btn.dataset.mode;
            // Re-fetch if sorting by value (sort order changes between crypto/usd)
            if (state.valSort.key === 'val_estimated_eth') {
                loadValuation();
            } else if (state.valData) {
                renderValSummary(state.valData.summary);
                renderValTable(state.valData.items);
                renderValSidebarStats(state.valData.summary);
                const bd = document.getElementById('val-breakdown-details');
                if (bd && bd.open) renderValBreakdown(state.valData.items, state.valData.summary);
            }
        });
    });
    document.querySelectorAll('.col-sortable').forEach(th => {
        th.addEventListener('click', () => sortCollection(th.dataset.sort));
    });

    // Breakdown charts - render when opened
    const breakdownEl = document.getElementById('val-breakdown-details');
    if (breakdownEl) {
        breakdownEl.addEventListener('toggle', () => {
            if (breakdownEl.open && state.valData) {
                renderValBreakdown(state.valData.items, state.valData.summary);
            }
        });
    }

    // Detail panel close
    const detailClose = document.getElementById('detail-close');
    if (detailClose) detailClose.addEventListener('click', () => {
        document.getElementById('detail-overlay').style.display = 'none';
    });
    const detailOverlay = document.getElementById('detail-overlay');
    if (detailOverlay) detailOverlay.addEventListener('click', (e) => {
        if (e.target === detailOverlay) detailOverlay.style.display = 'none';
    });

    // Data URI links — open in new tab
    document.addEventListener('click', (e) => {
        const link = e.target.closest('.data-uri-link');
        if (!link) return;
        e.preventDefault();
        const dataUri = link.getAttribute('data-uri');
        if (!dataUri) return;
        const w = window.open('', '_blank');
        if (!w) return;
        if (dataUri.startsWith('data:application/json')) {
            // On-chain metadata JSON — decode and display readable metadata
            try {
                const b64 = dataUri.split(',')[1];
                const meta = JSON.parse(atob(b64));
                let html = `<html><head><title>${meta.name || 'Token Metadata'}</title>
<style>*{margin:0;box-sizing:border-box}body{background:#011015;color:#efe9d8;font-family:"Courier New",monospace;padding:2em;max-width:900px;margin:0 auto}
h1{color:#ff4c00;font-size:1.4em;margin-bottom:.5em}h2{color:#02b0f4;font-size:1em;margin:1.5em 0 .5em;text-transform:uppercase}
p{line-height:1.6;margin-bottom:.5em;white-space:pre-wrap}.attr{display:inline-block;background:#0a1a20;border:1px solid #1a3040;padding:.3em .6em;margin:.2em .3em .2em 0;font-size:.85em}
.attr-type{color:#02b0f4}.attr-val{color:#efe9d8}img,svg{max-width:100%;max-height:400px;margin:1em 0;background:#0a1a20}
a{color:#02b0f4}pre{background:#0a1a20;padding:1em;overflow-x:auto;font-size:.8em;margin-top:1em;white-space:pre-wrap;word-break:break-all}</style></head><body>`;
                html += `<h1>${meta.name || 'Untitled'}</h1>`;
                if (meta.description) html += `<p>${meta.description}</p>`;
                if (meta.attributes && meta.attributes.length) {
                    html += `<h2>Attributes</h2><div>`;
                    for (const a of meta.attributes) {
                        html += `<span class="attr"><span class="attr-type">${a.trait_type || a.name || ''}:</span> <span class="attr-val">${a.value}</span></span>`;
                    }
                    html += `</div>`;
                }
                // Show image preview if present
                const img = meta.image || '';
                if (img.startsWith('data:image/svg')) {
                    html += `<h2>Image</h2><img src="${img}">`;
                } else if (img.startsWith('ipfs://')) {
                    html += `<h2>Image</h2><img src="https://ipfs.io/ipfs/${img.slice(7)}">`;
                } else if (img.startsWith('http')) {
                    html += `<h2>Image</h2><img src="${img}">`;
                }
                // Link to animation if present
                const anim = meta.animation_url || '';
                if (anim) {
                    let animHref = anim;
                    if (anim.startsWith('data:text/html')) animHref = 'javascript:void(0)';
                    else if (anim.startsWith('ipfs://')) animHref = 'https://ipfs.io/ipfs/' + anim.slice(7);
                    html += `<h2>Animation</h2><p><a href="${animHref}" target="_blank">${anim.length > 80 ? anim.slice(0, 80) + '...' : anim}</a></p>`;
                }
                // Show raw JSON
                const rawJson = JSON.parse(atob(b64));
                // Truncate long data URIs in display
                for (const k of Object.keys(rawJson)) {
                    if (typeof rawJson[k] === 'string' && rawJson[k].length > 200 && rawJson[k].startsWith('data:')) {
                        rawJson[k] = rawJson[k].slice(0, 80) + '... [' + rawJson[k].length + ' chars]';
                    }
                }
                html += `<h2>Raw JSON</h2><pre>${JSON.stringify(rawJson, null, 2)}</pre>`;
                html += `</body></html>`;
                w.document.write(html);
            } catch (err) {
                w.document.write('<html><body style="margin:0;background:#011015;color:#efe9d8;font-family:monospace;padding:2em"><p>Failed to decode token URI: ' + err.message + '</p></body></html>');
            }
        } else if (dataUri.startsWith('data:image/svg')) {
            w.document.write('<html><body style="margin:0;background:#111;display:flex;align-items:center;justify-content:center;min-height:100vh"><img src="' + dataUri + '" style="max-width:100%;max-height:100vh"></body></html>');
        } else if (dataUri.startsWith('data:text/html')) {
            const htmlContent = atob(dataUri.split(',')[1]);
            w.document.write(htmlContent);
        } else {
            w.document.write('<html><body style="margin:0;background:#111;display:flex;align-items:center;justify-content:center;min-height:100vh"><img src="' + dataUri + '" style="max-width:100%;max-height:100vh"></body></html>');
        }
        w.document.close();
    });

    // Open backup artwork in new tab
    document.addEventListener('click', (e) => {
        const btn = e.target.closest('.open-folder-btn');
        if (!btn) return;
        e.preventDefault();
        const backupPath = btn.getAttribute('data-path');
        if (!backupPath) return;
        const parts = backupPath.replace(/\\/g, '/').split('/');
        const folder = parts[parts.length - 1] || parts[parts.length - 2];
        const ext = btn.getAttribute('data-ext') || '.html';
        const medium = btn.getAttribute('data-medium') || '';
        // Software pieces: always try .html first (the runnable artwork)
        const tryExts = medium === 'Software'
            ? ['.html', ext, '.png', '.jpg', '.mp4', '.svg']
            : [ext, '.html', '.png', '.jpg', '.mp4', '.svg'];
        // Deduplicate
        const exts = tryExts.filter((v, i, a) => a.indexOf(v) === i);
        const tryOpen = async () => {
            for (const e of exts) {
                const url = `/backups/${folder}/artwork${e}`;
                const res = await fetch(url, { method: 'HEAD' });
                if (res.ok) { window.open(url, '_blank'); return true; }
            }
            return false;
        };
        btn.textContent = 'Opening...';
        tryOpen().then(ok => {
            btn.textContent = ok ? 'Opened' : 'Not found';
            setTimeout(() => btn.textContent = 'View', 2000);
        });
    });

    // ESC closes panels
    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') {
            const detail = document.getElementById('detail-overlay');
            if (detail && detail.style.display !== 'none') {
                detail.style.display = 'none';
                return;
            }
            const onboarding = document.getElementById('onboarding-modal-overlay');
            if (onboarding && onboarding.style.display !== 'none') {
                closeOnboarding();
                return;
            }
            if (elements.modalOverlay.style.display !== 'none') {
                closeModal();
            }
        }
    });

    // Import buttons
    document.querySelectorAll('.btn-import').forEach(btn => {
        btn.addEventListener('click', async () => {
            const source = btn.dataset.source;
            const statusEl = document.getElementById('import-status');
            btn.disabled = true;
            statusEl.textContent = `Running ${source} import...`;
            try {
                const result = await api.triggerImport(source);
                statusEl.textContent = JSON.stringify(result);
                loadCollection(); // Refresh
            } catch (e) {
                statusEl.textContent = `Error: ${e.message}`;
            }
            btn.disabled = false;
        });
    });
    const recomputeBtn = document.getElementById('btn-recompute');
    if (recomputeBtn) recomputeBtn.addEventListener('click', async () => {
        const originalText = recomputeBtn.textContent;
        recomputeBtn.disabled = true;
        recomputeBtn.textContent = 'Recomputing...';
        try {
            const result = await api.triggerRecomputeScores();
            recomputeBtn.textContent = `✓ Updated ${result.updated} items`;
            loadCollection();
            setTimeout(() => {
                recomputeBtn.textContent = originalText;
                recomputeBtn.disabled = false;
            }, 2500);
        } catch (e) {
            recomputeBtn.textContent = `Error: ${e.message}`;
            setTimeout(() => {
                recomputeBtn.textContent = originalText;
                recomputeBtn.disabled = false;
            }, 3000);
        }
    });

    // Backfill buttons
    const backfillEthBtn = document.getElementById('btn-backfill-eth');
    if (backfillEthBtn) backfillEthBtn.addEventListener('click', async () => {
        const statusEl = document.getElementById('import-status');
        const apiKey = document.getElementById('alchemy-key')?.value || localStorage.getItem('alchemy_key') || '';
        if (!apiKey) {
            statusEl.textContent = 'Error: Set Alchemy API key in Wallet Profile first';
            return;
        }
        backfillEthBtn.disabled = true;
        statusEl.textContent = 'Backfilling ETH metadata via Alchemy...';
        try {
            const result = await api.triggerBackfillEth(apiKey);
            statusEl.textContent = `ETH: ${result.updated} updated, ${result.failed} failed, ${result.skipped} skipped`;
            loadCollection();
        } catch (e) {
            statusEl.textContent = `Error: ${e.message}`;
        }
        backfillEthBtn.disabled = false;
    });

    const backfillXtzBtn = document.getElementById('btn-backfill-xtz');
    if (backfillXtzBtn) backfillXtzBtn.addEventListener('click', async () => {
        const statusEl = document.getElementById('import-status');
        backfillXtzBtn.disabled = true;
        statusEl.textContent = 'Backfilling XTZ metadata via TzKT...';
        try {
            const result = await api.triggerBackfillXtz();
            statusEl.textContent = `XTZ: ${result.updated} updated, ${result.failed} failed, ${result.skipped} skipped`;
            loadCollection();
        } catch (e) {
            statusEl.textContent = `Error: ${e.message}`;
        }
        backfillXtzBtn.disabled = false;
    });

    const downloadBtn = document.getElementById('btn-download-backups');
    if (downloadBtn) downloadBtn.addEventListener('click', async () => {
        const statusEl = document.getElementById('import-status');
        downloadBtn.disabled = true;
        statusEl.textContent = 'Downloading missing backups (this may take a while)...';
        try {
            const result = await api.triggerDownloadBackups();
            statusEl.textContent = `Backups: ${result.downloaded} downloaded, ${result.failed} failed, ${result.partial} partial, ${result.skipped} skipped`;
            loadCollection();
        } catch (e) {
            statusEl.textContent = `Error: ${e.message}`;
        }
        downloadBtn.disabled = false;
    });

    // Single lookup
    elements.btnFetchSingle.addEventListener('click', fetchSingleNFT);

    // Profile
    const alchemyStatusEl = document.getElementById('alchemy-key-status');
    const setAlchemyStatus = (msg, kind = 'saved') => {
        if (!alchemyStatusEl) return;
        alchemyStatusEl.textContent = msg;
        alchemyStatusEl.className = 'alchemy-key-status' + (msg ? ' is-' + kind : '');
    };

    // Persist the key to .env when the user commits it (tab-out or Enter).
    // Keeps localStorage in sync for the current session. Backend writes it
    // atomically so a half-save can't corrupt .env.
    const saveAlchemyKey = async () => {
        const key = elements.alchemyKey.value.trim();
        state.profile.alchemyKey = key;
        saveState();
        if (!key) {
            setAlchemyStatus('');
            return;
        }
        setAlchemyStatus('saving...', 'pending');
        try {
            const resp = await fetch(`${API_BASE}/db/config/alchemy-key`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ api_key: key }),
            });
            if (resp.ok) {
                setAlchemyStatus('✓ saved to .env');
            } else {
                const body = await resp.json().catch(() => ({}));
                setAlchemyStatus(`save failed: ${body.error || resp.status}`, 'error');
            }
        } catch (err) {
            setAlchemyStatus(`save failed: ${err.message}`, 'error');
        }
    };
    elements.alchemyKey.addEventListener('change', saveAlchemyKey);
    elements.alchemyKey.addEventListener('blur', saveAlchemyKey);

    // On page load, confirm whether the backend already has a key persisted.
    fetch(`${API_BASE}/db/config/alchemy-key`).then(r => r.json()).then(data => {
        if (data && data.has_key) setAlchemyStatus('✓ saved to .env');
    }).catch(() => {});

    elements.btnAddEth.addEventListener('click', addEthWallet);
    elements.btnAddXtz.addEventListener('click', addXtzWallet);

    // Scan all wallets button
    const scanBtn = document.getElementById('btn-scan-all-wallets');
    const scanStatus = document.getElementById('scan-status');

    // Render the scan-status line based on live progress from the backend.
    // Phase keys map to short labels so the sidebar explains each step
    // rather than just counting items.
    const PHASE_LABELS = {
        starting: 'Starting scan',
        fetching_eth: 'Fetching ETH transfers',
        upserting_eth: 'Saving ETH items',
        pricing_eth: 'Fetching ETH prices',
        fetching_xtz: 'Fetching XTZ transfers',
        upserting_xtz: 'Saving XTZ items',
        resolving_artists: 'Resolving artist names',
        pricing_xtz: 'Fetching XTZ prices',
        classifying: 'Classifying platform / medium',
        init_folders: 'Initializing backup folders',
        done: 'Done',
        warning_no_alchemy_key: '⚠ Missing Alchemy key',
    };
    function renderScanStatus(progress, newItems) {
        if (!scanStatus) return;
        if (!progress || !progress.phase) {
            scanStatus.textContent = 'Starting scan...';
            return;
        }
        const label = PHASE_LABELS[progress.phase] || progress.phase;
        const counter = progress.total > 0
            ? ` (${progress.current || 0}/${progress.total})`
            : '';
        const detail = progress.message ? `: ${progress.message}` : '';
        const addedNote = newItems > 0 ? ` · +${newItems} new` : '';
        // Prefer the precise message when it already contains counter info,
        // otherwise compose "Label (current/total)".
        if (progress.message && /\d+\/\d+/.test(progress.message)) {
            scanStatus.textContent = `${progress.message}${addedNote}`;
        } else {
            scanStatus.textContent = `${label}${counter}${addedNote}`;
        }
    }

    if (scanBtn) {
        scanBtn.addEventListener('click', async () => {
            scanBtn.disabled = true;
            scanBtn.textContent = 'Scanning...';
            renderScanStatus({ phase: 'starting', message: 'Starting scan...' }, 0);

            // Get current count before scan
            let beforeCount = 0;
            try {
                const statsResp = await fetch(`${API_BASE}/db/stats`);
                const stats = await statsResp.json();
                beforeCount = stats.total || 0;
            } catch {}

            try {
                // Thread the UI-entered Alchemy key through to the backend.
                // Without this, the backend falls back to ALCHEMY_API_KEY
                // from .env — and scans with a UI-only key silently skip ETH.
                const apiKey = state.profile.alchemyKey || elements.alchemyKey.value || '';
                await fetch(`${API_BASE}/db/wallets/scan`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ api_key: apiKey }),
                });

                // Poll both stats AND scan-status so the sidebar shows the
                // current phase (Fetching → Saving → Pricing → Classifying →
                // Initializing folders → Done) rather than just a total count.
                let polls = 0;
                let lastTotal = beforeCount;
                const finalize = (message) => {
                    clearInterval(poll);
                    scanBtn.textContent = 'Scan All Wallets';
                    scanBtn.disabled = false;
                    scanStatus.textContent = message;
                    loadCollection();
                };
                const poll = setInterval(async () => {
                    polls++;
                    try {
                        const [sResp, progResp] = await Promise.all([
                            fetch(`${API_BASE}/db/stats`),
                            fetch(`${API_BASE}/db/wallets/scan/status`),
                        ]);
                        const s = await sResp.json();
                        const progress = progResp.ok ? await progResp.json() : {};
                        const newItems = Math.max(0, (s.total || 0) - beforeCount);

                        renderScanStatus(progress, newItems);

                        if (s.total > lastTotal) {
                            lastTotal = s.total;
                            loadCollection();
                        }

                        if (progress && progress.phase === 'done' && !progress.active) {
                            finalize(`Done. ${s.total} items total${newItems > 0 ? `, ${newItems} new` : ''}.`);
                            return;
                        }

                        if (polls > 120) {
                            finalize(`Done. ${s.total} items total${newItems > 0 ? `, ${newItems} new` : ''}.`);
                        }
                    } catch {}
                }, 2000);

                // Also stop polling after 10 min max
                setTimeout(() => {
                    clearInterval(poll);
                    scanBtn.textContent = 'Scan All Wallets';
                    scanBtn.disabled = false;
                    loadCollection();
                }, 300000);

            } catch (err) {
                scanStatus.textContent = 'Scan failed: ' + err.message;
                scanBtn.textContent = 'Scan All Wallets';
                scanBtn.disabled = false;
            }
        });
    }

    // Actions
    elements.showHiddenToggle.addEventListener('change', renderNFTGrid);
    elements.btnExportAll.addEventListener('click', exportAllNFTs);
    elements.btnViewSelected.addEventListener('click', showSelectedView);
    elements.btnExportSelected.addEventListener('click', exportSelectedNFTs);
    elements.btnCloseSelected.addEventListener('click', hideSelectedView);
    elements.btnDownloadSelected.addEventListener('click', downloadSelectedCSV);

    // Candidate review
    elements.btnReviewNA.addEventListener('click', openCandidateReview);
    elements.btnScanCandidates.addEventListener('click', scanForCandidates);
    elements.btnCloseCandidates.addEventListener('click', closeCandidateReview);
    elements.btnApplyPairings.addEventListener('click', applyPairings);

    // Modal
    elements.modalClose.addEventListener('click', closeModal);
    elements.modalOverlay.addEventListener('click', (e) => {
        if (e.target === elements.modalOverlay) closeModal();
    });

    // Onboarding modal
    const onboardingOverlay = document.getElementById('onboarding-modal-overlay');
    const onboardingClose = document.getElementById('onboarding-modal-close');
    const onboardingStart = document.getElementById('onboarding-start-btn');
    const onboardingTrigger = document.getElementById('btn-show-onboarding');
    const welcomeTrigger = document.getElementById('welcome-show-onboarding');
    if (onboardingOverlay) {
        if (onboardingClose) onboardingClose.addEventListener('click', closeOnboarding);
        if (onboardingStart) onboardingStart.addEventListener('click', closeOnboarding);
        onboardingOverlay.addEventListener('click', (e) => {
            if (e.target === onboardingOverlay) closeOnboarding();
        });
        if (onboardingTrigger) {
            onboardingTrigger.addEventListener('click', (e) => {
                e.preventDefault();
                openOnboarding();
            });
        }
        if (welcomeTrigger) {
            welcomeTrigger.addEventListener('click', (e) => {
                e.preventDefault();
                openOnboarding();
            });
        }
    }

    // Copy-to-clipboard for the update command shown in the version panel.
    const versionCopy = document.getElementById('btn-version-cmd-copy');
    if (versionCopy) {
        versionCopy.addEventListener('click', () => {
            navigator.clipboard.writeText('python manage.py update').then(() => {
                const prev = versionCopy.textContent;
                versionCopy.textContent = 'Copied!';
                setTimeout(() => { versionCopy.textContent = prev; }, 1500);
            }).catch(() => {});
        });
    }

    // Scoring info modal
    const scoringBtn = document.getElementById('scoring-info-btn');
    const scoringOverlay = document.getElementById('scoring-modal-overlay');
    const scoringClose = document.getElementById('scoring-modal-close');
    if (scoringBtn && scoringOverlay) {
        scoringBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            scoringOverlay.style.display = 'flex';
        });
        scoringClose.addEventListener('click', () => {
            scoringOverlay.style.display = 'none';
        });
        scoringOverlay.addEventListener('click', (e) => {
            if (e.target === scoringOverlay) scoringOverlay.style.display = 'none';
        });
    }

    // Valuation info modal
    const valInfoBtn = document.getElementById('valuation-info-btn');
    const valInfoOverlay = document.getElementById('valuation-modal-overlay');
    const valInfoClose = document.getElementById('valuation-modal-close');
    if (valInfoBtn && valInfoOverlay) {
        valInfoBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            valInfoOverlay.style.display = 'flex';
        });
        valInfoClose.addEventListener('click', () => {
            valInfoOverlay.style.display = 'none';
        });
        valInfoOverlay.addEventListener('click', (e) => {
            if (e.target === valInfoOverlay) valInfoOverlay.style.display = 'none';
        });
    }

    // Valuation data management buttons
    _initValDataMgmt();

    // Load saved API key
    if (state.profile.alchemyKey) {
        elements.alchemyKey.value = state.profile.alchemyKey;
    }
}

// Mode Management
// Collection is the root page; sidebar filters stay visible always.
// Valuation / single remain as legacy hidden paths.
function setMode(mode) {
    state.mode = mode;

    elements.btnValuationMode.classList.toggle('active', mode === 'valuation');
    if (elements.btnSingleMode) elements.btnSingleMode.classList.toggle('active', mode === 'single');

    elements.valuationFilters.style.display = mode === 'valuation' ? 'block' : 'none';
    if (elements.singleLookupForm) elements.singleLookupForm.style.display = mode === 'single' ? 'block' : 'none';

    // Legacy main-content panels — hidden unless their mode is active.
    elements.valuationDisplay.style.display = 'none';
    elements.singleNftDisplay.style.display = 'none';
    elements.walletNftsDisplay.style.display = 'none';
    elements.selectedView.style.display = 'none';

    if (mode === 'collection') {
        // loadCollection() decides welcome / empty-state / table display based on stats.
        loadCollection();
    } else if (mode === 'valuation') {
        loadValuation();
    }
}

// Profile Management
async function renderProfile() {
    // Fetch wallets from DB
    try {
        const resp = await fetch(`${API_BASE}/db/wallets`);
        const wallets = await resp.json();
        state._dbWallets = wallets;

        const ethWallets = wallets.filter(w => w.chain === 'ETH');
        const xtzWallets = wallets.filter(w => w.chain === 'XTZ');

        const walletRow = w => `
            <div class="wallet-item">
                <code class="wallet-addr" title="${w.address}">${w.address.slice(0, 8)}...${w.address.slice(-4)}</code>
                <button class="wallet-copy-btn" onclick="copyWalletAddr(this, '${w.address}')" title="Copy full address">Copy</button>
                ${w.label ? `<span style="opacity:0.5;font-size:0.7rem;margin-left:4px">${w.label}</span>` : ''}
                <button class="wallet-class-pill ${w.is_vault ? 'is-vault' : 'is-hot'}"
                        onclick="toggleWalletClass(${w.id}, ${w.is_vault ? 0 : 1})"
                        title="Click to ${w.is_vault ? 'mark as hot wallet' : 'mark as cold/vault'}">
                    ${w.is_vault ? '&#x1F512; Vault' : '&#x1F525; Hot'}
                </button>
                <button onclick="removeDbWallet(${w.id})" title="Remove wallet">×</button>
            </div>
        `;

        elements.ethWalletsList.innerHTML =
            ethWallets.map(walletRow).join('') ||
            '<div style="opacity:0.4;font-size:0.75rem">No ETH wallets added</div>';
        elements.xtzWalletsList.innerHTML =
            xtzWallets.map(walletRow).join('') ||
            '<div style="opacity:0.4;font-size:0.75rem">No XTZ wallets added</div>';

        // Sync to local state for wallet tracker usage
        state.profile.ethWallets = ethWallets.map(w => w.address);
        state.profile.xtzWallets = xtzWallets.map(w => w.address);
    } catch (err) {
        console.warn('Failed to load wallets:', err);
    }
}

async function addEthWallet() {
    const wallet = elements.newEthWallet.value.trim();
    if (wallet && wallet.startsWith('0x') && wallet.length === 42) {
        await fetch(`${API_BASE}/db/wallets`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ address: wallet, chain: 'ETH' }),
        });
        renderProfile();
        elements.newEthWallet.value = '';
    } else {
        alert('Invalid Ethereum address');
    }
}

async function addXtzWallet() {
    const wallet = elements.newXtzWallet.value.trim();
    if (wallet && (wallet.startsWith('tz1') || wallet.startsWith('tz2') || wallet.startsWith('tz3') || wallet.startsWith('KT1'))) {
        await fetch(`${API_BASE}/db/wallets`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ address: wallet, chain: 'XTZ' }),
        });
        renderProfile();
        elements.newXtzWallet.value = '';
    } else {
        alert('Invalid Tezos address');
    }
}

async function removeDbWallet(walletId) {
    await fetch(`${API_BASE}/db/wallets/${walletId}`, { method: 'DELETE' });
    renderProfile();
    loadWalletClasses();
}

// Copy the full wallet address to clipboard — the profile list shows an
// abbreviated form to keep the layout tidy, but users often need the full
// string to paste into Etherscan / TzKT / another tool.
async function copyWalletAddr(btn, addr) {
    try {
        await navigator.clipboard.writeText(addr);
        const prev = btn.textContent;
        btn.textContent = 'Copied';
        btn.classList.add('copied');
        setTimeout(() => {
            btn.textContent = prev;
            btn.classList.remove('copied');
        }, 1200);
    } catch {
        // Clipboard API can reject on non-HTTPS — fall back to a prompt.
        window.prompt('Copy this address:', addr);
    }
}

// Flip a wallet between hot and vault. Changes custody scoring for every
// NFT acquired by or currently held in this wallet — we nudge the user to
// recompute after the first toggle of a session.
async function toggleWalletClass(walletId, newIsVault) {
    try {
        await fetch(`${API_BASE}/db/wallets/${walletId}`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ is_vault: !!newIsVault }),
        });
    } catch (err) {
        console.warn('toggleWalletClass failed:', err);
        return;
    }
    await renderProfile();
    await loadWalletClasses();
    showRecomputeHint();
}

// Pull fresh hot/vault classes after any wallet change, so the Owner
// column in the open table view reflects the new classification without a
// full page reload.
async function loadWalletClasses() {
    try {
        const r = await fetch(`${API_BASE}/db/config/wallet-classes`);
        if (!r.ok) return;
        const classes = await r.json();
        window._walletClasses = {
            hot: new Set((classes.hot || []).map(a => a.toLowerCase())),
            vault: new Set((classes.vault || []).map(a => a.toLowerCase())),
        };
        // Also keep legacy _configuredVaults populated for any older call sites.
        window._configuredVaults = [...window._walletClasses.hot, ...window._walletClasses.vault];
        // Re-render collection if it's visible so the Owner column updates live.
        if (state.mode === 'collection' && elements.collectionTableBody) {
            try { renderCollectionTable(); } catch {}
        }
    } catch {}
}

let _recomputeHintShown = false;
function showRecomputeHint() {
    if (_recomputeHintShown) return;
    _recomputeHintShown = true;
    const profileSection = document.querySelector('.profile-section') || document.querySelector('.sidebar') || document.body;
    const hint = document.createElement('div');
    hint.className = 'recompute-hint';
    hint.innerHTML = `
        <span>Wallet classification changed.</span>
        <button id="btn-recompute-scores">Recompute scores</button>
        <button class="dismiss" title="Dismiss">×</button>
    `;
    profileSection.appendChild(hint);
    hint.querySelector('.dismiss').onclick = () => hint.remove();
    hint.querySelector('#btn-recompute-scores').onclick = async () => {
        hint.querySelector('#btn-recompute-scores').textContent = 'Recomputing…';
        try {
            await fetch(`${API_BASE}/db/recompute-scores`, { method: 'POST' });
            hint.querySelector('#btn-recompute-scores').textContent = 'Done ✓';
            if (state.mode === 'collection') { try { loadCollection(); } catch {} }
            setTimeout(() => hint.remove(), 1500);
        } catch {
            hint.querySelector('#btn-recompute-scores').textContent = 'Failed';
        }
    };
}

// Status Display
function showStatus(text, details = '', isComplete = false, isError = false) {
    elements.statusContainer.style.display = 'block';
    elements.statusContainer.classList.remove('complete', 'error');
    if (isComplete) elements.statusContainer.classList.add('complete');
    if (isError) elements.statusContainer.classList.add('error');

    elements.statusText.textContent = text;
    elements.statusDetails.innerHTML = details;
    document.querySelector('.status-icon').textContent = isComplete ? '✓' : isError ? '✗' : '⏳';
}

function hideStatus() {
    elements.statusContainer.style.display = 'none';
}

// Single NFT Lookup
async function fetchSingleNFT() {
    const network = elements.singleNetwork.value;
    const contract = elements.singleContract.value.trim();
    const tokenId = elements.singleToken.value.trim();

    if (!contract || !tokenId) {
        alert('Please enter contract address and token ID');
        return;
    }

    showStatus('Fetching NFT metadata...');
    elements.welcomeMessage.style.display = 'none';
    elements.walletNftsDisplay.style.display = 'none';

    try {
        const data = await api.fetchSingleNFT(network, contract, tokenId);
        showStatus('NFT loaded', '', true);
        setTimeout(hideStatus, 2000);
        renderSingleNFT(data, network);
    } catch (error) {
        showStatus('Error', error.message, false, true);
    }
}

function renderSingleNFT(data, network) {
    elements.singleNftDisplay.style.display = 'block';

    const imageUrl = data.metadata?.image || data.image || '';
    const proxyUrl = imageUrl ? api.getProxyImageUrl(imageUrl) : '';

    elements.singleNftDisplay.innerHTML = `
        <div class="single-nft-header">
            <img src="${proxyUrl}" class="single-nft-image" onerror="this.src=''" alt="NFT Image">
            <div class="single-nft-info">
                <h2>${data.name || data.metadata?.name || 'Unnamed'}</h2>
                <p><strong>Contract:</strong> <code>${data.token_address || data.contract_address || ''}</code></p>
                <p><strong>Token ID:</strong> ${data.token_id || ''}</p>
                <p><strong>Network:</strong> ${network}</p>
                ${data.description ? `<p><strong>Description:</strong> ${data.description}</p>` : ''}
            </div>
        </div>

        <div class="tabs">
            <div class="tab-buttons">
                <button class="tab-btn active" data-tab="attributes">Attributes</button>
                <button class="tab-btn" data-tab="details">Details</button>
                <button class="tab-btn" data-tab="raw">Raw JSON</button>
            </div>

            <div class="tab-content active" id="tab-attributes">
                ${renderAttributes(data.normalized_metadata?.attributes || data.metadata?.attributes || [])}
            </div>

            <div class="tab-content" id="tab-details">
                <p><strong>Collection:</strong> ${data.collection_name || data.contract?.name || 'Unknown'}</p>
                <p><strong>Storage:</strong> ${data.storage_method || 'Unknown'}</p>
                ${data.floor_price ? `<p><strong>Floor Price:</strong> ${data.floor_price}</p>` : ''}
            </div>

            <div class="tab-content" id="tab-raw">
                <pre style="max-height: 400px; overflow: auto; background: var(--bg-primary); padding: 1rem; font-size: 0.75rem;">${JSON.stringify(data, null, 2)}</pre>
            </div>
        </div>
    `;

    // Tab switching
    elements.singleNftDisplay.querySelectorAll('.tab-btn').forEach(btn => {
        btn.addEventListener('click', () => {
            elements.singleNftDisplay.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
            elements.singleNftDisplay.querySelectorAll('.tab-content').forEach(c => c.classList.remove('active'));
            btn.classList.add('active');
            document.getElementById(`tab-${btn.dataset.tab}`).classList.add('active');
        });
    });
}

function renderAttributes(attributes) {
    if (!attributes || attributes.length === 0) {
        return '<p>No attributes found</p>';
    }

    return `
        <div class="attributes-grid">
            ${attributes.map(attr => `
                <div class="attribute-card">
                    <div class="type">${attr.trait_type || 'Unknown'}</div>
                    <div class="value">${attr.value || 'N/A'}</div>
                </div>
            `).join('')}
        </div>
    `;
}

// NFT Grid Rendering
function renderNFTGrid() {
    elements.walletNftsDisplay.style.display = 'block';

    const showHidden = elements.showHiddenToggle.checked;
    const nftsToShow = showHidden
        ? state.walletNfts
        : state.walletNfts.filter(nft => !state.hiddenNfts.has(`${nft.contract_address}_${nft.token_id}`));

    elements.nftCount.textContent = `${nftsToShow.length} NFTs`;

    elements.nftGrid.innerHTML = nftsToShow.map((nft, index) => {
        const nftId = `${nft.contract_address}_${nft.token_id}`;
        const isHidden = state.hiddenNfts.has(nftId);
        const isSelected = state.selectedNfts.has(nftId);
        const imageUrl = nft.cached_image_url || nft.image || nft.image_url || '';
        const proxyUrl = imageUrl ? api.getProxyImageUrl(imageUrl, nft.cached_image_url) : '';

        const contractShort = nft.contract_address
            ? `${nft.contract_address.slice(0, 6)}...${nft.contract_address.slice(-4)}`
            : '';

        const walletShort = nft.wallet_address
            ? `${nft.wallet_address.slice(0, 6)}...${nft.wallet_address.slice(-4)}`
            : '';

        let dateStr = 'N/A';
        if (nft.acquired_date) {
            try {
                const d = new Date(nft.acquired_date);
                dateStr = d.toISOString().split('T')[0];
            } catch (e) {
                dateStr = nft.acquired_date;
            }
        }

        // Build tx links for card
        let inflowLink = '';
        let acqLink = '';
        if (nft.network === 'ETH') {
            if (nft.tx_hash) inflowLink = `https://etherscan.io/tx/${nft.tx_hash}`;
            if (nft.acquisition_tx_hash) acqLink = `https://etherscan.io/tx/${nft.acquisition_tx_hash}`;
        } else if (nft.network === 'XTZ') {
            if (nft.tx_hash) inflowLink = `https://tzkt.io/${nft.tx_hash}`;
            if (nft.acquisition_tx_hash) acqLink = `https://tzkt.io/${nft.acquisition_tx_hash}`;
        }

        return `
            <div class="nft-card ${isHidden ? 'hidden' : ''}" data-nft-id="${nftId}">
                <img src="${proxyUrl}" class="nft-card-image" onerror="this.src=''" alt="${nft.name || 'NFT'}">
                <button class="nft-card-title" onclick="openModal(${index})">${nft.name || 'Unnamed'}</button>
                <div class="nft-card-body">
                    <div class="nft-card-meta">
                        <p><strong>Contract:</strong> <code>${contractShort}</code></p>
                        <p><strong>Token ID:</strong> ${nft.token_id}</p>
                        <p><strong>Acquired:</strong> ${dateStr}</p>
                        <p class="nft-card-txlinks"><strong>Tx:</strong> ${inflowLink ? `<a href="${inflowLink}" target="_blank">Inflow</a>` : 'N/A'} | ${acqLink ? `<a href="${acqLink}" target="_blank">Acq</a>` : '<span class="na-text">N/A</span>'}</p>
                    </div>
                    <div class="nft-card-controls">
                        <input type="checkbox" ${isSelected ? 'checked' : ''} onchange="toggleSelect('${nftId}')" title="Select">
                        <button class="hide-btn" onclick="toggleHide('${nftId}')" title="${isHidden ? 'Unhide' : 'Hide'}">${isHidden ? '🙈' : '👁'}</button>
                    </div>
                </div>
            </div>
        `;
    }).join('');

    updateSelectionButtons();
    updateReviewNAButton();
}

function toggleSelect(nftId) {
    if (state.selectedNfts.has(nftId)) {
        state.selectedNfts.delete(nftId);
    } else {
        state.selectedNfts.add(nftId);
    }
    updateSelectionButtons();
}

function toggleHide(nftId) {
    if (state.hiddenNfts.has(nftId)) {
        state.hiddenNfts.delete(nftId);
    } else {
        state.hiddenNfts.add(nftId);
    }
    saveState();
    renderNFTGrid();
}

function updateSelectionButtons() {
    const count = state.selectedNfts.size;
    elements.btnViewSelected.textContent = `View Selected (${count})`;
    elements.btnViewSelected.disabled = count === 0;
    elements.btnExportSelected.disabled = count === 0;
}

// Modal
function openModal(index) {
    document.getElementById('nft-modal').style.maxWidth = '800px';
    const nft = state.walletNfts[index];
    const imageUrl = nft.cached_image_url || nft.image || nft.image_url || '';
    const proxyUrl = imageUrl ? api.getProxyImageUrl(imageUrl, nft.cached_image_url) : '';

    let dateStr = 'N/A';
    if (nft.acquired_date) {
        try {
            const d = new Date(nft.acquired_date);
            dateStr = d.toISOString().split('T')[0];
        } catch (e) {
            dateStr = nft.acquired_date;
        }
    }

    // Build marketplace and tx links
    let marketplaceLink = '';
    let modalInflowLink = '';
    let modalAcqLink = '';
    if (nft.network === 'ETH') {
        marketplaceLink = `https://opensea.io/assets/ethereum/${nft.contract_address}/${nft.token_id}`;
        if (nft.tx_hash) modalInflowLink = `https://etherscan.io/tx/${nft.tx_hash}`;
        if (nft.acquisition_tx_hash) modalAcqLink = `https://etherscan.io/tx/${nft.acquisition_tx_hash}`;
    } else if (nft.network === 'XTZ') {
        marketplaceLink = `https://objkt.com/tokens/${nft.contract_address}/${nft.token_id}`;
        if (nft.tx_hash) modalInflowLink = `https://tzkt.io/${nft.tx_hash}`;
        if (nft.acquisition_tx_hash) modalAcqLink = `https://tzkt.io/${nft.acquisition_tx_hash}`;
    }

    elements.modalContent.innerHTML = `
        <h2 class="modal-header">${nft.name || 'Unnamed'}</h2>
        <div class="modal-grid">
            <img src="${proxyUrl}" class="modal-image" onerror="this.src=''" alt="${nft.name || 'NFT'}">
            <div class="modal-details">
                <p><strong>Contract:</strong> <code>${nft.contract_address}</code></p>
                <p><strong>Token ID:</strong> ${nft.token_id}</p>
                <p><strong>Network:</strong> ${nft.network}</p>
                <p><strong>Acquired:</strong> ${dateStr}</p>
                <p><strong>Wallet:</strong> <code>${nft.wallet_address}</code></p>
                ${nft.acquisition_price ? `<p><strong>Price:</strong> ${nft.acquisition_price}</p>` : ''}
                ${nft.acquisition_price_usd ? `<p><strong>USD Value:</strong> ${nft.acquisition_price_usd}</p>` : ''}

                <div class="modal-links">
                    ${marketplaceLink ? `<a href="${marketplaceLink}" target="_blank">View on Marketplace</a>` : ''}
                </div>
                <div class="modal-tx-rows">
                    <div class="modal-tx-row">
                        <strong>Inflow Tx:</strong>
                        ${modalInflowLink ? `<a href="${modalInflowLink}" target="_blank">${modalInflowLink}</a>` : '<span class="na-text">N/A</span>'}
                    </div>
                    <div class="modal-tx-row">
                        <strong>Acquisition Tx:</strong>
                        ${modalAcqLink ? `<a href="${modalAcqLink}" target="_blank">${modalAcqLink}</a>` : '<span class="na-text">N/A</span>'}
                    </div>
                </div>
            </div>
        </div>
    `;

    elements.modalOverlay.style.display = 'flex';
}

function closeModal() {
    elements.modalOverlay.style.display = 'none';
}

// Export Functions
async function exportAllNFTs() {
    if (state.walletNfts.length === 0) return;

    try {
        const blob = await api.exportCSV(state.walletNfts, state.currentNetwork);
        downloadBlob(blob, `nfts_all_${Date.now()}.csv`);
    } catch (error) {
        alert('Export failed: ' + error.message);
    }
}

async function exportSelectedNFTs() {
    const selected = state.walletNfts.filter(nft =>
        state.selectedNfts.has(`${nft.contract_address}_${nft.token_id}`)
    );

    if (selected.length === 0) return;

    try {
        const blob = await api.exportCSV(selected, state.currentNetwork);
        downloadBlob(blob, `nfts_selected_${Date.now()}.csv`);
    } catch (error) {
        alert('Export failed: ' + error.message);
    }
}

function showSelectedView() {
    const selected = state.walletNfts.filter(nft =>
        state.selectedNfts.has(`${nft.contract_address}_${nft.token_id}`)
    );

    elements.selectedTableBody.innerHTML = selected.map(nft => {
        let dateStr = nft.acquired_date || 'Unknown';
        try {
            if (dateStr && dateStr.includes('T')) {
                dateStr = new Date(dateStr).toISOString().split('T')[0];
            }
        } catch (e) {}

        let inflowTxLink = '';
        let acqTxLink = '';
        if (nft.network === 'ETH') {
            if (nft.tx_hash) inflowTxLink = `https://etherscan.io/tx/${nft.tx_hash}`;
            if (nft.acquisition_tx_hash) acqTxLink = `https://etherscan.io/tx/${nft.acquisition_tx_hash}`;
        } else if (nft.network === 'XTZ') {
            if (nft.tx_hash) inflowTxLink = `https://tzkt.io/${nft.tx_hash}`;
            if (nft.acquisition_tx_hash) acqTxLink = `https://tzkt.io/${nft.acquisition_tx_hash}`;
        }

        return `
            <tr>
                <td>${dateStr}</td>
                <td>${nft.name || 'Unnamed'}</td>
                <td>${inflowTxLink ? `<a href="${inflowTxLink}" target="_blank">View</a>` : 'N/A'}</td>
                <td>${acqTxLink ? `<a href="${acqTxLink}" target="_blank">View</a>` : 'N/A'}</td>
                <td>${nft.token_id}</td>
                <td><code>${nft.contract_address}</code></td>
                <td>${nft.acquisition_price || 'N/A'}</td>
                <td>${nft.acquisition_price_usd || 'N/A'}</td>
            </tr>
        `;
    }).join('');

    elements.walletNftsDisplay.style.display = 'none';
    elements.selectedView.style.display = 'block';
}

function hideSelectedView() {
    elements.selectedView.style.display = 'none';
    elements.walletNftsDisplay.style.display = 'block';
}

async function downloadSelectedCSV() {
    await exportSelectedNFTs();
}

function downloadBlob(blob, filename) {
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
}

// Candidate Review Functions

function escapeHTML(str) {
    if (!str) return '';
    return str.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

function getNAEthNfts() {
    return state.walletNfts.filter(nft => {
        if (nft.network !== 'ETH') return false;
        const price = nft.acquisition_price || '';
        return !price || price === 'N/A' || price === '0' || price === '0 ETH';
    });
}

function updateReviewNAButton() {
    const naCount = getNAEthNfts().length;
    if (naCount > 0) {
        elements.btnReviewNA.style.display = '';
        elements.btnReviewNA.textContent = `Review N/A Prices (${naCount})`;
    } else {
        elements.btnReviewNA.style.display = 'none';
    }
}

function openCandidateReview() {
    state.candidatePairings = {};
    state.candidateData = null;
    elements.walletNftsDisplay.style.display = 'none';
    elements.candidatePanel.style.display = 'block';
    elements.candidateStatus.style.display = 'none';
    elements.candidateFooter.style.display = 'none';

    const naNfts = getNAEthNfts();
    elements.candidateList.innerHTML = naNfts.map(nft => {
        const nftKey = `${nft.contract_address}_${nft.token_id}`;
        let dateStr = 'N/A';
        if (nft.acquired_date) {
            try { dateStr = new Date(nft.acquired_date).toISOString().split('T')[0]; } catch (e) {}
        }
        return `
            <div class="candidate-row" data-nft-key="${escapeHTML(nftKey)}">
                <div class="candidate-nft-info">
                    <div class="nft-name">${escapeHTML(nft.name || 'Unnamed')}</div>
                    <div class="nft-date">Acquired: ${escapeHTML(dateStr)}</div>
                    <div class="nft-id">${nft.contract_address ? escapeHTML(nft.contract_address.slice(0, 8)) + '...' : ''} #${escapeHTML(nft.token_id)}</div>
                </div>
                <div class="candidate-tx-list">
                    <span class="candidate-no-matches">Click "Scan" to find candidates</span>
                </div>
            </div>
        `;
    }).join('');
}

async function scanForCandidates() {
    const naNfts = getNAEthNfts();
    if (naNfts.length === 0) return;

    const timeWindow = parseInt(elements.candidateTimeWindow.value) || 24;
    const apiKey = state.profile.alchemyKey || elements.alchemyKey.value;

    if (!apiKey) {
        alert('Alchemy API key required');
        return;
    }

    elements.candidateStatus.style.display = 'block';
    elements.candidateStatusText.textContent = `Scanning ${naNfts.length} NFTs with ${timeWindow}h window...`;
    elements.btnScanCandidates.disabled = true;

    try {
        const result = await api.fetchCandidates(state.walletNfts, apiKey, timeWindow);
        state.candidateData = result;
        state.candidatePairings = {};

        const info = result.scan_info || {};
        elements.candidateStatusText.textContent =
            `Found ${info.transfers_found || 0} outgoing transfers across blocks ${(info.block_range || [])[0] || '?'}-${(info.block_range || [])[1] || '?'}`;

        renderCandidateList(naNfts, result);
        elements.candidateFooter.style.display = 'flex';
        updatePairingFooter();
    } catch (error) {
        elements.candidateStatusText.textContent = `Error: ${error.message}`;
    } finally {
        elements.btnScanCandidates.disabled = false;
    }
}

function renderCandidateList(naNfts, candidateData) {
    const candidates = candidateData.candidates || {};

    elements.candidateList.innerHTML = naNfts.map(nft => {
        const nftKey = `${nft.contract_address}_${nft.token_id}`;
        const txList = candidates[nftKey] || [];
        const pairing = state.candidatePairings[nftKey];
        const isPaired = !!pairing;

        let dateStr = 'N/A';
        if (nft.acquired_date) {
            try { dateStr = new Date(nft.acquired_date).toISOString().split('T')[0]; } catch (e) {}
        }

        let txHTML = '';
        if (txList.length === 0) {
            txHTML = '<span class="candidate-no-matches">No matching transfers found</span>';
        } else {
            txHTML = txList.map((tx, idx) => {
                const isSelected = pairing && pairing.tx_hash === tx.tx_hash;
                const timeDiff = formatTimeDiff(tx.time_diff_seconds);
                const hashShort = tx.tx_hash ? escapeHTML(tx.tx_hash.slice(0, 10)) + '...' : '';
                const toShort = tx.to_address ? escapeHTML(tx.to_address.slice(0, 8)) + '...' : '';
                const usdStr = tx.usd_value != null ? `$${tx.usd_value.toLocaleString()}` : '---';

                return `
                    <div class="candidate-tx ${isSelected ? 'selected' : ''}">
                        <span class="candidate-tx-amount">${escapeHTML(String(tx.amount))} ${escapeHTML(tx.token)}</span>
                        <span class="candidate-tx-usd">${escapeHTML(usdStr)}</span>
                        <span class="candidate-tx-time">${escapeHTML(timeDiff)}</span>
                        <span class="candidate-tx-hash"><a href="https://etherscan.io/tx/${encodeURIComponent(tx.tx_hash)}" target="_blank">${hashShort}</a></span>
                        <span class="candidate-tx-to" title="${escapeHTML(tx.to_address)}">to: ${toShort}</span>
                        <button class="candidate-tx-btn ${isSelected ? 'paired' : ''}" onclick="pairCandidate('${escapeHTML(nftKey)}', ${idx})">
                            ${isSelected ? 'Unpair' : 'Pair'}
                        </button>
                    </div>
                `;
            }).join('');
        }

        return `
            <div class="candidate-row ${isPaired ? 'paired' : ''}" data-nft-key="${escapeHTML(nftKey)}">
                <div class="candidate-nft-info">
                    <div class="nft-name">${escapeHTML(nft.name || 'Unnamed')}</div>
                    <div class="nft-date">Acquired: ${escapeHTML(dateStr)}</div>
                    <div class="nft-id">${nft.contract_address ? escapeHTML(nft.contract_address.slice(0, 8)) + '...' : ''} #${escapeHTML(nft.token_id)}</div>
                </div>
                <div class="candidate-tx-list">
                    ${txHTML}
                </div>
            </div>
        `;
    }).join('');
}

function formatTimeDiff(seconds) {
    if (seconds == null) return '?';
    const abs = Math.abs(seconds);
    const sign = seconds < 0 ? '-' : '+';
    if (abs < 60) return `${sign}${abs}s`;
    if (abs < 3600) return `${sign}${(abs / 60).toFixed(0)}m`;
    return `${sign}${(abs / 3600).toFixed(1)}h`;
}

function pairCandidate(nftKey, idx) {
    if (!state.candidateData) return;
    const txList = state.candidateData.candidates[nftKey] || [];
    const tx = txList[idx];
    if (!tx) return;

    // Toggle: if already paired to this tx, unpair. Otherwise, pair.
    if (state.candidatePairings[nftKey] && state.candidatePairings[nftKey].tx_hash === tx.tx_hash) {
        delete state.candidatePairings[nftKey];
    } else {
        state.candidatePairings[nftKey] = tx;
    }

    // Re-render
    const naNfts = getNAEthNfts();
    renderCandidateList(naNfts, state.candidateData);
    updatePairingFooter();
}

function updatePairingFooter() {
    const count = Object.keys(state.candidatePairings).length;
    elements.candidatePairingCount.textContent = `${count} pairing${count !== 1 ? 's' : ''} selected`;
    elements.btnApplyPairings.disabled = count === 0;
}

function applyPairings() {
    const pairings = state.candidatePairings;
    const count = Object.keys(pairings).length;
    if (count === 0) return;

    for (const nft of state.walletNfts) {
        const nftKey = `${nft.contract_address}_${nft.token_id}`;
        const pairing = pairings[nftKey];
        if (!pairing) continue;

        nft.acquisition_price = `${pairing.amount} ${pairing.token}`;
        nft.acquisition_tx_hash = pairing.tx_hash;
        if (pairing.usd_value != null) {
            nft.acquisition_price_usd = `$${pairing.usd_value.toLocaleString()}`;
        }
    }

    closeCandidateReview();
    renderNFTGrid();
}

function closeCandidateReview() {
    elements.candidatePanel.style.display = 'none';
    elements.walletNftsDisplay.style.display = 'block';
}

// Collection Functions

// DB-backed collection state
state.dbPage = 1;
state.dbTotal = 0;
state.dbPages = 0;
state.dbItems = [];
state.dbStats = null;

async function loadCollection() {
    showStatus('Loading collection...');
    elements.collectionDisplay.style.display = 'none';
    if (elements.collectionEmptyState) elements.collectionEmptyState.style.display = 'none';
    elements.welcomeMessage.style.display = 'none';

    try {
        // Load stats + filters in parallel
        const [stats, platforms] = await Promise.all([
            api.fetchDBStats(),
            api.fetchDBPlatforms(),
        ]);
        state.dbStats = stats;

        // Empty DB → welcome banner + empty-state panel. Skip table + filters.
        if (!stats || !stats.total) {
            hideStatus();
            elements.welcomeMessage.style.display = 'block';
            if (elements.collectionEmptyState) elements.collectionEmptyState.style.display = 'flex';
            return;
        }

        // Populate platform filter
        const platformSelect = document.getElementById('collection-platform-filter');
        if (platformSelect) {
            platformSelect.innerHTML = '<option value="">All</option>' +
                platforms.map(p => `<option value="${escapeHTML(p.platform)}">${escapeHTML(p.platform)} (${p.cnt})</option>`).join('');
        }

        // Populate medium and category filters
        await populateFilters();

        renderStatsStrip(stats);
        await fetchCollectionPage();

        hideStatus();
        elements.collectionDisplay.style.display = 'block';
    } catch (error) {
        showStatus('Error', error.message, false, true);
    }
}

async function populateFilters() {
    try {
        // Fetch a big page to get unique values for filters
        const resp = await fetch(`${API_BASE}/db/collection?per_page=2000&page=1`);
        const data = await resp.json();
        const items = data.items;

        const categories = [...new Set(items.map(i => i.art_category).filter(Boolean))].sort();
        const catSelect = document.getElementById('collection-category-filter');
        if (catSelect) {
            catSelect.innerHTML = '<option value="">All</option>' +
                categories.map(c => `<option value="${escapeHTML(c)}">${escapeHTML(c)}</option>`).join('');
        }

        const mediums = [...new Set(items.map(i => i.medium || i.file_type).filter(Boolean))].sort();
        if (elements.collectionMediumFilter) {
            elements.collectionMediumFilter.innerHTML = '<option value="">All</option>' +
                mediums.map(m => `<option value="${escapeHTML(m)}">${escapeHTML(m)}</option>`).join('');
        }
    } catch (e) {}
}

function renderStatsStrip(stats) {
    const strip = document.getElementById('stats-strip');
    if (!strip) return;
    strip.innerHTML = `
        <div class="stat-card"><span class="stat-num">${stats.total}</span><span class="stat-label">Total</span></div>
        <div class="stat-card"><span class="stat-num">${stats.backed_up}</span><span class="stat-label">Backed Up</span></div>
        <div class="stat-card stat-warn"><span class="stat-num">${stats.missing_backup}</span><span class="stat-label">Missing</span></div>
        <div class="stat-card"><span class="stat-num">${stats.has_media}</span><span class="stat-label">Has Media</span></div>
        <div class="stat-card"><span class="stat-num">${stats.avg_preservation}</span><span class="stat-label">Avg Score</span></div>
        <div class="stat-card"><span class="stat-num">${stats.enriched}</span><span class="stat-label">Enriched</span></div>
    `;
}

async function fetchCollectionPage() {
    const params = {
        page: state.dbPage,
        per_page: state.dbPerPage || 50,
        sort: document.getElementById('collection-sort-select')?.value || 'name',
        order: 'asc',
    };

    const search = elements.collectionSearch?.value?.trim();
    if (search) params.search = search;

    const chain = elements.collectionChainFilter?.value;
    if (chain) params.chain = chain;

    const platform = document.getElementById('collection-platform-filter')?.value;
    if (platform) params.platform = platform;

    const medium = elements.collectionMediumFilter?.value;
    if (medium) params.medium = medium;

    const backup = document.getElementById('collection-backup-filter')?.value;
    if (backup) params.has_backup = backup;

    const category = document.getElementById('collection-category-filter')?.value;
    if (category) params.category = category;

    const custody = document.getElementById('collection-custody-filter')?.value;
    if (custody) params.custody = custody;

    const sortVal = params.sort;
    if (sortVal === 'preservation_score') params.order = 'desc';

    try {
        const data = await api.fetchDBCollection(params);
        state.dbItems = data.items;
        state.dbTotal = data.total;
        state.dbPages = data.pages;
        state.dbPage = data.page;

        elements.collectionTotal.textContent = data.total;
        elements.collectionShowing.textContent = data.items.length;

        renderCollectionTable();
        renderPagination();
    } catch (e) {
        console.error('Collection fetch error:', e);
    }
}

function filterCollection() {
    state.dbPage = 1;
    fetchCollectionPage();
}

function sortCollection(key) {
    const sortSelect = document.getElementById('collection-sort-select');
    if (sortSelect) sortSelect.value = key;
    state.dbPage = 1;
    fetchCollectionPage();
}

function truncateUrl(url, maxLen = 40) {
    if (!url) return '';
    if (url.length <= maxLen) return url;
    return url.slice(0, maxLen - 3) + '...';
}

function renderCollectionTable() {
    const data = state.dbItems;

    elements.collectionTableBody.innerHTML = data.map(item => {
        const score = item.preservation_score || 0;
        const scoreClass = score >= 75 ? 'score-high' : score >= 40 ? 'score-mid' : 'score-low';
        let backupIcon, backupClass, backupTitle;
        if (item.backup_review_status === 'ok') {
            backupIcon = '✓'; backupClass = 'backup-ok'; backupTitle = 'Backup verified OK';
        } else if (item.backup_review_status === 'broken') {
            backupIcon = '✗'; backupClass = 'backup-broken'; backupTitle = 'Backup broken';
        } else if (item.backup_review_status === 'needs_review') {
            backupIcon = '?'; backupClass = 'backup-review'; backupTitle = 'Needs review';
        } else if (item.backup_has_media) {
            backupIcon = '+'; backupClass = 'backup-media'; backupTitle = 'Has media file (unreviewed)';
        } else if (item.backup_folder) {
            backupIcon = '○'; backupClass = 'backup-init'; backupTitle = 'Initialized (no media yet)';
        } else {
            backupIcon = '-'; backupClass = 'backup-none'; backupTitle = 'Not backed up';
        }
        const custody = classifyCustody(item);
        // Keep the tiny inline badge on the Name cell for vault items only —
        // hot/external are shown via the full Owner column cell.
        const vaultBadge = custody.tier === 'vault' ? '<span class="vault-badge" title="In vault">&#x25A0;</span>' : '';

        return `
            <tr data-id="${item.id}">
                <td class="col-score">
                    <div class="score-cell ${scoreClass}">
                        <span class="score-num">${Math.round(score)}</span>
                        <div class="score-bar"><div class="score-fill" style="width:${score}%"></div></div>
                    </div>
                </td>
                <td class="col-name" title="${escapeHTML(item.name)}">${vaultBadge}${escapeHTML(item.name || '')}</td>
                <td class="col-artist">${renderArtistCell(item)}</td>
                <td class="col-chain"><span class="chain-badge chain-${item.chain || 'UNK'}">${item.chain || '?'}</span></td>
                <td class="col-platform">${escapeHTML(item.platform || '')}</td>
                <td class="col-date">${escapeHTML(item.acq_date ? item.acq_date.split('T')[0] : '')}</td>
                <td class="col-price">${item.acq_price_crypto && item.acq_price_crypto !== 'N/A' ? escapeHTML(item.acq_price_crypto) : '<span class="na-text">-</span>'}</td>
                <td class="col-price-usd">${item.acq_price_usd && item.acq_price_usd !== 'N/A' ? escapeHTML(String(item.acq_price_usd)) : '<span class="na-text">-</span>'}</td>
                <td class="col-owner">${renderOwnerCell(item)}</td>
                <td class="col-backup">${!item.backup_has_media && !item.backup_review_status ? `<a href="/tester.html#item-${item.id}" target="_blank" class="backup-badge ${backupClass}" title="${backupTitle} — click to open in tester" style="text-decoration:none;cursor:pointer">${backupIcon}</a>` : `<span class="backup-badge ${backupClass}" title="${backupTitle}">${backupIcon}</span>`}</td>
                <td class="col-media">${item.backup_has_media ? item.backup_media_ext || 'Yes' : '-'}</td>
                <td class="col-url">${renderUrlCell(item.token_uri, item, 'token_uri')}</td>
                <td class="col-url">${renderUrlCell(item.metadata_image, item, 'metadata_image')}</td>
                <td class="col-url">${renderUrlCell(item.metadata_animation_url, item, 'metadata_animation_url')}</td>
                <td class="col-url">${renderUrlCell(item.api_render_url || item.csv_render_url, item, 'api_render_url')}</td>
            </tr>
        `;
    }).join('');

    // Row click -> detail panel
    elements.collectionTableBody.querySelectorAll('tr').forEach((tr, i) => {
        tr.style.cursor = 'pointer';
        tr.addEventListener('click', () => openDetailPanel(data[i]));
    });
}

function formatStorageLabel(type) {
    const labels = {
        onchain: 'On-Chain',
        arweave: 'Arweave',
        ipfs: 'IPFS',
        https: 'HTTPS',
        missing: 'None',
    };
    return labels[type] || type || 'None';
}

function classifyUrlType(url) {
    if (!url) return { type: 'missing', native: false };
    if (url.startsWith('data:')) return { type: 'onchain', native: true };
    if (url.startsWith('tezos-storage:')) return { type: 'onchain', native: true };
    if (url.startsWith('onchfs://')) return { type: 'onchain', native: true };
    if (url.startsWith('ipfs://')) return { type: 'ipfs', native: true };
    if (url.startsWith('ar://')) return { type: 'arweave', native: true };
    if (url.includes('ipfs') || url.includes('/Qm') || url.includes('/bafy')) return { type: 'ipfs', native: false };
    if (url.includes('arweave.net')) return { type: 'arweave', native: false };
    return { type: 'https', native: true };
}

// Classify custody — mirrors backend score_custody logic. Vault beats hot
// beats external beats burned. Falls back to acquired_by_wallet when
// owner_address isn't populated (XTZ paths don't always track current holder).
// Returns { tier: 'vault'|'hot'|'external'|'burned'|'unknown', address, source }
const BURN_ADDRS = new Set([
    '0x0000000000000000000000000000000000000000',
    '0x000000000000000000000000000000000000dead',
]);
function classifyCustody(item) {
    const classes = window._walletClasses || { hot: new Set(), vault: new Set() };
    const owner = (item.owner_address || '').trim();
    const acquired = (item.acquired_by_wallet || '').trim();
    const sourceField = owner || acquired;
    const source = owner ? 'owner' : (acquired ? 'acquired' : null);
    if (!sourceField) return { tier: 'unknown', address: null, source: null };

    const addrs = sourceField.split(',').map(a => a.trim()).filter(Boolean);
    // Burn detection first.
    if (addrs.some(a => BURN_ADDRS.has(a.toLowerCase()))) {
        return { tier: 'burned', address: addrs[0], source };
    }
    // Vault beats hot — scan all addresses and return the strongest match.
    let hotMatch = null;
    for (const a of addrs) {
        const lower = a.toLowerCase();
        if (classes.vault.has(lower)) {
            return { tier: 'vault', address: a, source };
        }
        if (classes.hot.has(lower) && !hotMatch) {
            hotMatch = a;
        }
    }
    if (hotMatch) return { tier: 'hot', address: hotMatch, source };
    return { tier: 'external', address: addrs[0], source };
}

// Render the Owner column cell for the collection table. Short, no copy
// button (that lives in the detail panel). Tier-colored icon + label so
// the column scans at a glance.
function renderOwnerCell(item) {
    const c = classifyCustody(item);
    if (c.tier === 'unknown') return '<span class="na-text">-</span>';
    const labels = {
        vault:    '<span class="custody-badge custody-vault" title="In cold/vault wallet">&#x1F512; Vault</span>',
        hot:      '<span class="custody-badge custody-hot" title="In hot wallet">&#x1F525; Hot</span>',
        external: '<span class="custody-badge custody-external" title="Held externally">&#x25CB; External</span>',
        burned:   '<span class="custody-badge custody-burned" title="Burned">&#x2620; Burned</span>',
    };
    return labels[c.tier] || '<span class="na-text">-</span>';
}

// Render the Artist column. Preference order: resolved name → shortened
// creator address (e.g. tz1abc…xyz, muted with full address on hover) → blank.
// The raw address is always saved in creator_address server-side, so even
// when objkt / metadata can't resolve a display name, the column isn't empty.
function renderArtistCell(item) {
    const name = (item.artist || '').trim();
    if (name) return escapeHTML(name);
    const addr = (item.creator_address || '').trim();
    if (!addr) return '';
    const short = addr.length > 14
        ? `${addr.slice(0, 8)}…${addr.slice(-4)}`
        : addr;
    return `<span class="artist-address" title="${escapeHTML(addr)}">${escapeHTML(short)}</span>`;
}

function renderUrlCell(url, details, fieldName) {
    if (!url) return '<span class="na-text">-</span>';

    const cls = classifyUrlType(url);
    const storageType = cls.type;
    const isNative = cls.native;

    const badge = `<span class="storage-badge storage-${storageType}">${formatStorageLabel(storageType)}${!isNative && storageType !== 'missing' && storageType !== 'onchain' && storageType !== 'https' ? '*' : ''}</span>`;

    // Build clickable link
    let href = url;
    const isDataUri = url.startsWith('data:');
    const isTezosStorage = url.startsWith('tezos-storage:');
    if (isDataUri) href = 'javascript:void(0)';
    else if (isTezosStorage && details && details.contract_address) {
        // Point at the TzKT explorer UI, not the raw JSON API — matches the
        // Backup Tester's rewrite so the same click-target works in both places.
        const tid = details.token_id;
        href = (tid !== undefined && tid !== null && tid !== '')
            ? `https://tzkt.io/${details.contract_address}/tokens/${tid}/metadata`
            : `https://tzkt.io/${details.contract_address}/storage`;
    }
    else if (url.startsWith('ipfs://')) href = 'https://ipfs.io/ipfs/' + url.slice(7);
    else if (url.startsWith('ar://')) href = 'https://arweave.net/' + url.slice(5);

    const linkText = escapeHTML(truncateUrl(url, 35));
    const link = isDataUri
        ? `<a href="javascript:void(0)" class="data-uri-link" data-uri="${escapeHTML(url)}" title="Click to open data URI">${linkText}</a>`
        : `<a href="${escapeHTML(href)}" target="_blank" title="${escapeHTML(url)}">${linkText}</a>`;

    return `<div class="url-with-badge">${badge}${link}</div>`;
}

function renderPagination() {
    const el = document.getElementById('pagination');
    if (!el) return;

    const perPage = state.dbPerPage || 50;
    let html = '';

    // Per-page selector
    html += `<select class="per-page-select" id="per-page-select">
        ${[25, 50, 100, 200].map(n => `<option value="${n}" ${n === perPage ? 'selected' : ''}>${n}/page</option>`).join('')}
    </select>`;

    if (state.dbPages > 1) {
        // First + Prev
        if (state.dbPage > 1) {
            html += `<button class="page-btn" data-page="1">&laquo;</button>`;
            html += `<button class="page-btn" data-page="${state.dbPage - 1}">Prev</button>`;
        }

        // Page numbers
        const start = Math.max(1, state.dbPage - 3);
        const end = Math.min(state.dbPages, state.dbPage + 3);
        for (let i = start; i <= end; i++) {
            html += `<button class="page-btn ${i === state.dbPage ? 'active' : ''}" data-page="${i}">${i}</button>`;
        }

        // Next + Last
        if (state.dbPage < state.dbPages) {
            html += `<button class="page-btn" data-page="${state.dbPage + 1}">Next</button>`;
            html += `<button class="page-btn" data-page="${state.dbPages}">&raquo;</button>`;
        }
    }

    html += `<span class="page-info">${state.dbTotal} items</span>`;
    el.innerHTML = html;

    el.querySelectorAll('.page-btn').forEach(btn => {
        btn.addEventListener('click', () => {
            state.dbPage = parseInt(btn.dataset.page);
            fetchCollectionPage();
        });
    });

    const perPageSelect = document.getElementById('per-page-select');
    if (perPageSelect) {
        perPageSelect.addEventListener('change', () => {
            state.dbPerPage = parseInt(perPageSelect.value);
            state.dbPage = 1;
            fetchCollectionPage();
        });
    }
}

function openDetailPanel(item) {
    const overlay = document.getElementById('detail-overlay');
    const content = document.getElementById('detail-content');
    if (!overlay || !content) return;

    const score = item.preservation_score || 0;
    const scoreClass = score >= 75 ? 'score-high' : score >= 40 ? 'score-mid' : 'score-low';

    // Parse preservation breakdown
    let breakdown = {};
    try {
        breakdown = typeof item.preservation_breakdown === 'string'
            ? JSON.parse(item.preservation_breakdown)
            : (item.preservation_breakdown || {});
    } catch (e) {}

    // Image preview — build ordered fallback chain
    function resolveUrl(url) {
        if (!url) return '';
        if (url.startsWith('ipfs://')) return 'https://nftstorage.link/ipfs/' + url.slice(7);
        if (url.startsWith('ar://')) return 'https://arweave.net/' + url.slice(5);
        return url;
    }

    const mediaSrcs = [];
    if (item.backup_has_media) mediaSrcs.push(api.getMediaUrl(item.id));
    [item.metadata_image, item.metadata_animation_url, item.api_render_url, item.csv_render_url, item.csv_thumbnail]
        .forEach(u => { const r = resolveUrl(u); if (r) mediaSrcs.push(r); });

    const imgSrc = mediaSrcs[0] || '';
    const isVideo = /\.(mp4|webm|mov|ogv)($|\?)/i.test(imgSrc) || (item.backup_media_ext && /mp4|webm|mov/i.test(item.backup_media_ext));

    // Preservation bars
    const factors = [
        { label: 'Storage Durability', score: breakdown.durability?.score || 0, max: 40 },
        { label: 'Local Backup', score: breakdown.backup?.score || 0, max: 25 },
        { label: 'Metadata Completeness', score: breakdown.completeness?.score || 0, max: 14 },
        { label: 'Media Accessibility', score: breakdown.accessibility || 0, max: 15 },
        { label: 'Custody', score: breakdown.custody?.score || 0, max: 5 },
    ];

    const barsHtml = factors.map(f => {
        const pct = Math.round((f.score / f.max) * 100);
        const cls = pct >= 75 ? 'bar-high' : pct >= 40 ? 'bar-mid' : 'bar-low';
        return `
            <div class="breakdown-row">
                <span class="breakdown-label">${f.label}</span>
                <div class="breakdown-bar-track"><div class="breakdown-bar-fill ${cls}" style="width:${pct}%"></div></div>
                <span class="breakdown-val">${f.score}/${f.max}</span>
            </div>`;
    }).join('');

    // Missing fields
    const missingFields = breakdown.completeness?.missing || [];
    const missingHtml = missingFields.length
        ? `<div class="detail-missing"><strong>Missing:</strong> ${missingFields.join(', ')}</div>`
        : '';

    // Backup info — reflects the real columns: has_media is the primary
    // signal (artwork file on disk), backup_path without media means the
    // folder exists but no fetch has landed yet, and nothing = truly
    // unbacked-up. backup_source is a legacy scan-backups field that
    // doesn't fire for items downloaded via Backup Tester Re-fetch, so
    // we don't gate the whole panel on it anymore.
    let status, statusCls, statusDetail;
    if (item.backup_has_media) {
        status = 'Backed up';
        statusCls = 'backup-status-ok';
        const parts = [];
        if (item.backup_media_ext) parts.push(`<code>artwork${escapeHTML(item.backup_media_ext)}</code>`);
        if (item.backup_offline_ready) parts.push('offline-ready');
        statusDetail = parts.length ? parts.join(' · ') : '';
    } else if (item.backup_path) {
        status = 'Folder only (no artwork fetched yet)';
        statusCls = 'backup-status-partial';
        statusDetail = '';
    } else {
        status = 'Not backed up';
        statusCls = 'backup-status-none';
        statusDetail = '';
    }

    // Review flags + IPFS issue surface real problems the user marked
    // in the tester. All optional — only rendered when present.
    const reviewLabel = item.backup_review_status === 'ok' ? 'OK'
        : item.backup_review_status === 'needs_review' ? 'Needs Review'
        : item.backup_review_status === 'broken' ? 'Broken'
        : '';
    const reviewHtml = reviewLabel
        ? `<p><strong>Review:</strong> <span class="backup-review-${item.backup_review_status}">${reviewLabel}</span>${item.backup_review_note ? ` — ${escapeHTML(item.backup_review_note)}` : ''}</p>`
        : '';
    const ipfsIssueHtml = item.backup_ipfs_issue
        ? `<p><strong>IPFS Issue:</strong> <span class="backup-ipfs-issue">${escapeHTML(item.backup_ipfs_issue)}</span></p>`
        : '';
    // Patch-log indicator — check backend for BACKUP_NOTE.md existence.
    // Async-populated after render to avoid blocking the panel open.
    const patchLogHtml = `<p id="detail-patch-log-${item.id}" style="display:none"><strong>Patches:</strong> <a href="/tester.html#item-${item.id}" target="_blank" rel="noopener">view log &rarr;</a></p>`;

    // scan-backups legacy match metadata — shown as a small supplemental
    // line when present, never as the primary "is it backed up" signal.
    const matchHtml = item.backup_source
        ? `<p class="backup-match-note"><small>Matched via ${item.backup_source === 'html_index' ? 'HTML index' : 'folder scan'} (score: ${item.backup_match_score})</small></p>`
        : '';

    // Jump-to-tester — loads this exact item in the Backup Tester via the
    // hash route the tester already handles (#item-<id>). Opens in a new
    // tab so the Collection view stays where it was.
    const openInTesterBtn = `<a href="/tester.html#item-${item.id}" target="_blank" rel="noopener" class="btn-open-in-tester">Open in Backup Tester &rarr;</a>`;

    const backupHtml = `
        <div class="detail-section">
            <h3>Backup Status</h3>
            <p class="backup-status-line ${statusCls}"><strong>${status}</strong>${statusDetail ? ` &nbsp;·&nbsp; ${statusDetail}` : ''}</p>
            ${item.backup_path ? `<p><strong>Path:</strong> <code>${escapeHTML(item.backup_path)}</code>${item.backup_has_media ? ` <button class="copy-btn open-folder-btn" data-path="${escapeHTML(item.backup_path)}" data-ext="${escapeHTML(item.backup_media_ext || '.html')}" data-medium="${escapeHTML(item.medium || '')}" title="Open artwork in browser">View</button>` : ''}</p>` : ''}
            ${reviewHtml}
            ${ipfsIssueHtml}
            ${patchLogHtml}
            ${matchHtml}
            <div class="backup-actions">${openInTesterBtn}</div>
        </div>`;

    content.innerHTML = `
        <h2 class="detail-title">${escapeHTML(item.name || '')}</h2>
        <p class="detail-artist">${escapeHTML(item.artist || 'Unknown artist')}</p>

        <div class="detail-layout">
            <div class="detail-left">
                ${imgSrc
                    ? (isVideo
                        ? `<video src="${escapeHTML(imgSrc)}" class="detail-image" controls muted autoplay loop></video>`
                        : `<img src="${escapeHTML(imgSrc)}" class="detail-image" data-fallbacks="${escapeHTML(JSON.stringify(mediaSrcs.slice(1)))}" alt="${escapeHTML(item.name || '')}"
                            onerror="(function(el){var fb=JSON.parse(el.dataset.fallbacks||'[]');if(fb.length){el.dataset.fallbacks=JSON.stringify(fb.slice(1));el.src=fb[0]}else{el.style.display='none';el.insertAdjacentHTML('afterend','<div class=detail-image-placeholder>No preview</div>')}})(this)">`)
                    : '<div class="detail-image-placeholder">No preview</div>'}
            </div>
            <div class="detail-right">
                <div class="preview-score-header">
                    <div class="preview-score-circle ${scoreClass}">
                        <span class="preview-score-num">${Math.round(score)}</span>
                        <span class="preview-score-label">/ 100</span>
                    </div>
                </div>
                <div class="preview-breakdown">${barsHtml}</div>
                ${missingHtml}
            </div>
        </div>

        <div class="detail-sections">
            <div class="detail-section">
                <h3>Acquisition</h3>
                <div class="detail-grid">
                    ${item.acq_number ? `<p><strong>#</strong> ${item.acq_number}</p>` : ''}
                    ${item.acq_date ? `<p><strong>Date:</strong> ${escapeHTML(item.acq_date)}</p>` : ''}
                    ${item.acq_price_crypto ? `<p><strong>Price:</strong> ${escapeHTML(item.acq_price_crypto)}</p>` : ''}
                    ${item.acq_price_usd ? `<p><strong>USD:</strong> $${item.acq_price_usd.toLocaleString()}</p>` : ''}
                    ${item.inflow_tx ? `<p><strong>Inflow Tx:</strong> <a href="${item.inflow_tx.startsWith('http') ? escapeHTML(item.inflow_tx) : item.chain === 'XTZ' ? 'https://tzkt.io/' + escapeHTML(item.inflow_tx) : 'https://etherscan.io/tx/' + escapeHTML(item.inflow_tx)}" target="_blank">${escapeHTML(item.inflow_tx.slice(0, 12))}...</a></p>` : ''}
                    ${item.acquisition_tx ? `<p><strong>Acquisition Tx:</strong> <a href="${item.acquisition_tx.startsWith('http') ? escapeHTML(item.acquisition_tx) : item.chain === 'XTZ' ? 'https://tzkt.io/' + escapeHTML(item.acquisition_tx) : 'https://etherscan.io/tx/' + escapeHTML(item.acquisition_tx)}" target="_blank">${escapeHTML(item.acquisition_tx.slice(0, 12))}...</a></p>` : ''}
                    ${item.inflow_tx && !item.acquisition_tx && (!item.acq_price_crypto || item.acq_price_crypto === 'N/A') ? `<p><button class="find-acq-btn" data-id="${item.id}" style="cursor:pointer;background:#ff9800;color:#000;border:none;padding:2px 8px;font-family:inherit;font-size:0.75rem">Find Acquisition Tx</button></p>` : ''}
                </div>
            </div>

            <div class="detail-section">
                <h3>Metadata</h3>
                <div class="detail-grid">
                    <p><strong>Chain:</strong> <span class="chain-badge chain-${item.chain || 'UNK'}">${item.chain || '?'}</span></p>
                    ${item.platform ? `<p><strong>Platform:</strong> ${escapeHTML(item.platform)}</p>` : ''}
                    ${item.medium || item.file_type ? `<p><strong>Medium:</strong> ${escapeHTML(item.medium || item.file_type)}</p>` : ''}
                    ${item.art_category ? `<p><strong>Category:</strong> ${escapeHTML(item.art_category)}</p>` : ''}
                    ${item.edition_number ? `<p><strong>Edition:</strong> ${escapeHTML(item.edition_number)}</p>` : ''}
                    ${item.contract_address ? `<p><strong>Contract:</strong> <code>${escapeHTML(item.contract_address)}</code></p>` : ''}
                    ${item.token_id ? `<p><strong>Token ID:</strong> ${escapeHTML(item.token_id)}</p>` : ''}
                    ${(item.owner_address || item.acquired_by_wallet) ? `<p><strong>Owner:</strong> ${(() => {
                        const c = classifyCustody(item);
                        const addr = c.address || item.owner_address || item.acquired_by_wallet || '';
                        const short = addr.length > 16 ? addr.slice(0, 8) + '...' + addr.slice(-6) : addr;
                        const tierBadges = {
                            vault:    '<span class="custody-badge custody-vault">&#x1F512; Vault</span>',
                            hot:      '<span class="custody-badge custody-hot">&#x1F525; Hot</span>',
                            external: '<span class="custody-badge custody-external">&#x25CB; External</span>',
                            burned:   '<span class="custody-badge custody-burned">&#x2620; Burned</span>',
                            unknown:  '',
                        };
                        const badge = tierBadges[c.tier] || '';
                        const src = c.source === 'acquired' ? ' <span class="owner-source" title="No current-ownership data — falling back to the wallet that received this token">(acquired by)</span>' : '';
                        return badge + ' <code>' + escapeHTML(short) + '</code>' + src + ' <button class="copy-btn" onclick="navigator.clipboard.writeText(\'' + escapeHTML(addr) + '\');this.textContent=\'Copied\';setTimeout(()=>this.textContent=\'Copy\',1000)" title="' + escapeHTML(addr) + '">Copy</button>';
                    })()}</p>` : ''}
                    ${item.storage_method ? `<p><strong>Storage:</strong> ${escapeHTML(item.storage_method)}</p>` : ''}
                    ${item.link ? `<p><a href="${escapeHTML(item.link)}" target="_blank">External Link</a></p>` : ''}
                </div>
            </div>

            ${backupHtml}

            ${item.curatorial_note ? `<div class="detail-section"><h3>Curatorial Note</h3><p>${escapeHTML(item.curatorial_note)}</p></div>` : ''}
            ${item.metadata_description ? `<div class="detail-section"><h3>Description</h3><p>${escapeHTML(item.metadata_description.slice(0, 500))}</p></div>` : ''}
        </div>
    `;

    overlay.style.display = 'flex';

    // Async: does this item's backup have a BACKUP_NOTE.md? Only show the
    // "view log" row if patches have actually been recorded. Non-blocking —
    // the detail panel renders immediately, the link fades in if relevant.
    if (item.backup_path) {
        fetch(`${API_BASE}/db/tester/backup-note/${item.id}`)
            .then(r => r.ok ? r.json() : null)
            .then(data => {
                if (data && data.exists) {
                    const row = document.getElementById(`detail-patch-log-${item.id}`);
                    if (row) row.style.display = '';
                }
            })
            .catch(() => { /* silent — link just stays hidden */ });
    }

    // Wire up "Find Acquisition Tx" button
    const findBtn = content.querySelector('.find-acq-btn');
    if (findBtn) {
        findBtn.addEventListener('click', async (e) => {
            e.stopPropagation();
            const itemId = findBtn.dataset.id;
            findBtn.textContent = 'Searching...';
            findBtn.disabled = true;
            try {
                const resp = await fetch(`${API_BASE}/db/collection/${itemId}/find-acquisition`, { method: 'POST' });
                const data = await resp.json();
                if (data.candidates && data.candidates.length > 0) {
                    let html = '<div style="margin-top:4px"><strong>Candidate Transactions:</strong><ul style="list-style:none;padding:0;margin:4px 0">';
                    for (const c of data.candidates) {
                        const txUrl = c.token === 'XTZ' ? `https://tzkt.io/${c.tx_hash}` : `https://etherscan.io/tx/${c.tx_hash}`;
                        const label = `${c.amount} ${c.token}${c.usd_value ? ' ($' + c.usd_value + ')' : ''} — ${c.timestamp ? c.timestamp.split('T')[0] : ''}${c.from_wallet ? ' from ' + c.from_wallet : ''}`;
                        html += `<li style="margin:2px 0"><a href="${txUrl}" target="_blank" style="font-size:0.7rem">${label}</a> <button class="select-acq-btn" data-item="${itemId}" data-tx="${c.tx_hash}" data-price="${c.amount} ${c.token}" data-usd="${c.usd_value || ''}" style="cursor:pointer;background:#4caf50;color:#fff;border:none;padding:1px 6px;font-size:0.65rem">Select</button></li>`;
                    }
                    html += '</ul></div>';
                    findBtn.outerHTML = html;

                    // Wire select buttons
                    content.querySelectorAll('.select-acq-btn').forEach(btn => {
                        btn.addEventListener('click', async (ev) => {
                            ev.stopPropagation();
                            const resp2 = await fetch(`${API_BASE}/db/collection/${btn.dataset.item}/set-acquisition`, {
                                method: 'PUT',
                                headers: { 'Content-Type': 'application/json' },
                                body: JSON.stringify({
                                    tx_hash: btn.dataset.tx,
                                    price_crypto: btn.dataset.price,
                                    price_usd: parseFloat(btn.dataset.usd) || null,
                                }),
                            });
                            if (resp2.ok) {
                                btn.textContent = 'Saved!';
                                btn.style.background = '#888';
                                fetchCollectionPage();
                            }
                        });
                    });
                } else {
                    findBtn.textContent = 'No candidates found';
                    findBtn.style.background = '#666';
                }
            } catch (err) {
                findBtn.textContent = 'Error';
                findBtn.style.background = '#f44336';
            }
        });
    }
}

function updatePreservationSummary() {
    if (!state.dbStats) return;
    const stats = state.dbStats;
    elements.preservationSummary.innerHTML = `
        <p class="summary-label">Preservation</p>
        <p class="summary-avg">Avg: <strong>${stats.avg_preservation}</strong>/100</p>
    `;
}

// ---------------------------------------------------------------------------
// Valuation currency helpers
// ---------------------------------------------------------------------------

function _updateValSortArrows() {
    document.querySelectorAll('.val-sortable').forEach(th => {
        th.classList.remove('sort-asc', 'sort-desc');
        if (th.dataset.sort === state.valSort.key) {
            th.classList.add(state.valSort.dir === 'asc' ? 'sort-asc' : 'sort-desc');
        }
    });
}

function _valCryptoPrice(item) {
    // Get the USD price per unit for this item's chain
    const chain = item.chain || 'ETH';
    if (chain === 'XTZ') return state.livePrices?.xtz || state.valData?.summary?.xtz_price_usd || 0;
    return state.livePrices?.eth || state.valData?.summary?.eth_price_usd || 0;
}

function _valCryptoSym(item) {
    return (item.chain || 'ETH') === 'XTZ' ? 'XTZ' : 'ETH';
}

function _valFmtCrypto(val, item) {
    if (val == null) return '-';
    const sym = _valCryptoSym(item);
    return `${val.toFixed(4)}<span class="crypto-sym">${sym}</span>`;
}

function _valFmtUsd(val, item) {
    if (val == null) return '-';
    const price = _valCryptoPrice(item);
    const usd = val * price;
    return `$${usd.toLocaleString(undefined, { minimumFractionDigits: 0, maximumFractionDigits: 0 })}`;
}

function _valFmt(val, item) {
    if (state.valCurrency === 'usd') return _valFmtUsd(val, item);
    return _valFmtCrypto(val, item);
}

async function exportCollection() {
    try {
        const response = await fetch(`${API_BASE}/db/export/csv`);
        if (!response.ok) throw new Error('Export failed');
        const blob = await response.blob();
        downloadBlob(blob, 'collection_export.csv');
    } catch (error) {
        alert('Export failed: ' + error.message);
    }
}

// ---------------------------------------------------------------------------
// Valuation Mode
// ---------------------------------------------------------------------------

async function loadValuation() {
    showStatus('Loading valuation data...');
    elements.valuationDisplay.style.display = 'none';

    const params = {};
    const search = elements.valSearch?.value?.trim();
    if (search) params.search = search;
    const edition = elements.valEditionFilter?.value;
    if (edition) params.edition_type = edition;
    let sort = state.valSort.key || 'val_estimated_eth';
    // When in USD mode and sorting by crypto value, use USD sort instead
    if (state.valCurrency === 'usd' && sort === 'val_estimated_eth') {
        sort = 'val_estimated_usd';
    }
    params.sort = sort;
    params.order = state.valSort.dir || 'desc';
    // Sync sidebar dropdown if it exists
    if (elements.valSort) elements.valSort.value = state.valSort.key;

    try {
        const data = await api.fetchValuation(params);
        state.valData = data;

        renderValSummary(data.summary);
        renderValTable(data.items);
        renderValSidebarStats(data.summary);
        _updateValSortArrows();
        // Only render charts if breakdown is open (avoid unnecessary work)
        const breakdownEl = document.getElementById('val-breakdown-details');
        if (breakdownEl && breakdownEl.open) {
            renderValBreakdown(data.items, data.summary);
        }

        hideStatus();
        elements.valuationDisplay.style.display = 'block';
    } catch (error) {
        showStatus('Error', error.message, false, true);
    }
}

function renderValSummary(summary) {
    const el = elements.valSummaryCards;
    if (!el) return;

    const pctValued = summary.total_items ? Math.round(summary.valued_items / summary.total_items * 100) : 0;
    const isUsd = state.valCurrency === 'usd';

    // Live prices
    const liveEth = state.livePrices?.eth || summary.eth_price_usd || 0;
    const liveXtz = state.livePrices?.xtz || summary.xtz_price_usd || 0;

    // Current totals
    const curEthUsd = summary.total_eth * liveEth;
    const curXtzUsd = (summary.total_xtz || 0) * liveXtz;
    const curTotalUsd = curEthUsd + curXtzUsd;

    // Previous totals
    const prevEthUsd = (summary.total_prev_eth || 0) * (summary.prev_eth_price_usd || 0);
    const prevXtzUsd = (summary.total_prev_xtz || 0) * (summary.prev_xtz_price_usd || 0);
    const prevTotalUsd = summary.total_prev_usd || (prevEthUsd + prevXtzUsd);

    let currentCard, prevCard;

    if (isUsd) {
        currentCard = `
            <span class="val-card-num">$${Math.round(curTotalUsd).toLocaleString()}</span>
            <span class="val-card-label">Total Estimated Value</span>
            <span class="val-card-sub">${summary.total_eth.toFixed(2)} ETH + ${(summary.total_xtz || 0).toLocaleString()} XTZ</span>`;
        prevCard = `
            <span class="val-card-num">$${Math.round(prevTotalUsd).toLocaleString()}</span>
            <span class="val-card-label">Q3 '25 Valuation</span>
            <span class="val-card-sub">${(summary.total_prev_eth || 0).toFixed(2)} ETH + ${(summary.total_prev_xtz || 0).toLocaleString()} XTZ</span>`;
    } else {
        currentCard = `
            <span class="val-card-num">${summary.total_eth.toFixed(2)} <span class="crypto-sym" style="font-size:0.9rem;opacity:0.7">ETH</span></span>
            <span class="val-card-label">Total Estimated Value (ETH)</span>
            ${(summary.total_xtz || 0) > 0 ? `<span class="val-card-sub">${(summary.total_xtz || 0).toLocaleString()} XTZ</span>` : ''}
            <span class="val-card-sub">$${Math.round(curTotalUsd).toLocaleString()}</span>`;
        prevCard = `
            <span class="val-card-num">${(summary.total_prev_eth || 0).toFixed(2)} <span class="crypto-sym" style="font-size:0.9rem;opacity:0.7">ETH</span></span>
            <span class="val-card-label">Q3 '25 Valuation</span>
            ${(summary.total_prev_xtz || 0) > 0 ? `<span class="val-card-sub">${(summary.total_prev_xtz || 0).toLocaleString()} XTZ</span>` : ''}
            ${prevTotalUsd ? `<span class="val-card-sub">$${Math.round(prevTotalUsd).toLocaleString()}</span>` : ''}`;
    }

    // P&L card — in USD mode show gain/loss vs acq, in crypto mode show cost basis
    let thirdCard;
    if (isUsd && summary.cost_basis_usd) {
        const pnl = curTotalUsd - summary.cost_basis_usd;
        const pnlPct = (pnl / summary.cost_basis_usd) * 100;
        const pnlSign = pnl >= 0 ? '+' : '';
        const pnlCls = pnl >= 0 ? 'val-gain' : 'val-loss';
        thirdCard = `
            <span class="val-card-num ${pnlCls}">${pnlSign}$${Math.abs(Math.round(pnl)).toLocaleString()}</span>
            <span class="val-card-label">P&L vs Acq (${pnlSign}${pnlPct.toFixed(1)}%)</span>
            <span class="val-card-sub">Cost Basis: $${summary.cost_basis_usd.toLocaleString()}</span>`;
    } else {
        thirdCard = `
            <span class="val-card-num">$${summary.cost_basis_usd.toLocaleString()}</span>
            <span class="val-card-label">Cost Basis (USD)</span>`;
    }

    el.innerHTML = `
        <div class="val-card">${currentCard}</div>
        <div class="val-card">${prevCard}</div>
        <div class="val-card">${thirdCard}</div>
        <div class="val-card">
            <span class="val-card-num">${summary.valued_items} / ${summary.total_items}</span>
            <span class="val-card-label">Items Valued (${pctValued}%)</span>
            ${summary.last_valued ? `<span class="val-card-sub" style="opacity:0.5">Last run: ${new Date(summary.last_valued).toLocaleDateString('en-US', { month: 'short', day: 'numeric' })} ${new Date(summary.last_valued).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' })}</span>` : ''}
        </div>
    `;
}

function renderValTable(items) {
    const tbody = elements.valuationTableBody;
    if (!tbody) return;

    const isUsd = state.valCurrency === 'usd';

    const methodLabels = {
        'floor': 'Floor',
        'floor_x_trait': 'Floor x Trait',
        'bid': 'Bid',
        'last_sale': 'Last Sale',
        'last_sale_decayed': 'Sale (Decayed)',
        'sale_floor_avg': 'Sale+Floor',
        'sale_bid_avg': 'Sale+Bid',
        'decayed_floor_avg': 'Decayed+Floor',
        'floor_manual_avg': 'Floor+Manual',
        'artist_cheapest_1of1': 'Artist Floor',
        'artist_1of1_sale': 'Artist Sale',
        'artist_sale_decayed': 'Artist (Decayed)',
        'manual': 'Manual',
    };

    tbody.innerHTML = items.map(item => {
        const est = item.val_estimated_eth;
        const prev = item.val_prev_crypto;
        const acqUsd = item.acq_price_usd;

        // Format helper — respects toggle
        const fmt = (v) => _valFmt(v, item);

        // Gain/loss: USD mode = vs acq price, crypto mode = vs prev valuation
        let changeHtml = '';
        if (isUsd && est && acqUsd) {
            const curUsd = est * _valCryptoPrice(item);
            const diff = curUsd - acqUsd;
            const pct = (diff / acqUsd) * 100;
            const cls = diff >= 0 ? 'val-gain' : 'val-loss';
            const sign = diff >= 0 ? '+' : '';
            changeHtml = `<span class="${cls}">${sign}${pct.toFixed(1)}%</span>`;
        } else if (!isUsd && est && prev) {
            const diff = est - prev;
            const pct = (diff / prev) * 100;
            const cls = diff >= 0 ? 'val-gain' : 'val-loss';
            const sign = diff >= 0 ? '+' : '';
            changeHtml = `<span class="${cls}">${sign}${pct.toFixed(1)}%</span>`;
        }

        // Last sale with optional link
        let saleHtml = '-';
        if (item.val_last_sale_eth) {
            const saleDisplay = fmt(item.val_last_sale_eth);
            if (item.val_last_sale_tx) {
                saleHtml = `<a href="${escapeHTML(item.val_last_sale_tx)}" target="_blank" onclick="event.stopPropagation()" title="View transaction">${saleDisplay}</a>`;
            } else {
                saleHtml = saleDisplay;
            }
        }

        return `
            <tr data-id="${item.id}">
                <td class="col-acq">${item.acq_number || ''}</td>
                <td class="col-name" title="${escapeHTML(item.name || '')}">${escapeHTML(item.name || '')}</td>
                <td class="col-artist">${renderArtistCell(item)}</td>
                <td class="col-type"><span class="edition-badge edition-${(item.edition_type || '').replace(/\//g, '')}">${escapeHTML(item.edition_type || '?')}</span></td>
                <td class="col-price">${acqUsd ? '$' + acqUsd.toLocaleString() : '-'}</td>
                <td class="col-val">${est ? fmt(est) : '<span class="na-text">-</span>'} ${changeHtml}</td>
                <td class="col-prev">${fmt(prev)}</td>
                <td class="col-floor">${fmt(item.val_floor_eth)}</td>
                <td class="col-bid">${fmt(item.val_best_bid_eth)}</td>
                <td class="col-sale">${saleHtml}</td>
                <td class="col-method"><span class="method-badge">${methodLabels[item.val_method] || item.val_method || '-'}</span></td>
            </tr>
        `;
    }).join('');

    // Row click -> detail panel
    tbody.querySelectorAll('tr').forEach((tr, i) => {
        tr.style.cursor = 'pointer';
        tr.addEventListener('click', () => openValDetailPanel(items[i]));
    });
}

// ---------------------------------------------------------------------------
// Valuation Breakdown Charts
// ---------------------------------------------------------------------------

function _destroyValCharts() {
    Object.values(state.valCharts).forEach(c => { try { c.destroy(); } catch(e) {} });
    state.valCharts = {};
}

function renderValBreakdown(items, summary) {
    if (!document.getElementById('chart-edition-type')) return;
    if (typeof Chart === 'undefined') return;

    _destroyValCharts();

    const isUsd = state.valCurrency === 'usd';
    const valued = items.filter(i => i.val_estimated_eth);

    // Color palette
    const orange = '#ff4c00';
    const blue = '#02b0f4';
    const cream = '#efe9d8';
    const darkBg = 'rgba(255,255,255,0.05)';
    const palette = [orange, blue, cream, '#ff8c42', '#4ecdc4', '#a855f7', '#22c55e', '#f43f5e', '#eab308', '#6366f1', '#ec4899', '#14b8a6'];

    // Chart.js defaults
    Chart.defaults.font.family = "'DOS VGA 437 Win', monospace";
    Chart.defaults.font.size = 11;
    Chart.defaults.color = 'rgba(255,255,255,0.6)';
    Chart.defaults.plugins.legend.labels.boxWidth = 12;
    Chart.defaults.plugins.legend.labels.padding = 8;
    Chart.defaults.elements.arc.borderWidth = 0;

    // Helper: get display value for an item
    const itemVal = (item) => {
        if (!item.val_estimated_eth) return 0;
        if (isUsd) return item.val_estimated_eth * _valCryptoPrice(item);
        return item.val_estimated_eth;
    };

    const valLabel = isUsd ? 'USD' : 'ETH/XTZ';

    // ---- 1. Edition Type Doughnut ----
    const byType = {};
    valued.forEach(i => {
        const t = i.edition_type || 'Unknown';
        byType[t] = (byType[t] || 0) + itemVal(i);
    });
    const typeLabels = Object.keys(byType);
    const typeData = Object.values(byType).map(v => isUsd ? Math.round(v) : parseFloat(v.toFixed(2)));

    state.valCharts.editionType = new Chart(document.getElementById('chart-edition-type'), {
        type: 'doughnut',
        data: {
            labels: typeLabels,
            datasets: [{
                data: typeData,
                backgroundColor: [orange, blue, cream, '#ff8c42'],
                borderWidth: 0,
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            cutout: '55%',
            plugins: {
                legend: { position: 'right' },
                tooltip: {
                    callbacks: {
                        label: (ctx) => {
                            const v = ctx.parsed;
                            return isUsd ? ` $${v.toLocaleString()}` : ` ${v.toFixed(2)}`;
                        }
                    }
                }
            }
        }
    });

    // ---- 2. Valuation Methods Bar ----
    const methodLabels = {
        'floor': 'Floor', 'floor_x_trait': 'Floor x Trait', 'bid': 'Bid',
        'last_sale': 'Last Sale', 'last_sale_decayed': 'Sale (Decayed)',
        'sale_floor_avg': 'Sale+Floor', 'sale_bid_avg': 'Sale+Bid',
        'decayed_floor_avg': 'Decayed+Floor', 'floor_manual_avg': 'Floor+Manual',
        'artist_cheapest_1of1': 'Artist Floor', 'artist_1of1_sale': 'Artist Sale',
        'artist_sale_decayed': 'Artist (Decayed)', 'manual': 'Manual',
    };
    const byMethod = {};
    valued.forEach(i => {
        const m = i.val_method || 'unknown';
        byMethod[m] = (byMethod[m] || 0) + 1;
    });
    // Sort by count desc
    const methodEntries = Object.entries(byMethod).sort((a, b) => b[1] - a[1]);

    state.valCharts.methods = new Chart(document.getElementById('chart-methods'), {
        type: 'bar',
        data: {
            labels: methodEntries.map(([k]) => methodLabels[k] || k),
            datasets: [{
                data: methodEntries.map(([, v]) => v),
                backgroundColor: orange,
                borderWidth: 0,
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            indexAxis: 'y',
            plugins: { legend: { display: false } },
            scales: {
                x: { grid: { color: 'rgba(255,255,255,0.05)' }, ticks: { color: 'rgba(255,255,255,0.5)' } },
                y: { grid: { display: false }, ticks: { color: 'rgba(255,255,255,0.6)', font: { size: 10 } } }
            }
        }
    });

    // ---- 3. Chain Split Doughnut ----
    const byChain = {};
    valued.forEach(i => {
        const c = i.chain || 'ETH';
        byChain[c] = (byChain[c] || 0) + itemVal(i);
    });
    const chainLabels = Object.keys(byChain);
    const chainData = Object.values(byChain).map(v => isUsd ? Math.round(v) : parseFloat(v.toFixed(2)));

    state.valCharts.chainSplit = new Chart(document.getElementById('chart-chain-split'), {
        type: 'doughnut',
        data: {
            labels: chainLabels,
            datasets: [{
                data: chainData,
                backgroundColor: [blue, orange],
                borderWidth: 0,
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            cutout: '55%',
            plugins: {
                legend: { position: 'right' },
                tooltip: {
                    callbacks: {
                        label: (ctx) => {
                            const v = ctx.parsed;
                            return isUsd ? ` $${v.toLocaleString()}` : ` ${v.toFixed(2)}`;
                        }
                    }
                }
            }
        }
    });

    // ---- 4. Top 10 Holdings ----
    const top10 = [...valued].sort((a, b) => itemVal(b) - itemVal(a)).slice(0, 10);

    state.valCharts.topHoldings = new Chart(document.getElementById('chart-top-holdings'), {
        type: 'bar',
        data: {
            labels: top10.map(i => {
                const n = i.name || 'Untitled';
                return n.length > 30 ? n.slice(0, 28) + '...' : n;
            }),
            datasets: [{
                data: top10.map(i => isUsd ? Math.round(itemVal(i)) : parseFloat(itemVal(i).toFixed(4))),
                backgroundColor: blue,
                borderWidth: 0,
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            indexAxis: 'y',
            plugins: {
                legend: { display: false },
                tooltip: {
                    callbacks: {
                        label: (ctx) => isUsd ? ` $${ctx.parsed.x.toLocaleString()}` : ` ${ctx.parsed.x.toFixed(4)}`
                    }
                }
            },
            scales: {
                x: { grid: { color: 'rgba(255,255,255,0.05)' }, ticks: { color: 'rgba(255,255,255,0.5)' } },
                y: { grid: { display: false }, ticks: { color: 'rgba(255,255,255,0.6)', font: { size: 10 } } }
            }
        }
    });

    // ---- 5. Top Gainers & Losers ----
    const withChange = valued.map(i => {
        let pct = null;
        if (isUsd && i.val_estimated_eth && i.acq_price_usd) {
            const curUsd = i.val_estimated_eth * _valCryptoPrice(i);
            pct = ((curUsd - i.acq_price_usd) / i.acq_price_usd) * 100;
        } else if (!isUsd && i.val_estimated_eth && i.val_prev_crypto) {
            pct = ((i.val_estimated_eth - i.val_prev_crypto) / i.val_prev_crypto) * 100;
        }
        return { ...i, _pct: pct };
    }).filter(i => i._pct !== null && isFinite(i._pct));

    const gainers = [...withChange].sort((a, b) => b._pct - a._pct).slice(0, 5);
    const losers = [...withChange].sort((a, b) => a._pct - b._pct).slice(0, 5).reverse();
    const glItems = [...gainers, ...losers];

    state.valCharts.gainersLosers = new Chart(document.getElementById('chart-gainers-losers'), {
        type: 'bar',
        data: {
            labels: glItems.map(i => {
                const n = i.name || 'Untitled';
                return n.length > 25 ? n.slice(0, 23) + '...' : n;
            }),
            datasets: [{
                data: glItems.map(i => parseFloat(i._pct.toFixed(1))),
                backgroundColor: glItems.map(i => i._pct >= 0 ? '#22c55e' : '#ef4444'),
                borderWidth: 0,
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            indexAxis: 'y',
            plugins: {
                legend: { display: false },
                tooltip: {
                    callbacks: {
                        label: (ctx) => ` ${ctx.parsed.x > 0 ? '+' : ''}${ctx.parsed.x.toFixed(1)}%`
                    }
                }
            },
            scales: {
                x: {
                    grid: { color: 'rgba(255,255,255,0.05)' },
                    ticks: { color: 'rgba(255,255,255,0.5)', callback: (v) => v + '%' }
                },
                y: { grid: { display: false }, ticks: { color: 'rgba(255,255,255,0.6)', font: { size: 10 } } }
            }
        }
    });

    // ---- 6. Value by Artist (Top 10) ----
    const byArtist = {};
    valued.forEach(i => {
        const a = i.artist || 'Unknown';
        byArtist[a] = (byArtist[a] || 0) + itemVal(i);
    });
    const artistEntries = Object.entries(byArtist).sort((a, b) => b[1] - a[1]).slice(0, 10);

    state.valCharts.byArtist = new Chart(document.getElementById('chart-by-artist'), {
        type: 'bar',
        data: {
            labels: artistEntries.map(([a]) => a.length > 25 ? a.slice(0, 23) + '...' : a),
            datasets: [{
                data: artistEntries.map(([, v]) => isUsd ? Math.round(v) : parseFloat(v.toFixed(2))),
                backgroundColor: cream,
                borderWidth: 0,
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            indexAxis: 'y',
            plugins: {
                legend: { display: false },
                tooltip: {
                    callbacks: {
                        label: (ctx) => isUsd ? ` $${ctx.parsed.x.toLocaleString()}` : ` ${ctx.parsed.x.toFixed(2)}`
                    }
                }
            },
            scales: {
                x: { grid: { color: 'rgba(255,255,255,0.05)' }, ticks: { color: 'rgba(255,255,255,0.5)' } },
                y: { grid: { display: false }, ticks: { color: 'rgba(255,255,255,0.6)', font: { size: 10 } } }
            }
        }
    });
}

function openValDetailPanel(item) {
    const overlay = document.getElementById('detail-overlay');
    const content = document.getElementById('detail-content');
    if (!overlay || !content) return;

    const est = item.val_estimated_eth;
    const prev = item.val_prev_crypto;
    const acqUsd = item.acq_price_usd;
    const isUsd = state.valCurrency === 'usd';
    const sym = _valCryptoSym(item);
    const fmt = (v) => _valFmt(v, item);
    const fmtCrypto = (v) => _valFmtCrypto(v, item);
    const fmtPlain = (v) => v ? `${v.toFixed(4)} ${sym}` : '-';

    let changeHtml = '';
    let changeLabel = 'vs Q3';
    if (isUsd && est && acqUsd) {
        // USD mode: gain/loss vs acquisition price
        const curUsd = est * _valCryptoPrice(item);
        const diff = curUsd - acqUsd;
        const pct = (diff / acqUsd) * 100;
        const cls = diff >= 0 ? 'val-gain' : 'val-loss';
        const sign = diff >= 0 ? '+' : '';
        changeLabel = 'vs Acq';
        changeHtml = `<span class="${cls}" style="font-size:1.2rem">${sign}$${Math.abs(Math.round(diff)).toLocaleString()} (${sign}${pct.toFixed(1)}%)</span>`;
    } else if (!isUsd && est && prev) {
        // Crypto mode: gain/loss vs previous valuation
        const diff = est - prev;
        const pct = (diff / prev) * 100;
        const cls = diff >= 0 ? 'val-gain' : 'val-loss';
        const sign = diff >= 0 ? '+' : '';
        changeHtml = `<span class="${cls}" style="font-size:1.2rem">${sign}${diff.toFixed(4)} ${sym} (${sign}${pct.toFixed(1)}%)</span>`;
    }

    const methodLabels = {
        'floor': 'Collection/Artwork Floor Price',
        'floor_x_trait': 'Floor Price x Trait Multiplier',
        'bid': 'Best Current Bid',
        'last_sale': 'Most Recent Sale',
        'last_sale_decayed': 'Last Sale (Decay-Adjusted)',
        'sale_floor_avg': 'Average of Recent Sale + Floor',
        'sale_bid_avg': 'Average of Recent Sale + Bid',
        'decayed_floor_avg': 'Average of Decayed Sale + Floor',
        'floor_manual_avg': 'Average of Floor + Previous Manual Valuation',
        'artist_cheapest_1of1': 'Cheapest Listed 1/1 by Same Artist',
        'artist_1of1_sale': 'Recent 1/1 Sale by Same Artist',
        'artist_sale_decayed': 'Artist 1/1 Sale (Decay-Adjusted)',
        'manual': 'Previous Manual Valuation (Q3 CSV)',
    };

    const estDisplay = est ? (isUsd ? _valFmtUsd(est, item) : `${est.toFixed(4)} ${sym}`) : 'Not valued';
    const estSub = est ? (isUsd ? `<div class="val-detail-sub">${fmtPlain(est)}</div>` : (item.val_estimated_usd ? `<div class="val-detail-usd">$${item.val_estimated_usd.toLocaleString()}</div>` : '')) : '';

    const explorerName = sym === 'XTZ' ? 'TzKT' : 'Etherscan';

    content.innerHTML = `
        <h2 class="detail-title">${escapeHTML(item.name || '')}</h2>
        <p class="detail-artist">${escapeHTML(item.artist || 'Unknown artist')}</p>

        <div class="val-detail-grid">
            <div class="val-detail-section">
                <h3>Estimated Value</h3>
                <div class="val-detail-big">${estDisplay}</div>
                ${estSub}
                ${changeHtml ? `<div class="val-detail-change">${changeLabel}: ${changeHtml}</div>` : ''}
                <p class="val-detail-method"><strong>Method:</strong> ${methodLabels[item.val_method] || item.val_method || 'N/A'}</p>
                ${item.val_trait_multiplier ? `<p class="val-detail-method"><strong>Trait Multiplier:</strong> ${item.val_trait_multiplier}x</p>` : ''}
                ${item.val_updated_at ? `<p class="val-detail-date">Valued: ${item.val_updated_at.split('T')[0]}${item.val_eth_price_usd ? ` @ ${sym} $${item.val_eth_price_usd.toLocaleString()}` : ''}</p>` : ''}
            </div>

            <div class="val-detail-section">
                <h3>Market Data</h3>
                <div class="val-detail-rows">
                    <p><strong>Floor:</strong> ${item.val_floor_eth ? fmtPlain(item.val_floor_eth) : '-'}</p>
                    <p><strong>Best Bid:</strong> ${item.val_best_bid_eth ? fmtPlain(item.val_best_bid_eth) : '-'}</p>
                    <p><strong>Last Sale:</strong> ${item.val_last_sale_eth ? fmtPlain(item.val_last_sale_eth) : '-'}${item.val_last_sale_date ? ' (' + item.val_last_sale_date.split('T')[0] + ')' : ''}${item.val_last_sale_tx ? ` <a href="${escapeHTML(item.val_last_sale_tx)}" target="_blank">${explorerName}</a>` : ''}</p>
                    ${item.val_artist_cheapest_listing_eth ? `<p><strong>Artist Cheapest 1/1:</strong> ${fmtPlain(item.val_artist_cheapest_listing_eth)}</p>` : ''}
                    ${item.val_edition_size ? `<p><strong>Edition Size:</strong> ${item.val_edition_size}</p>` : ''}
                </div>
            </div>

            <div class="val-detail-section">
                <h3>Acquisition</h3>
                <div class="val-detail-rows">
                    <p><strong>Acq #:</strong> ${item.acq_number || '-'}</p>
                    <p><strong>Price:</strong> ${item.acq_price_crypto || '-'}</p>
                    <p><strong>USD:</strong> ${acqUsd ? '$' + acqUsd.toLocaleString() : '-'}</p>
                    ${item.val_acq_eth_price_usd ? `<p><strong>${sym} at Acq:</strong> $${item.val_acq_eth_price_usd.toLocaleString()}</p>` : ''}
                </div>
            </div>

            <div class="val-detail-section">
                <h3>Previous Valuation (Q3 '25)</h3>
                <div class="val-detail-rows">
                    <p><strong>Crypto:</strong> ${prev ? prev.toFixed(4) + ' ' + sym : '-'}</p>
                    <p><strong>USD:</strong> ${item.val_prev_usd ? '$' + item.val_prev_usd.toLocaleString() : '-'}</p>
                    ${item.val_prev_eth_price_usd ? `<p><strong>${sym} Price (Q3):</strong> $${item.val_prev_eth_price_usd.toLocaleString()}</p>` : ''}
                    ${item.val_prev_snapshot_date ? `<p><strong>Snapshot:</strong> ${item.val_prev_snapshot_date}</p>` : ''}
                </div>
            </div>
        </div>

        <div class="val-detail-actions">
            <button class="btn-accent" id="btn-revaluate-item" data-id="${item.id}">Re-valuate This Item</button>
            <span id="revaluate-status"></span>
        </div>

        <div class="val-detail-meta">
            <p><strong>Edition Type:</strong> ${escapeHTML(item.edition_type || '?')} | <strong>Platform:</strong> ${escapeHTML(item.platform || '?')} | <strong>Contract:</strong> <code>${escapeHTML((item.contract_address || '').slice(0, 10))}...</code> | <strong>Token:</strong> ${escapeHTML(item.token_id || '?')}</p>
        </div>
    `;

    // Wire up re-valuate button
    const revalBtn = document.getElementById('btn-revaluate-item');
    const revalStatus = document.getElementById('revaluate-status');
    if (revalBtn) {
        revalBtn.addEventListener('click', async () => {
            revalBtn.disabled = true;
            revalStatus.innerHTML = '<span class="task-running">Running...</span>';
            try {
                const res = await fetch(`${API_BASE}/db/valuation/run-item/${item.id}`, { method: 'POST' });
                const data = await res.json();
                if (data.error) {
                    revalStatus.innerHTML = `<span class="task-error">${data.error}</span>`;
                } else {
                    const sym = (item.chain || 'ETH') === 'XTZ' ? 'XTZ' : 'ETH';
                    revalStatus.innerHTML = `<span class="task-done">${data.estimated ? data.estimated.toFixed(4) + ' ' + sym : 'N/A'} (${data.method || '?'})</span>`;
                    // Refresh the table
                    loadValuation();
                }
            } catch (e) {
                revalStatus.innerHTML = `<span class="task-error">${e.message}</span>`;
            }
            revalBtn.disabled = false;
        });
    }

    overlay.style.display = 'flex';
}

function renderValSidebarStats(summary) {
    const el = elements.valSidebarStats;
    if (!el) return;

    let typeHtml = '';
    for (const [type, data] of Object.entries(summary.by_type || {})) {
        typeHtml += `<p>${type}: <strong>${data.count}</strong> items, ${data.total_eth.toFixed(2)} ETH</p>`;
    }

    let methodHtml = '';
    for (const [method, count] of Object.entries(summary.by_method || {})) {
        methodHtml += `<span class="method-stat">${method}: ${count}</span> `;
    }

    el.innerHTML = `
        <div class="val-sidebar-section">
            <p class="summary-label">By Edition Type</p>
            ${typeHtml}
        </div>
        <div class="val-sidebar-section">
            <p class="summary-label">By Method</p>
            <div class="method-stats">${methodHtml}</div>
        </div>
    `;
}

// ---------------------------------------------------------------------------
// Valuation Data Management
// ---------------------------------------------------------------------------

function _initValDataMgmt() {
    const statusEl = document.getElementById('val-task-status');
    if (!statusEl) return;

    const getOpts = () => {
        const dryRun = document.getElementById('val-opt-dry-run')?.checked || false;
        const limitInput = document.getElementById('val-opt-limit')?.value;
        const limit = limitInput ? parseInt(limitInput) : null;
        let qs = '';
        if (dryRun) qs += '&dry_run=true';
        if (limit) qs += `&limit=${limit}`;
        return qs ? '?' + qs.slice(1) : '';
    };

    const disableAll = (disabled) => {
        document.querySelectorAll('#val-data-mgmt .btn-val-action').forEach(b => b.disabled = disabled);
    };

    const pollTask = (taskId, label) => {
        statusEl.innerHTML = `<span class="task-running">Running ${label}...</span>`;
        disableAll(true);

        const interval = setInterval(async () => {
            try {
                const res = await fetch(`${API_BASE}/db/valuation/task/${taskId}`);
                if (res.status === 404) {
                    clearInterval(interval);
                    disableAll(false);
                    statusEl.innerHTML = '<span class="task-error">Task lost (server restarted?). Try again.</span>';
                    return;
                }
                const data = await res.json();

                if (data.status === 'completed') {
                    clearInterval(interval);
                    disableAll(false);
                    const r = data.result || {};
                    let detail = '';
                    if (r.valued !== undefined) {
                        detail = `Valued: ${r.valued}, Skipped: ${r.skipped || 0}, Failed: ${r.failed || 0}`;
                    } else if (r.eth && r.xtz) {
                        detail = `ETH: ${r.eth.valued} valued | XTZ: ${r.xtz.valued} valued`;
                    }
                    statusEl.innerHTML = `<span class="task-done">${label} complete.</span>${detail ? `<br>${detail}` : ''}`;
                    // Refresh valuation view
                    loadValuation();
                } else if (data.status === 'failed') {
                    clearInterval(interval);
                    disableAll(false);
                    statusEl.innerHTML = `<span class="task-error">${label} failed: ${data.error}</span>`;
                }
            } catch (e) {
                clearInterval(interval);
                disableAll(false);
                statusEl.innerHTML = `<span class="task-error">Poll error: ${e.message}</span>`;
            }
        }, 3000);
    };

    // Valuate ETH
    document.getElementById('btn-val-eth')?.addEventListener('click', async () => {
        try {
            const res = await fetch(`${API_BASE}/db/valuation/run-eth${getOpts()}`, { method: 'POST' });
            const data = await res.json();
            if (data.error) { statusEl.innerHTML = `<span class="task-error">${data.error}</span>`; return; }
            pollTask(data.task_id, 'ETH Valuation');
        } catch (e) {
            statusEl.innerHTML = `<span class="task-error">Error: ${e.message}</span>`;
        }
    });

    // Valuate XTZ
    document.getElementById('btn-val-xtz')?.addEventListener('click', async () => {
        try {
            const res = await fetch(`${API_BASE}/db/valuation/run-xtz${getOpts()}`, { method: 'POST' });
            const data = await res.json();
            if (data.error) { statusEl.innerHTML = `<span class="task-error">${data.error}</span>`; return; }
            pollTask(data.task_id, 'XTZ Valuation');
        } catch (e) {
            statusEl.innerHTML = `<span class="task-error">Error: ${e.message}</span>`;
        }
    });

    // Valuate Both
    document.getElementById('btn-val-both')?.addEventListener('click', async () => {
        try {
            const res = await fetch(`${API_BASE}/db/valuation/run-both${getOpts()}`, { method: 'POST' });
            const data = await res.json();
            if (data.error) { statusEl.innerHTML = `<span class="task-error">${data.error}</span>`; return; }
            pollTask(data.task_id, 'Full Valuation (ETH + XTZ)');
        } catch (e) {
            statusEl.innerHTML = `<span class="task-error">Error: ${e.message}</span>`;
        }
    });

    // Export CSV
    document.getElementById('btn-val-export')?.addEventListener('click', () => {
        statusEl.innerHTML = 'Downloading snapshot...';
        window.location.href = `${API_BASE}/db/valuation/export`;
        setTimeout(() => { statusEl.innerHTML = '<span class="task-done">Snapshot exported.</span>'; }, 1500);
    });

    // Import Q3 Baseline
    document.getElementById('btn-val-import-baseline')?.addEventListener('click', async () => {
        const dryRun = document.getElementById('val-opt-dry-run')?.checked || false;
        statusEl.innerHTML = `Importing Q3 baseline${dryRun ? ' (dry run)' : ''}...`;
        try {
            const res = await fetch(`${API_BASE}/db/valuation/import-baseline?dry_run=${dryRun}`, { method: 'POST' });
            const data = await res.json();
            if (data.error) {
                statusEl.innerHTML = `<span class="task-error">Error: ${data.error}</span>`;
            } else {
                statusEl.innerHTML = `<span class="task-done">Q3 baseline imported${dryRun ? ' (dry run)' : ''}.</span>`;
                loadValuation();
            }
        } catch (e) {
            statusEl.innerHTML = `<span class="task-error">Error: ${e.message}</span>`;
        }
    });
}

// Initialize on load
document.addEventListener('DOMContentLoaded', init);

// Global functions exposed for inline event handlers (onclick="...") in
// dynamically-rendered markup. Keep this list in sync with actual
// function definitions — stale entries throw ReferenceError on load.
window.removeDbWallet = removeDbWallet;
window.toggleWalletClass = toggleWalletClass;
window.copyWalletAddr = copyWalletAddr;
window.openModal = openModal;
window.toggleSelect = toggleSelect;
window.toggleHide = toggleHide;
window.pairCandidate = pairCandidate;
