/**
 * Backup Tester — walk through NFT backups, preview & flag them.
 * Three-tab view: Artwork | Metadata | Backup Contents
 */

const API = `${window.location.origin}/api/db`;

const state = {
    queue: [],
    currentIndex: -1,
    currentItem: null,
    skipReviewed: false,
    stats: { total: 0, reviewed: 0, ok: 0, needs_review: 0, broken: 0 },
    activeTab: 'artwork',
    splitView: true,
};

// Cache review status as we visit items so skip-reviewed works
const reviewedCache = {};

// ── DOM refs ─────────────────────────────────────────────────────

const $id = (id) => document.getElementById(id);

const dom = {
    progressText: $id('progress-text'),
    progressFill: $id('progress-fill'),
    filterMedium: $id('filter-medium'),
    filterPlatform: $id('filter-platform'),
    filterStatus: $id('filter-status'),
    filterTokenUri: $id('filter-token-uri'),
    filterMedia: $id('filter-media'),
    btnApply: $id('btn-apply-filters'),
    statTotal: $id('stat-total'),
    statReviewed: $id('stat-reviewed'),
    statOk: $id('stat-ok'),
    statNeedsReview: $id('stat-needs-review'),
    statBroken: $id('stat-broken'),
    infoIndex: $id('info-index'),
    infoTotal: $id('info-total'),
    infoName: $id('info-name'),
    infoArtist: $id('info-artist'),
    infoPlatform: $id('info-platform'),
    infoMedium: $id('info-medium'),
    infoExt: $id('info-ext'),
    infoStatus: $id('info-status'),
    previewArea: $id('preview-area'),
    thumbnailArea: $id('thumbnail-area'),
    metadataArea: $id('metadata-area'),
    folderFileList: $id('folder-file-list'),
    btnPrev: $id('btn-prev'),
    btnNext: $id('btn-next'),
    btnOk: $id('btn-ok'),
    btnReview: $id('btn-review'),
    btnBroken: $id('btn-broken'),
    btnNote: $id('btn-note'),
    btnIpfsIssue: $id('btn-ipfs-issue'),
    btnRefetch: $id('btn-refetch'),
    refetchLog: $id('refetch-log'),
    skipReviewed: $id('skip-reviewed'),
    noteModal: $id('note-modal'),
    noteText: $id('note-text'),
    btnSaveNote: $id('btn-save-note'),
    btnCancelNote: $id('btn-cancel-note'),
    ipfsIssueModal: $id('ipfs-issue-modal'),
    btnSaveIpfsIssue: $id('btn-save-ipfs-issue'),
    btnCancelIpfsIssue: $id('btn-cancel-ipfs-issue'),
    infoIpfsIssue: $id('info-ipfs-issue'),
    refetchModal: $id('refetch-modal'),
    refetchModalTitle: $id('refetch-modal-title'),
    refetchModalBody: $id('refetch-modal-body'),
    refetchModalUri: $id('refetch-modal-uri'),
    btnRefetchConfirm: $id('btn-refetch-confirm'),
    btnRefetchCancel: $id('btn-refetch-cancel'),
    searchInput: $id('search-input'),
    searchResults: $id('search-results'),
    btnFetchAll: $id('btn-fetch-all'),
    fetchWorkers: $id('fetch-workers'),
    btnOpenBatch: $id('btn-open-batch'),
    batchModalOverlay: $id('batch-modal-overlay'),
    btnBatchModalClose: $id('btn-batch-modal-close'),
    btnBatchModalCancel: $id('btn-batch-modal-cancel'),
    btnBatchModalStart: $id('btn-batch-modal-start'),
    batchWorkers: $id('batch-workers'),
    batchSkipExisting: $id('batch-skip-existing'),
    batchForceRefetch: $id('batch-force-refetch'),
    batchModalEstimate: $id('batch-modal-estimate'),
    batchLiveOverlay: $id('batch-live-overlay'),
    batchLiveElapsed: $id('batch-live-elapsed'),
    batchLiveWorkers: $id('batch-live-workers'),
    batchLiveCounter: $id('batch-live-counter'),
    batchLiveOk: $id('batch-live-ok'),
    batchLiveFailed: $id('batch-live-failed'),
    batchLiveRunning: $id('batch-live-running'),
    batchLiveActive: $id('batch-live-active'),
    batchLiveRecent: $id('batch-live-recent'),
    batchLiveFailures: $id('batch-live-failures'),
    batchLiveFailuresSection: $id('batch-live-failures-section'),
    batchLiveTitle: $id('batch-live-title'),
    btnBatchLiveClose: $id('btn-batch-live-close'),
    btnBatchLiveMinimize: $id('btn-batch-live-minimize'),
    btnBatchLiveDone: $id('btn-batch-live-done'),
    batchMiniIndicator: $id('batch-mini-indicator'),
    batchMiniText: $id('batch-mini-text'),
    btnBatchMiniExpand: $id('btn-batch-mini-expand'),
    infoMediumSelect: $id('info-medium-select'),
    batchDashboard: $id('batch-dashboard'),
    batchProgressFill: $id('batch-progress-fill'),
    batchStats: $id('batch-stats'),
    batchLog: $id('batch-log'),
    btnBatchClose: $id('btn-batch-close'),
    errorConsole: $id('console-body'),
    errorCount: $id('error-count'),
    btnCopyErrors: $id('btn-copy-errors'),
    btnClearErrors: $id('btn-clear-errors'),
    btnToggleConsole: $id('btn-toggle-console'),
};

// ── API helpers ──────────────────────────────────────────────────

async function fetchQueue() {
    const params = new URLSearchParams();
    const medium = dom.filterMedium.value;
    const platform = dom.filterPlatform.value;
    const reviewStatus = dom.filterStatus.value;
    const tokenUri = dom.filterTokenUri.value;
    const media = dom.filterMedia?.value || '';
    if (medium) params.set('medium', medium);
    if (platform) params.set('platform', platform);
    if (reviewStatus) params.set('review_status', reviewStatus);
    if (tokenUri) params.set('token_uri', tokenUri);
    if (media) params.set('media', media);

    const resp = await fetch(`${API}/tester/queue?${params}`);
    return resp.json();
}

async function fetchItem(id) {
    const resp = await fetch(`${API}/tester/item/${id}`);
    return resp.json();
}

async function putReview(id, status, note) {
    const resp = await fetch(`${API}/tester/review/${id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ status, note }),
    });
    return resp.json();
}

async function fetchPlatforms() {
    const resp = await fetch(`${API}/platforms`);
    return resp.json();
}

async function fetchMetadata(id) {
    const resp = await fetch(`${API}/tester/metadata/${id}`);
    if (!resp.ok) return null;
    return resp.json();
}

async function fetchFolderContents(id) {
    const resp = await fetch(`${API}/tester/folder/${id}?_=${Date.now()}`);
    if (!resp.ok) return null;
    return resp.json();
}

// ── View mode (tabs vs split) ────────────────────────────────────

function switchTab(tabName) {
    if (state.splitView) {
        // In split view, toggle individual tabs on/off
        const tabBtn = document.querySelector(`.tester-tab[data-tab="${tabName}"]`);
        const panel = $id(`tab-${tabName}`);
        const isActive = tabBtn.classList.contains('active');

        // Don't allow deactivating the last active tab
        const activeCount = document.querySelectorAll('.tester-tab.active').length;
        if (isActive && activeCount <= 1) return;

        tabBtn.classList.toggle('active', !isActive);
        panel.classList.toggle('active', !isActive);
        return;
    }

    // Tab view — single tab active
    state.activeTab = tabName;
    document.querySelectorAll('.tester-tab').forEach((btn) => {
        btn.classList.toggle('active', btn.dataset.tab === tabName);
    });
    document.querySelectorAll('.tester-tab-panel').forEach((panel) => {
        panel.classList.toggle('active', panel.id === `tab-${tabName}`);
    });
}

function toggleSplitView() {
    state.splitView = !state.splitView;
    const panels = document.querySelector('.tester-tab-panels');
    const btn = $id('btn-view-toggle');

    panels.classList.toggle('split-view', state.splitView);
    btn.classList.toggle('active', state.splitView);
    btn.textContent = state.splitView ? 'Tab View' : 'Split View';

    if (state.splitView) {
        // Activate all tabs by default when entering split view
        document.querySelectorAll('.tester-tab').forEach((t) => t.classList.add('active'));
        document.querySelectorAll('.tester-tab-panel').forEach((p) => p.classList.add('active'));
    } else {
        // Restore single tab selection
        switchTab(state.activeTab || 'artwork');
    }
}

// ── Core logic ───────────────────────────────────────────────────

async function loadQueue(targetId = null) {
    try {
        const data = await fetchQueue();
        state.queue = data.ids || [];
        state.stats = {
            total: data.total,
            reviewed: data.reviewed,
            ok: data.ok,
            needs_review: data.needs_review,
            broken: data.broken,
        };
        updateStats();
        updateProgress();

        // If the caller passed an explicit target (deep link from Collection
        // view), prefer loading that specific item — even if it isn't in
        // the filtered queue. Otherwise fall back to the first queue item
        // or the empty-state message.
        if (targetId) {
            await loadItemById(targetId);
        } else if (state.queue.length > 0) {
            loadItem(0);
        } else {
            state.currentIndex = -1;
            state.currentItem = null;
            clearAllPanels();
            dom.previewArea.innerHTML = '<div class="tester-empty">No items match the current filters</div>';
            updateInfoBar(null);
        }
    } catch (err) {
        console.error('Failed to load queue:', err);
    }
}

async function loadItem(index) {
    if (index < 0 || index >= state.queue.length) return;
    const id = state.queue[index];
    return loadItemById(id, index);
}

// Load a specific item by id. Used for deep-links from the Collection view
// (#item-<id>) — the target may not be in the filtered queue, so we still
// render the panels but set currentIndex to -1 so Prev/Next fall back to
// the first real queue item.
async function loadItemById(id, indexInQueue) {
    if (typeof indexInQueue !== 'number') {
        indexInQueue = state.queue.indexOf(id);
    }
    state.currentIndex = indexInQueue;

    try {
        const item = await fetchItem(id);
        state.currentItem = item;
        if (item.backup_review_status) reviewedCache[id] = true;
        else delete reviewedCache[id];
        updateInfoBar(item);
        updateFlagButtons(item);

        // Load all panels in parallel
        renderPreview(item);
        renderThumbnail(item);
        renderMetadata(item);
        renderFolderContents(item);
        renderPatches(item);
    } catch (err) {
        console.error('Failed to load item:', err);
    }
}

async function navigate(direction) {
    if (state.queue.length === 0) return;

    let next = state.currentIndex + direction;

    if (state.skipReviewed) {
        while (next >= 0 && next < state.queue.length) {
            if (!reviewedCache[state.queue[next]]) break;
            next += direction;
        }
    }

    if (next < 0) next = 0;
    if (next >= state.queue.length) next = state.queue.length - 1;

    if (next !== state.currentIndex) {
        loadItem(next);
    }
}

function clearAllPanels() {
    dom.previewArea.innerHTML = '';
    dom.thumbnailArea.innerHTML = '<div class="tester-empty">--</div>';
    dom.metadataArea.innerHTML = '<div class="tester-empty">--</div>';
    dom.folderFileList.innerHTML = '<span class="folder-empty">--</span>';
    const patchesArea = document.getElementById('patches-area');
    if (patchesArea) patchesArea.innerHTML = '<div class="patches-empty">--</div>';
    const badge = document.getElementById('patches-badge');
    if (badge) badge.style.display = 'none';
}

// ── Artwork tab ──────────────────────────────────────────────────

function destroyIframe() {
    // Force WebGL context loss before removing iframe to free GPU resources
    const iframe = dom.previewArea.querySelector('iframe');
    if (iframe) {
        try {
            const win = iframe.contentWindow;
            if (win) {
                // Find and lose all WebGL contexts
                const canvases = win.document.querySelectorAll('canvas');
                canvases.forEach((c) => {
                    const gl = c.getContext('webgl') || c.getContext('webgl2');
                    if (gl && gl.getExtension) {
                        const ext = gl.getExtension('WEBGL_lose_context');
                        if (ext) ext.loseContext();
                    }
                });
            }
        } catch (e) {
            // Cross-origin or already destroyed
        }
        iframe.src = 'about:blank';
    }
    dom.previewArea.innerHTML = '';
}

function renderPreview(item) {
    destroyIframe();
    dom.previewArea.className = 'tester-preview';
    clearConsole();

    if (!item || !item.backup_url) {
        dom.previewArea.innerHTML = '<div class="tester-empty">No backup media available</div>';
        return;
    }

    const ext = (item.backup_media_ext || '').toLowerCase();

    const medium = (item.medium || '').toLowerCase();
    const isSoftwareSvg = ext === '.svg' && medium === 'software';

    if (ext === '.html' || isSoftwareSvg) {
        const iframe = document.createElement('iframe');
        // Append testerConsole=1 so the /backups/ route injects the
        // console-capture shim before any artwork <script> runs. Closes
        // the race where attachIframeListeners misses early errors.
        const url = new URL(item.backup_url, window.location.origin);
        url.searchParams.set('testerConsole', '1');
        iframe.src = url.toString();
        // No sandbox — local backup files, not untrusted content
        iframe.allow = 'autoplay; microphone; camera; web-share';
        attachIframeListeners(iframe);
        dom.previewArea.appendChild(iframe);
    } else if (['.png', '.jpg', '.jpeg', '.gif', '.svg', '.webp'].includes(ext)) {
        const img = document.createElement('img');
        img.src = item.backup_url;
        img.alt = item.name || 'Artwork';
        img.onerror = () => {
            dom.previewArea.innerHTML = '<div class="tester-empty">Image failed to load</div>';
        };
        dom.previewArea.appendChild(img);
    } else if (['.mp4', '.mov', '.webm'].includes(ext)) {
        const video = document.createElement('video');
        video.src = item.backup_url;
        video.controls = true;
        video.autoplay = true;
        video.loop = true;
        video.muted = true;
        video.onerror = () => {
            dom.previewArea.innerHTML = '<div class="tester-empty">Video failed to load</div>';
        };
        dom.previewArea.appendChild(video);
    } else {
        const msg = document.createElement('div');
        msg.className = 'tester-empty';
        msg.textContent = `Unknown media type: ${ext}`;
        dom.previewArea.appendChild(msg);
    }
}

// ── Thumbnail tab ────────────────────────────────────────────────

async function renderThumbnail(item) {
    dom.thumbnailArea.innerHTML = '<div class="tester-empty">Loading...</div>';

    if (!item || !item.backup_folder || !item.id) {
        dom.thumbnailArea.innerHTML = '<div class="tester-empty">No backup folder</div>';
        return;
    }

    // Use the folder contents API to find the actual thumbnail file
    try {
        const resp = await fetch(`${API}/tester/folder/${item.id}`);
        if (!resp.ok) {
            dom.thumbnailArea.innerHTML = '<div class="tester-empty">No thumbnail available</div>';
            return;
        }
        const data = await resp.json();
        const files = (data.files || []).map(f => f.name);

        // Look for thumbnail files — prefer newest/largest (avoid misnamed files from old imports)
        const thumbFiles = files.filter(f => f.startsWith('thumbnail.'));
        // Prefer svg > gif > jpg > png > webp (svg/gif often the real thumbnail for generative pieces)
        const extOrder = ['.svg', '.gif', '.jpg', '.jpeg', '.png', '.webp'];
        thumbFiles.sort((a, b) => {
            const extA = '.' + a.split('.').pop().toLowerCase();
            const extB = '.' + b.split('.').pop().toLowerCase();
            return extOrder.indexOf(extA) - extOrder.indexOf(extB);
        });
        const thumbFile = thumbFiles[0] || null;
        const artworkImg = files.find(f => /^artwork\.(png|jpg|jpeg|gif|svg|webp)$/i.test(f));
        const target = thumbFile || artworkImg;

        if (!target) {
            // No thumbnail file on disk — check metadata for inline data URI
            try {
                const metaResp = await fetch(`${API}/tester/metadata/${item.id}`);
                if (metaResp.ok) {
                    const meta = await metaResp.json();
                    const bm = meta.backup_metadata || {};
                    const dataImg = bm.image || bm.displayUri || bm.thumbnailUri || '';
                    if (dataImg.startsWith('data:image/')) {
                        dom.thumbnailArea.innerHTML = '';
                        const img = document.createElement('img');
                        img.src = dataImg;
                        img.alt = item.name || 'Thumbnail';
                        img.onerror = () => {
                            dom.thumbnailArea.innerHTML = '<div class="tester-empty">Failed to render data URI thumbnail</div>';
                        };
                        dom.thumbnailArea.appendChild(img);
                        return;
                    }
                }
            } catch (_) {}
            dom.thumbnailArea.innerHTML = '<div class="tester-empty">No thumbnail available</div>';
            return;
        }

        dom.thumbnailArea.innerHTML = '';
        const thumbUrl = `/backups/${item.backup_folder}/${target}?_=${Date.now()}`;

        if (target.endsWith('.svg')) {
            // SVGs with JS need <object> to execute animations
            const obj = document.createElement('object');
            obj.data = thumbUrl;
            obj.type = 'image/svg+xml';
            obj.style.maxWidth = '100%';
            obj.style.maxHeight = '100%';
            obj.onerror = () => {
                dom.thumbnailArea.innerHTML = '<div class="tester-empty">Failed to load thumbnail</div>';
            };
            dom.thumbnailArea.appendChild(obj);
        } else {
            const img = document.createElement('img');
            img.src = thumbUrl;
            img.alt = item.name || 'Thumbnail';
            img.onerror = () => {
                dom.thumbnailArea.innerHTML = '<div class="tester-empty">Failed to load thumbnail</div>';
            };
            dom.thumbnailArea.appendChild(img);
        }
    } catch (err) {
        dom.thumbnailArea.innerHTML = '<div class="tester-empty">Error loading thumbnail</div>';
    }
}

// ── Metadata tab ─────────────────────────────────────────────────

function resolveUriForLink(uri, context = null) {
    // Strip surrounding quotes from JSON-escaped string
    const clean = uri.replace(/^"|"$/g, '');
    if (clean.startsWith('ipfs://')) {
        return 'https://ipfs.io/ipfs/' + clean.slice(7);
    }
    if (clean.startsWith('ar://')) {
        return 'https://arweave.net/' + clean.slice(5);
    }
    if (clean.startsWith('http://') || clean.startsWith('https://')) {
        return clean;
    }
    if (clean.startsWith('onchfs://')) {
        return 'https://onchfs.fxhash2.xyz/' + clean.slice(9);
    }
    if (clean.startsWith('tezos-storage:')) {
        // Resolve via TzKT explorer using contract context if available
        if (context && context.contract) {
            if (context.tokenId !== undefined && context.tokenId !== '' && context.tokenId !== null) {
                return `https://tzkt.io/${context.contract}/tokens/${context.tokenId}/metadata`;
            }
            return `https://tzkt.io/${context.contract}/storage`;
        }
        return null;
    }
    return null;
}

function syntaxHighlight(json) {
    const str = JSON.stringify(json, null, 2);
    return str.replace(
        /("(\\u[a-zA-Z0-9]{4}|\\[^u]|[^\\"])*"(\s*:)?|\b(true|false|null)\b|-?\d+(?:\.\d*)?(?:[eE][+\-]?\d+)?)/g,
        (match) => {
            let cls = 'json-number';
            if (/^"/.test(match)) {
                if (/:$/.test(match)) {
                    cls = 'json-key';
                } else {
                    cls = 'json-string';
                    // Check if it's a URL and make it clickable
                    const inner = match.slice(1, -1);
                    if (/^(ipfs|ar|onchfs|https?):\/\//.test(inner) || inner.startsWith('tezos-storage:')) {
                        const resolved = resolveUriForLink(inner);
                        if (resolved) {
                            return `<span class="${cls}">"<a href="${resolved}" target="_blank" rel="noopener" class="meta-link">${inner}</a>"</span>`;
                        }
                    }
                }
            } else if (/true|false/.test(match)) {
                cls = 'json-bool';
            } else if (/null/.test(match)) {
                cls = 'json-null';
            }
            return `<span class="${cls}">${match}</span>`;
        }
    );
}

function isUrl(str) {
    return typeof str === 'string' && /^https?:\/\//.test(str);
}

function isResolvableUri(str) {
    if (typeof str !== 'string') return false;
    return /^(https?|ipfs|ar|onchfs):\/\//.test(str) || str.startsWith('tezos-storage:');
}

function renderMetaField(key, value, context = null) {
    const row = document.createElement('div');
    row.className = 'meta-field';

    const keySpan = document.createElement('span');
    keySpan.className = 'meta-field-key';
    keySpan.textContent = key;

    const valSpan = document.createElement('span');
    valSpan.className = 'meta-field-value';

    if (isResolvableUri(value)) {
        const href = isUrl(value) ? value : resolveUriForLink(value, context);
        if (href) {
            const a = document.createElement('a');
            a.href = href;
            a.target = '_blank';
            a.rel = 'noopener';
            a.textContent = value;
            a.className = 'meta-link';
            valSpan.appendChild(a);
        } else {
            // Unresolvable (e.g. tezos-storage: without context) — render as plain text
            valSpan.textContent = String(value);
        }
    } else if (value === null || value === undefined) {
        valSpan.textContent = '—';
        valSpan.style.opacity = '0.4';
    } else {
        valSpan.textContent = String(value);
    }

    row.appendChild(keySpan);
    row.appendChild(valSpan);
    return row;
}

async function renderMetadata(item) {
    dom.metadataArea.innerHTML = '<div class="tester-empty">Loading...</div>';
    if (!item || !item.id) {
        dom.metadataArea.innerHTML = '<div class="tester-empty">--</div>';
        return;
    }

    try {
        const data = await fetchMetadata(item.id);
        if (!data) {
            dom.metadataArea.innerHTML = '<div class="tester-empty">No metadata available</div>';
            return;
        }
        dom.metadataArea.innerHTML = '';

        // Section 1: On-chain references (from token_uri.json SoT)
        const onchainUrls = data.onchain_urls || {};
        const hasOnChain = data.token_uri_raw || Object.keys(onchainUrls).length > 0;
        const uriContext = {
            contract: data.contract_address || '',
            tokenId: data.token_id || '',
            chain: data.chain || ''
        };
        if (hasOnChain) {
            const section = document.createElement('div');
            section.className = 'meta-section';
            const title = document.createElement('div');
            title.className = 'meta-section-title';
            title.textContent = 'On-Chain References';
            section.appendChild(title);
            if (data.token_uri_raw) {
                section.appendChild(renderMetaField('token_uri', data.token_uri_raw, uriContext));
            }
            for (const [key, val] of Object.entries(onchainUrls)) {
                section.appendChild(renderMetaField(key, val, uriContext));
            }
            dom.metadataArea.appendChild(section);
        }

        // Section 2: Token URI metadata (on-chain source of truth)
        if (data.token_uri_metadata) {
            const section = document.createElement('div');
            section.className = 'meta-section';
            const title = document.createElement('div');
            title.className = 'meta-section-title';
            title.textContent = 'Token URI (On-Chain SoT)';
            section.appendChild(title);

            const pre = document.createElement('pre');
            pre.className = 'meta-json';
            pre.innerHTML = syntaxHighlight(data.token_uri_metadata);
            section.appendChild(pre);
            dom.metadataArea.appendChild(section);
        }

        // Section 3: Backup metadata.json (pretty-printed)
        if (data.backup_metadata) {
            const section = document.createElement('div');
            section.className = 'meta-section';
            const title = document.createElement('div');
            title.className = 'meta-section-title';
            title.textContent = 'Backup metadata.json';
            section.appendChild(title);

            const pre = document.createElement('pre');
            pre.className = 'meta-json';
            pre.innerHTML = syntaxHighlight(data.backup_metadata);
            section.appendChild(pre);
            dom.metadataArea.appendChild(section);
        }

        if (!hasOnChain && !data.token_uri_metadata && !data.backup_metadata) {
            dom.metadataArea.innerHTML = '<div class="tester-empty">No metadata available</div>';
        }
    } catch (err) {
        console.error('Failed to load metadata:', err);
        dom.metadataArea.innerHTML = '<div class="tester-empty">Error loading metadata</div>';
    }
}

// ── Backup contents tab ──────────────────────────────────────────

function formatSize(bytes) {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

async function renderFolderContents(item) {
    dom.folderFileList.innerHTML = '<span class="folder-empty">Loading...</span>';
    if (!item || !item.id) {
        dom.folderFileList.innerHTML = '<span class="folder-empty">--</span>';
        return;
    }

    try {
        const data = await fetchFolderContents(item.id);
        if (!data) {
            dom.folderFileList.innerHTML = '<span class="folder-empty">Folder not found</span>';
            return;
        }
        dom.folderFileList.innerHTML = '';

        if (!data.files || data.files.length === 0) {
            dom.folderFileList.innerHTML = '<span class="folder-empty">Empty folder</span>';
            return;
        }

        // ClubNFT source alert
        if (item.backup_source) {
            const alert = document.createElement('div');
            alert.className = 'folder-clubnft-alert';
            alert.textContent = 'ClubNFT backup — original data may be stale or misformatted';
            dom.folderFileList.appendChild(alert);
        }

        // Folder name header (clickable to open in explorer)
        const header = document.createElement('div');
        header.className = 'folder-header';
        const folderLink = document.createElement('a');
        folderLink.href = '#';
        folderLink.className = 'folder-open-link';
        folderLink.textContent = data.folder;
        folderLink.title = 'Open folder in explorer';
        folderLink.addEventListener('click', async (e) => {
            e.preventDefault();
            await fetch(`${API}/collection/${item.id}/open-folder`, { method: 'POST' });
        });
        header.appendChild(folderLink);
        dom.folderFileList.appendChild(header);

        // Total size
        const totalSize = data.files.reduce((sum, f) => sum + f.size, 0);
        const summary = document.createElement('div');
        summary.className = 'folder-summary';
        summary.textContent = `${data.files.length} files — ${formatSize(totalSize)}`;
        dom.folderFileList.appendChild(summary);

        const artworkName = 'artwork' + (item.backup_media_ext || '');
        data.files.forEach((f) => {
            const row = document.createElement('div');
            row.className = 'folder-file';

            const nameSpan = document.createElement('a');
            nameSpan.className = 'folder-file-name';
            nameSpan.href = `/backups/${item.backup_folder}/${f.name}`;
            nameSpan.target = '_blank';
            nameSpan.rel = 'noopener';
            if (f.name === artworkName || f.name === 'artwork.html') {
                nameSpan.classList.add('is-artwork');
            }
            nameSpan.textContent = f.name;

            const sizeSpan = document.createElement('span');
            sizeSpan.className = 'folder-file-size';
            sizeSpan.textContent = formatSize(f.size);

            row.appendChild(nameSpan);
            row.appendChild(sizeSpan);
            dom.folderFileList.appendChild(row);
        });
    } catch (err) {
        console.error('Failed to load folder contents:', err);
        dom.folderFileList.innerHTML = '<span class="folder-empty">Error loading</span>';
    }
}

// ── Patches tab ──────────────────────────────────────────────────
//
// Reads the backup's BACKUP_NOTE.md (the audit record every patch
// writes to via record_patch). Parses the markdown into sections
// (one per patch application, headed by `^## `) and renders each
// with a collapsible unified-diff view. Diff lines get + / - /
// hunk-header color coding so collectors can scan the exact bytes
// we changed without leaving the Tester.

async function renderPatches(item) {
    const area = document.getElementById('patches-area');
    const badge = document.getElementById('patches-badge');
    if (!area) return;
    if (!item || !item.id) {
        area.innerHTML = '<div class="patches-empty">--</div>';
        if (badge) badge.style.display = 'none';
        return;
    }
    area.innerHTML = '<div class="patches-empty">Loading...</div>';

    // Fetch both the patch log (BACKUP_NOTE.md) and the re-pin manifest
    // in parallel. Either can be missing without blocking the other from
    // rendering — patches are only written when we mutate files, while
    // the manifest exists whenever we've downloaded anything.
    const [noteResp, manifestResp] = await Promise.allSettled([
        fetch(`${API}/tester/backup-note/${item.id}?_=${Date.now()}`),
        fetch(`${API}/tester/ipfs-manifest/${item.id}?_=${Date.now()}`),
    ]);

    const note = noteResp.status === 'fulfilled' && noteResp.value.ok
        ? await noteResp.value.json().catch(() => null)
        : null;
    const manifest = manifestResp.status === 'fulfilled' && manifestResp.value.ok
        ? await manifestResp.value.json().catch(() => null)
        : null;

    area.innerHTML = '';

    // Section 1: patches (diff log). Empty state if nothing has been patched.
    const patchesSection = document.createElement('div');
    patchesSection.className = 'patches-section';
    const patchesHeader = document.createElement('h3');
    patchesHeader.className = 'patches-section-header';
    patchesHeader.textContent = 'Patches applied';
    patchesSection.appendChild(patchesHeader);

    if (note && note.exists && note.content) {
        renderPatchesMarkdown(patchesSection, note.content);
    } else {
        const empty = document.createElement('div');
        empty.className = 'patches-empty';
        empty.textContent = 'No patches applied to this backup.';
        patchesSection.appendChild(empty);
    }
    area.appendChild(patchesSection);

    // Section 2: re-pin manifest. Verifies that downloaded files still
    // match their on-chain CIDs, and explains the folder-CID limitation.
    const repinSection = document.createElement('div');
    repinSection.className = 'patches-section';
    const repinHeader = document.createElement('h3');
    repinHeader.className = 'patches-section-header';
    repinHeader.textContent = 'Re-pin manifest';
    repinSection.appendChild(repinHeader);
    renderRepinManifest(repinSection, manifest && manifest.exists ? manifest.manifest : null);
    area.appendChild(repinSection);

    // Badge counts patches (## sections), not manifest entries.
    const count = note && note.exists && note.content
        ? (note.content.match(/^## /gm) || []).length
        : 0;
    if (badge) {
        if (count > 0) { badge.textContent = count; badge.style.display = ''; }
        else { badge.style.display = 'none'; }
    }
}

function renderRepinManifest(container, manifest) {
    if (!manifest || !manifest.files || manifest.files.length === 0) {
        const empty = document.createElement('div');
        empty.className = 'patches-empty';
        empty.textContent = 'No downloaded files recorded yet.';
        container.appendChild(empty);
        return;
    }

    // Short accessible explanation — mirrors the README section and the
    // MANIFEST_NOTE written to disk. Folder-style limitation called out
    // up front so collectors don't mis-read "pinnable" as "this folder
    // reproduces the on-chain directory CID."
    const explain = document.createElement('div');
    explain.className = 'repin-explain';
    explain.innerHTML =
        '<strong>What this tab verifies:</strong> each file below was downloaded from the ' +
        'source listed. Files with a green ✓ badge came from IPFS — you can re-pin the ' +
        'pristine copy locally (<code>ipfs add --only-hash --cid-version=0 &lt;path&gt;</code>) ' +
        'and the resulting CID will match.' +
        '<br><br>' +
        '<strong>About folder-style pieces:</strong> some NFTs are deployed to IPFS as a ' +
        'folder of files rather than a single file. Each file inside still reproduces its ' +
        'own CID, but reproducing the wrapper folder\'s CID requires identical filenames ' +
        'and no extras — and this tool adds <code>token_uri.json</code>, ' +
        '<code>BACKUP_NOTE.md</code>, and <code>ipfs_manifest.json</code> as sidecars, plus ' +
        'may rename the main artwork. A future version may add an optional pristine-folder ' +
        'mirror to make folder-level re-pinning a one-step operation.';
    container.appendChild(explain);

    const list = document.createElement('div');
    list.className = 'repin-list';
    // Group by role for easy scanning.
    const grouped = {};
    manifest.files.forEach(f => {
        (grouped[f.role || 'other'] = grouped[f.role || 'other'] || []).push(f);
    });
    Object.keys(grouped).sort().forEach(role => {
        const roleHeader = document.createElement('div');
        roleHeader.className = 'repin-role';
        roleHeader.textContent = role;
        list.appendChild(roleHeader);

        grouped[role].forEach(entry => {
            const row = document.createElement('div');
            row.className = 'repin-row';
            const badge = document.createElement('span');
            badge.className = 'repin-badge ' + (entry.pristine_pinnable ? 'repin-pinnable' : 'repin-unpinnable');
            badge.textContent = entry.pristine_pinnable ? '✓ IPFS' : '— HTTPS';
            badge.title = entry.pristine_pinnable
                ? 'Came from IPFS. Re-pinning the pristine copy reproduces the source CID.'
                : 'Came from HTTPS. Byte-pristine, but no on-chain CID to verify against.';
            row.appendChild(badge);

            const path = document.createElement('code');
            path.className = 'repin-path';
            path.textContent = entry.path;
            row.appendChild(path);

            if (entry.size_bytes) {
                const size = document.createElement('span');
                size.className = 'repin-size';
                size.textContent = formatSize(entry.size_bytes);
                row.appendChild(size);
            }

            row.appendChild(document.createElement('br'));

            const srcLine = document.createElement('div');
            srcLine.className = 'repin-source';
            const srcLabel = document.createElement('span');
            srcLabel.className = 'repin-source-label';
            srcLabel.textContent = 'from: ';
            srcLine.appendChild(srcLabel);
            const srcUrl = document.createElement('code');
            srcUrl.className = 'repin-source-url';
            srcUrl.textContent = entry.source_url || '(unknown)';
            srcUrl.title = entry.source_url || '';
            srcLine.appendChild(srcUrl);
            row.appendChild(srcLine);

            if (entry.pristine_pinnable && entry.source_cid) {
                const verifyLine = document.createElement('div');
                verifyLine.className = 'repin-verify';
                verifyLine.innerHTML =
                    '<span class="repin-verify-label">verify:</span> ' +
                    '<code>ipfs add --only-hash --cid-version=0 ' + escapeAttr(entry.pristine_path || entry.path) + '</code> ' +
                    '→ <code>' + escapeAttr(entry.source_cid) + '</code>';
                row.appendChild(verifyLine);
            }

            if (entry.pristine_path && entry.pristine_path !== entry.path) {
                const hint = document.createElement('div');
                hint.className = 'repin-pristine-hint';
                hint.textContent = 'We patched this file — re-pin the .bak copy (' + entry.pristine_path + ') for the pristine CID.';
                row.appendChild(hint);
            }

            list.appendChild(row);
        });
    });
    container.appendChild(list);
}

function escapeAttr(s) {
    return String(s).replace(/[&<>"']/g, c => (
        {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]
    ));
}

function renderPatchesMarkdown(container, md) {
    container.innerHTML = '';
    // Split on ## section headers, keeping everything before the first
    // header as the preamble.
    const sections = md.split(/^## /m);
    const preamble = sections.shift() || '';
    if (preamble.trim()) {
        const pre = document.createElement('div');
        pre.className = 'patches-preamble';
        // Strip the top-level # title + horizontal rule; show the
        // explanation paragraph only.
        pre.textContent = preamble
            .replace(/^#[^\n]*\n/, '')
            .replace(/^---\s*$/gm, '')
            .trim();
        container.appendChild(pre);
    }
    if (sections.length === 0) {
        const empty = document.createElement('div');
        empty.className = 'patches-empty';
        empty.textContent = 'Patch log exists but contains no entries yet.';
        container.appendChild(empty);
        return;
    }
    sections.forEach((raw, idx) => {
        const section = '## ' + raw;
        container.appendChild(buildPatchEntry(section, idx === 0));
    });
}

function buildPatchEntry(section, openByDefault) {
    const entry = document.createElement('details');
    entry.className = 'patch-entry';
    if (openByDefault) entry.open = true;

    // Header line: "## <kind> — <timestamp>"
    const headerMatch = section.match(/^##\s+(.+?)(?:\s+—\s+(.+))?$/m);
    const kind = headerMatch ? headerMatch[1].trim() : 'patch';
    const when = headerMatch && headerMatch[2] ? headerMatch[2].trim() : '';

    const summary = document.createElement('summary');
    summary.className = 'patch-summary';
    const kindSpan = document.createElement('span');
    kindSpan.className = 'patch-kind';
    kindSpan.textContent = kind;
    summary.appendChild(kindSpan);
    if (when) {
        const timeSpan = document.createElement('span');
        timeSpan.className = 'patch-time';
        timeSpan.textContent = when;
        summary.appendChild(timeSpan);
    }
    entry.appendChild(summary);

    // Body: strip the header line, render the rest. Pull out the
    // fenced ```diff block for colorization and show prose above it.
    const body = section.replace(/^##[^\n]*\n/, '');
    const diffMatch = body.match(/```diff\s*\n([\s\S]*?)```/);
    const prose = diffMatch
        ? body.slice(0, diffMatch.index).replace(/<details>|<\/details>|<summary>[\s\S]*?<\/summary>/g, '').trim()
        : body.replace(/<details>|<\/details>|<summary>[\s\S]*?<\/summary>/g, '').trim();

    if (prose) {
        const proseDiv = document.createElement('div');
        proseDiv.className = 'patch-prose';
        proseDiv.textContent = prose;
        entry.appendChild(proseDiv);
    }

    if (diffMatch) {
        const pre = document.createElement('pre');
        pre.className = 'patch-diff';
        const diffText = diffMatch[1];
        diffText.split('\n').forEach((line) => {
            const span = document.createElement('span');
            if (line.startsWith('+++') || line.startsWith('---')) {
                span.className = 'patch-diff-line-file';
            } else if (line.startsWith('@@')) {
                span.className = 'patch-diff-line-hunk';
            } else if (line.startsWith('+')) {
                span.className = 'patch-diff-line-add';
            } else if (line.startsWith('-')) {
                span.className = 'patch-diff-line-del';
            } else {
                span.className = 'patch-diff-line-ctx';
            }
            span.textContent = line + '\n';
            pre.appendChild(span);
        });
        entry.appendChild(pre);
    }

    return entry;
}

// ── UI updates ───────────────────────────────────────────────────

function updateInfoBar(item) {
    dom.infoIndex.textContent = item ? state.currentIndex + 1 : '--';
    dom.infoTotal.textContent = state.queue.length || '--';
    dom.infoName.textContent = item ? item.name || 'Untitled' : '--';
    dom.infoName.title = item ? item.name || '' : '';
    dom.infoArtist.textContent = item ? item.artist || 'Unknown' : '--';
    dom.infoPlatform.textContent = item ? item.platform || '--' : '--';
    const medium = item ? item.medium || '--' : '--';
    dom.infoMedium.textContent = medium;
    // Highlight mismatch: medium says Image but ext is .html, or medium says Software but ext is image
    const ext = item ? item.backup_media_ext || '' : '';
    const mismatch = item && (
        (medium === 'Image' && ext === '.html') ||
        (medium === 'Software' && ['.png', '.jpg', '.gif', '.webp'].includes(ext))
    );
    dom.infoMedium.classList.toggle('medium-mismatch', mismatch);
    dom.infoExt.textContent = item ? ext || '--' : '--';
    // Reset select state
    dom.infoMediumSelect.style.display = 'none';
    dom.infoMedium.style.display = '';

    const status = item ? item.backup_review_status : null;
    dom.infoStatus.textContent = status ? status.replace('_', ' ') : '';
    dom.infoStatus.className = 'info-status' + (status ? ` status-${status}` : '');

    updateIpfsIssueBadge(item);
    updateIpfsIssueButton(item);
}

function updateFlagButtons(item) {
    const status = item ? item.backup_review_status : null;
    dom.btnOk.classList.toggle('active', status === 'ok');
    dom.btnReview.classList.toggle('active', status === 'needs_review');
    dom.btnBroken.classList.toggle('active', status === 'broken');
}

function updateStats() {
    dom.statTotal.textContent = state.stats.total;
    dom.statReviewed.textContent = state.stats.reviewed;
    dom.statOk.textContent = state.stats.ok;
    dom.statNeedsReview.textContent = state.stats.needs_review;
    dom.statBroken.textContent = state.stats.broken;
}

function updateProgress() {
    const { total, reviewed } = state.stats;
    dom.progressText.textContent = `${reviewed} / ${total} reviewed`;
    const pct = total > 0 ? (reviewed / total) * 100 : 0;
    dom.progressFill.style.width = `${pct}%`;
}

// ── Flag actions ─────────────────────────────────────────────────

async function setStatus(status) {
    if (!state.currentItem) return;

    const item = state.currentItem;
    const prevStatus = item.backup_review_status;
    const newStatus = prevStatus === status ? null : status;

    try {
        await putReview(item.id, newStatus, item.backup_review_note || '');
        item.backup_review_status = newStatus;
        if (newStatus) reviewedCache[item.id] = true;
        else delete reviewedCache[item.id];

        if (prevStatus) {
            state.stats[prevStatus]--;
            state.stats.reviewed--;
        }
        if (newStatus) {
            state.stats[newStatus]++;
            state.stats.reviewed++;
        }

        updateInfoBar(item);
        updateFlagButtons(item);
        updateStats();
        updateProgress();

        if (state.skipReviewed && newStatus && state.currentIndex < state.queue.length - 1) {
            setTimeout(() => navigate(1), 250);
        }
    } catch (err) {
        console.error('Failed to set status:', err);
    }
}

// ── Note modal ───────────────────────────────────────────────────

function openNoteModal() {
    if (!state.currentItem) return;
    dom.noteText.value = state.currentItem.backup_review_note || '';
    dom.noteModal.style.display = 'flex';
    dom.noteText.focus();
}

function closeNoteModal() {
    dom.noteModal.style.display = 'none';
}

async function saveNote() {
    if (!state.currentItem) return;
    const note = dom.noteText.value.trim();
    const item = state.currentItem;

    try {
        await putReview(item.id, item.backup_review_status, note);
        item.backup_review_note = note;
        closeNoteModal();
    } catch (err) {
        console.error('Failed to save note:', err);
    }
}

// ── Report modal ─────────────────────────────────────────────────
// Generates a copy-ready template with the token's on-chain identity and
// the current tester console output, so users can paste into a GitHub
// issue or send directly. Helps us keep improving the fetch pipeline.

const REPORT_REPO_URL = 'https://github.com/nemocake/nft-preservation-tool';

function buildReportTemplate() {
    const item = state.currentItem || {};
    const name = item.name || 'Unnamed';
    const contract = item.contract_address || '(unknown)';
    const tokenId = item.token_id != null ? String(item.token_id) : '(unknown)';
    const chain = item.chain || '(unknown)';
    const platform = item.platform || '-';
    const medium = item.medium || '-';
    const tokenUri = item.token_uri || '-';
    const metaImage = item.metadata_image || '-';
    const metaAnim = item.metadata_animation_url || '-';
    const mediaExt = item.backup_media_ext || '-';

    // Pull whatever the tester console has captured for this session.
    // errorEntries is the array maintained by addConsoleEntry.
    let consoleBlock = '(no console output captured)';
    if (Array.isArray(errorEntries) && errorEntries.length) {
        consoleBlock = errorEntries
            .map(e => `[${(e.level || 'info').toUpperCase()}] ${e.message}`)
            .join('\n');
    }

    return [
        `## Token report`,
        ``,
        `**Name:** ${name}`,
        `**Chain:** ${chain}`,
        `**Contract:** \`${contract}\``,
        `**Token ID:** \`${tokenId}\``,
        `**Platform:** ${platform}`,
        `**Medium:** ${medium}`,
        `**Backup media:** ${mediaExt}`,
        ``,
        `### On-chain references`,
        `- token_uri: \`${tokenUri}\``,
        `- metadata.image: \`${metaImage}\``,
        `- metadata.animation_url: \`${metaAnim}\``,
        ``,
        `### Issue`,
        `<!-- describe what went wrong, e.g. artwork won't render, missing fonts, blank iframe -->`,
        ``,
        `### Tester console output`,
        '```',
        consoleBlock,
        '```',
        ``,
        `### Additional context`,
        `<!-- anything else: which browser, whether Re-fetch / Patch were tried, screenshots -->`,
        ``,
        `---`,
        `_Sent via the NFT Preservation Tool · reach out: X/Twitter [@nemocake](https://www.x.com/DlSPUTED) · Discord \`nemocake\`_`,
        ``,
    ].join('\n');
}

function openReportModal() {
    const overlay = document.getElementById('report-modal');
    const textarea = document.getElementById('report-text');
    if (!overlay || !textarea) return;
    textarea.value = buildReportTemplate();
    overlay.style.display = 'flex';
    // Select the first editable line so the user can type immediately
    textarea.focus();
}

function closeReportModal() {
    const overlay = document.getElementById('report-modal');
    if (overlay) overlay.style.display = 'none';
}

function copyReportToClipboard() {
    const textarea = document.getElementById('report-text');
    const btn = document.getElementById('btn-report-copy');
    if (!textarea || !btn) return;
    const original = btn.textContent;
    navigator.clipboard.writeText(textarea.value).then(() => {
        btn.textContent = 'Copied!';
        setTimeout(() => { btn.textContent = original; }, 1500);
    }).catch(() => {
        // Fallback for older browsers: manual selection
        textarea.select();
        try { document.execCommand('copy'); btn.textContent = 'Copied!'; }
        catch { btn.textContent = 'Copy failed'; }
        setTimeout(() => { btn.textContent = original; }, 1500);
    });
}

function openReportOnGitHub() {
    const textarea = document.getElementById('report-text');
    const item = state.currentItem || {};
    const body = textarea ? textarea.value : buildReportTemplate();
    const title = `[token] ${item.name || 'Unnamed'} — issue`;
    const url = `${REPORT_REPO_URL}/issues/new?title=${encodeURIComponent(title)}&body=${encodeURIComponent(body)}`;
    window.open(url, '_blank', 'noopener');
}

// ── IPFS issue modal ─────────────────────────────────────────────

function openIpfsIssueModal() {
    if (!state.currentItem) return;
    const current = state.currentItem.backup_ipfs_issue || '';
    // Set radio to current value
    const radios = document.querySelectorAll('input[name="ipfs-issue"]');
    radios.forEach((r) => { r.checked = r.value === current; });
    dom.ipfsIssueModal.style.display = 'flex';
}

function closeIpfsIssueModal() {
    dom.ipfsIssueModal.style.display = 'none';
}

async function saveIpfsIssue() {
    if (!state.currentItem) return;
    const selected = document.querySelector('input[name="ipfs-issue"]:checked');
    if (!selected) return;

    const issue = selected.value || null;
    const item = state.currentItem;

    try {
        await fetch(`${API}/tester/ipfs-issue/${item.id}`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ issue }),
        });
        item.backup_ipfs_issue = issue;
        updateIpfsIssueBadge(item);
        updateIpfsIssueButton(item);
        closeIpfsIssueModal();
    } catch (err) {
        console.error('Failed to save IPFS issue:', err);
    }
}

function updateIpfsIssueBadge(item) {
    const issue = item ? item.backup_ipfs_issue : null;
    const el = dom.infoIpfsIssue;
    if (issue) {
        el.textContent = issue.replace('_', ' ');
        el.className = `info-ipfs-issue issue-${issue}`;
    } else {
        el.textContent = '';
        el.className = 'info-ipfs-issue';
    }
}

function updateIpfsIssueButton(item) {
    const issue = item ? item.backup_ipfs_issue : null;
    dom.btnIpfsIssue.classList.toggle('has-issue', !!issue);
}

// ── Patch (scan & fix missing files) ─────────────────────────────

async function openPatchModal() {
    if (!state.currentItem) return;
    const modal = document.getElementById('patch-modal');
    const status = document.getElementById('patch-scan-status');
    const fileList = document.getElementById('patch-file-list');
    const buttons = document.getElementById('patch-buttons');

    modal.style.display = 'flex';
    status.textContent = 'Scanning for missing files...';
    status.className = 'patch-status';
    fileList.innerHTML = '';
    buttons.style.display = 'none';

    // Reset fetch button from previous patch session
    const fetchBtn = document.getElementById('btn-patch-fetch');
    fetchBtn.textContent = 'Fetch Missing';
    fetchBtn.disabled = false;
    fetchBtn.onclick = executePatchFetch;

    try {
        const resp = await fetch(`${API}/tester/scan-missing/${state.currentItem.id}`);
        const data = await resp.json();

        if (!data.missing || data.missing.length === 0) {
            status.textContent = 'All referenced files are present — backup looks clean.';
            status.className = 'patch-status status-clean';
            buttons.style.display = 'flex';
            document.getElementById('btn-patch-fetch').style.display = 'none';
            return;
        }

        // Filter out analytics (not worth fetching)
        const fetchable = data.missing.filter(f => f.category !== 'analytics');
        const analytics = data.missing.filter(f => f.category === 'analytics');

        status.textContent = `${fetchable.length} missing file(s) found${analytics.length ? ` (+${analytics.length} analytics skipped)` : ''}`;

        fetchable.forEach(f => {
            const row = document.createElement('div');
            row.className = 'patch-file';
            row.dataset.path = f.path;
            row.dataset.type = f.type;

            const cat = document.createElement('span');
            cat.className = `patch-file-category cat-${f.category}`;
            cat.textContent = f.category;

            const path = document.createElement('span');
            path.className = 'patch-file-path';
            path.textContent = f.path;

            const stat = document.createElement('span');
            stat.className = 'patch-file-status pending';
            stat.textContent = 'pending';

            row.appendChild(cat);
            row.appendChild(path);
            row.appendChild(stat);
            fileList.appendChild(row);
        });

        if (fetchable.length > 0) {
            buttons.style.display = 'flex';
            document.getElementById('btn-patch-fetch').style.display = '';
        }

        // Store fetchable list for the fetch action
        state._patchFiles = fetchable;
    } catch (err) {
        status.textContent = `Scan failed: ${err.message}`;
        console.error('Patch scan failed:', err);
    }
}

async function executePatchFetch() {
    if (!state.currentItem || !state._patchFiles) return;
    const btn = document.getElementById('btn-patch-fetch');
    const status = document.getElementById('patch-scan-status');
    const fileList = document.getElementById('patch-file-list');
    btn.disabled = true;

    const MAX_PASSES = 5;
    let pass = 0;
    let totalFetched = 0;
    let totalFailed = 0;
    let filesToFetch = state._patchFiles;

    try {
        while (filesToFetch.length > 0 && pass < MAX_PASSES) {
            pass++;
            btn.textContent = pass === 1 ? 'Fetching...' : `Pass ${pass}...`;
            status.textContent = pass === 1
                ? `Fetching ${filesToFetch.length} file(s)...`
                : `Pass ${pass}: fetching ${filesToFetch.length} new file(s) discovered...`;

            const resp = await fetch(`${API}/tester/patch-fetch/${state.currentItem.id}`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ files: filesToFetch }),
            });
            const data = await resp.json();

            // Update UI for this pass
            if (data.results) {
                data.results.forEach(r => {
                    // Find existing row or create new one
                    let row = [...fileList.querySelectorAll('.patch-file')].find(el => el.dataset.path === r.path);
                    if (!row) {
                        row = document.createElement('div');
                        row.className = 'patch-file';
                        row.dataset.path = r.path;
                        const cat = document.createElement('span');
                        cat.className = 'patch-file-category cat-script';
                        cat.textContent = r.path.split('.').pop() || '?';
                        const pathSpan = document.createElement('span');
                        pathSpan.className = 'patch-file-path';
                        pathSpan.textContent = r.path;
                        const stat = document.createElement('span');
                        stat.className = 'patch-file-status pending';
                        row.appendChild(cat);
                        row.appendChild(pathSpan);
                        row.appendChild(stat);
                        fileList.appendChild(row);
                    }
                    const stat = row.querySelector('.patch-file-status');
                    if (r.ok) {
                        stat.textContent = `OK (${formatSize(r.size)})`;
                        stat.className = 'patch-file-status ok';
                    } else {
                        stat.textContent = 'FAILED';
                        stat.className = 'patch-file-status fail';
                    }
                });
            }

            totalFetched += data.fetched || 0;
            totalFailed += data.failed || 0;

            // If nothing was fetched this pass, stop — no progress possible
            if (!data.fetched) break;

            // Re-scan to find newly discovered missing files
            status.textContent = `Pass ${pass} done (${data.fetched} fetched). Re-scanning...`;
            const scanResp = await fetch(`${API}/tester/scan-missing/${state.currentItem.id}`);
            const scanData = await scanResp.json();

            const alreadyHandled = new Set(
                [...fileList.querySelectorAll('.patch-file')].map(el => el.dataset.path)
            );
            filesToFetch = (scanData.missing || [])
                .filter(f => f.category !== 'analytics' && !alreadyHandled.has(f.path));

            if (filesToFetch.length === 0) break;
        }

        status.textContent = `Done: ${totalFetched} fetched, ${totalFailed} failed` +
            (pass > 1 ? ` (${pass} passes)` : '');
        btn.textContent = 'Close';
        btn.disabled = false;
        btn.onclick = closePatchModal;

        if (totalFetched > 0) {
            setTimeout(() => {
                renderPreview(state.currentItem);
                renderFolderContents(state.currentItem);
            }, 500);
        }
    } catch (err) {
        btn.textContent = 'Close';
        btn.disabled = false;
        btn.onclick = closePatchModal;
        status.textContent = `Error: ${err.message}`;
        console.error('Patch fetch failed:', err);
    }
}

function closePatchModal() {
    document.getElementById('patch-modal').style.display = 'none';
    state._patchFiles = null;
}

async function generateBackupLog() {
    const btn = document.getElementById('btn-backup-log');
    btn.textContent = 'Generating...';
    btn.disabled = true;
    try {
        const resp = await fetch(`${API}/tester/backup-log`, { method: 'POST' });
        const data = await resp.json();
        if (data.ok) {
            btn.textContent = 'Log saved';
            setTimeout(() => { btn.textContent = 'Export Log'; btn.disabled = false; }, 2000);
        }
    } catch (err) {
        btn.textContent = 'Failed';
        setTimeout(() => { btn.textContent = 'Export Log'; btn.disabled = false; }, 2000);
    }
}

// ── Re-fetch ─────────────────────────────────────────────────────

// ── Refetch modal ────────────────────────────────────────────────

let refetchUrlData = []; // current modal URL rows

function openRefetchModal(name, urls, tokenUriRaw) {
    refetchUrlData = urls;
    dom.refetchModalTitle.textContent = `Re-fetch: ${name || 'Untitled'}`;
    dom.refetchModalBody.innerHTML = '';

    if (!urls || urls.length === 0) {
        dom.refetchModalBody.innerHTML = '<div class="refetch-no-urls">No URLs found in token URI</div>';
        dom.btnRefetchConfirm.style.display = 'none';
    } else {
        dom.btnRefetchConfirm.style.display = '';
        urls.forEach((u, idx) => {
            const row = document.createElement('div');
            row.className = `refetch-url-row role-${u.role}`;
            row.dataset.idx = idx;

            const select = document.createElement('select');
            select.className = 'refetch-url-role';
            ['artwork', 'thumbnail', 'audio', 'skip'].forEach((role) => {
                const opt = document.createElement('option');
                opt.value = role;
                opt.textContent = role.charAt(0).toUpperCase() + role.slice(1);
                if (role === u.role) opt.selected = true;
                select.appendChild(opt);
            });

            const isBrokenObjktThumb = u.url.includes('QmNrhZHUaEqxhyLfqoq1mtHSipkWHeT31LNHb1QEbDHgnc');
            if (isBrokenObjktThumb && u.role === 'thumbnail') {
                u.role = 'skip';
                select.value = 'skip';
            }

            select.addEventListener('change', () => {
                const newRole = select.value;
                // Enforce single artwork / single thumbnail / single audio
                if (newRole === 'artwork' || newRole === 'thumbnail' || newRole === 'audio') {
                    refetchUrlData.forEach((other, otherIdx) => {
                        if (otherIdx !== idx && other.role === newRole) {
                            other.role = 'skip';
                        }
                    });
                }
                refetchUrlData[idx].role = newRole;
                // Re-render all rows to update classes and selects
                updateRefetchRows();
            });

            const info = document.createElement('div');
            info.className = 'refetch-url-info';

            const keySpan = document.createElement('div');
            keySpan.className = 'refetch-url-key';
            keySpan.textContent = u.key;

            const valSpan = document.createElement('div');
            valSpan.className = 'refetch-url-value';
            valSpan.textContent = u.url.length > 120 ? u.url.slice(0, 120) + '...' : u.url;

            info.appendChild(keySpan);
            info.appendChild(valSpan);

            if (isBrokenObjktThumb) {
                const warn = document.createElement('div');
                warn.className = 'refetch-url-unsupported';
                warn.textContent = '!! Known broken HEN/Objkt black circle thumbnail';
                info.appendChild(warn);
            }

            row.appendChild(select);
            row.appendChild(info);
            dom.refetchModalBody.appendChild(row);
        });
    }

    dom.refetchModalUri.textContent = tokenUriRaw
        ? `token_uri: ${tokenUriRaw}`
        : 'No token URI in database';

    dom.refetchModal.style.display = 'flex';
}

function updateRefetchRows() {
    const rows = dom.refetchModalBody.querySelectorAll('.refetch-url-row');
    rows.forEach((row, idx) => {
        const u = refetchUrlData[idx];
        row.className = `refetch-url-row role-${u.role}`;
        row.querySelector('select').value = u.role;
    });
}

function closeRefetchModal() {
    dom.refetchModal.style.display = 'none';
}

function getRefetchSelections() {
    let artworkUrl = null;
    let thumbnailUrl = null;
    let audioUrl = null;
    for (const u of refetchUrlData) {
        if (u.role === 'artwork') artworkUrl = u.url;
        if (u.role === 'thumbnail') thumbnailUrl = u.url;
        if (u.role === 'audio') audioUrl = u.url;
    }
    return { artworkUrl, thumbnailUrl, audioUrl };
}

function showLog(lines, isDone) {
    const log = dom.refetchLog;
    log.innerHTML = '';
    log.classList.add('visible');
    lines.forEach((msg, i) => {
        const div = document.createElement('div');
        div.className = 'log-line';
        if (isDone && i === lines.length - 1 && msg.startsWith('Done')) div.classList.add('log-done');
        if (msg.toLowerCase().includes('failed')) div.classList.add('log-fail');
        div.textContent = msg;
        log.appendChild(div);
    });
    log.scrollTop = log.scrollHeight;
}

function hideLog() {
    dom.refetchLog.classList.remove('visible');
    dom.refetchLog.innerHTML = '';
}

async function refetchBackup() {
    if (!state.currentItem) return;
    const btn = dom.btnRefetch;
    const itemId = state.currentItem.id;

    btn.classList.add('loading');
    btn.textContent = 'Loading...';

    try {
        // Step 1: Get preview data (fetches token URI, returns URL assignments)
        const previewResp = await fetch(`${API}/tester/refetch-preview/${itemId}`, { method: 'POST' });
        const previewData = await previewResp.json();

        btn.classList.remove('loading');
        btn.textContent = 'Re-fetch';

        if (!previewData.ok) {
            showLog(['Failed to load token URI data'], true);
            setTimeout(hideLog, 3000);
            return;
        }

        // Step 2: Show modal for user to confirm/adjust URL assignments
        openRefetchModal(previewData.name, previewData.urls, previewData.token_uri_raw);

    } catch (err) {
        btn.classList.remove('loading');
        btn.textContent = 'Re-fetch';
        showLog(['Error loading preview'], true);
        setTimeout(hideLog, 3000);
    }
}

async function executeRefetch() {
    closeRefetchModal();
    if (!state.currentItem) return;

    const btn = dom.btnRefetch;
    const itemId = state.currentItem.id;
    const { artworkUrl, thumbnailUrl, audioUrl } = getRefetchSelections();

    if (!artworkUrl && !thumbnailUrl && !audioUrl) {
        showLog(['No URLs selected — nothing to fetch'], true);
        setTimeout(hideLog, 3000);
        return;
    }

    btn.classList.add('loading');
    btn.textContent = 'Fetching...';
    showLog(['Starting re-fetch...'], false);

    try {
        const resp = await fetch(`${API}/tester/refetch/${itemId}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ artwork_url: artworkUrl, thumbnail_url: thumbnailUrl, audio_url: audioUrl }),
        });
        const data = await resp.json();

        if (!data.ok) {
            btn.textContent = 'Failed';
            btn.classList.remove('loading');
            showLog(['Re-fetch could not start'], true);
            setTimeout(() => { btn.textContent = 'Re-fetch'; hideLog(); }, 5000);
            return;
        }

        const poll = async () => {
            try {
                const pollResp = await fetch(`${API}/tester/refetch/${itemId}`);
                const pollData = await pollResp.json();

                if (pollData.log && pollData.log.length > 0) {
                    showLog(pollData.log, pollData.status !== 'running');
                }

                if (pollData.status === 'running') {
                    setTimeout(poll, 1000);
                    return;
                }

                btn.classList.remove('loading');

                if (pollData.status === 'done' && pollData.result && pollData.result.ok) {
                    btn.textContent = 'Done!';
                    if (state.currentItem && state.currentItem.id === itemId) {
                        await loadItem(state.currentIndex);
                    }
                } else {
                    btn.textContent = 'Failed';
                }
                setTimeout(() => { btn.textContent = 'Re-fetch'; hideLog(); }, 5000);
            } catch (err) {
                btn.classList.remove('loading');
                btn.textContent = 'Error';
                setTimeout(() => { btn.textContent = 'Re-fetch'; hideLog(); }, 5000);
            }
        };

        setTimeout(poll, 1000);

    } catch (err) {
        btn.classList.remove('loading');
        btn.textContent = 'Error';
        console.error('Re-fetch error:', err);
        showLog([`Failed to start re-fetch: ${err.message || err}`], true);
        setTimeout(() => { btn.textContent = 'Re-fetch'; hideLog(); }, 5000);
    }
}

// ── Batch fetch ──────────────────────────────────────────────────

const WORKER_HINTS = {
    1: 'Slowest. Safest for strict rate limits.',
    2: 'Conservative. Good for flaky gateways.',
    3: 'Balanced speed and rate limit safety',
    5: 'Fast. May hit IPFS gateway rate limits.',
    10: 'Aggressive. Use only on reliable connections.',
};

async function openBatchModal() {
    if (!dom.batchModalOverlay) return;
    dom.batchModalOverlay.style.display = 'flex';

    // Fetch scope counts
    try {
        const r = await fetch(`${API}/tester/batch-scopes`);
        const counts = await r.json();
        const update = (id, n) => {
            const el = document.getElementById(id);
            if (el) el.textContent = `${n} items`;
        };
        update('scope-count-filtered', state.queue.length);
        update('scope-count-no_artwork', counts.no_artwork);
        update('scope-count-unreviewed', counts.unreviewed);
        update('scope-count-broken', counts.broken);
        update('scope-count-all', counts.all);
    } catch {}

    updateBatchSummary();
}

function closeBatchModal() {
    if (dom.batchModalOverlay) dom.batchModalOverlay.style.display = 'none';
}

function getSelectedScope() {
    const el = document.querySelector('input[name="batch-scope"]:checked');
    return el ? el.value : 'filtered';
}

function getSelectedWorkers() {
    const btn = document.querySelector('.batch-worker-btn.active');
    return btn ? parseInt(btn.dataset.workers) : 3;
}

function updateBatchSummary() {
    const scope = getSelectedScope();
    const workers = getSelectedWorkers();
    const countEl = document.getElementById(`scope-count-${scope}`);
    const countText = countEl ? countEl.textContent : '— items';
    const summary = document.getElementById('batch-modal-summary');
    if (summary) {
        summary.innerHTML = `Fetching <strong>${countText}</strong> with <strong>${workers}x parallel workers</strong>`;
    }
    const hint = document.getElementById('batch-worker-hint');
    if (hint) hint.textContent = WORKER_HINTS[workers] || '';
}

async function startBatchFetch() {
    const workers = getSelectedWorkers();
    const scope = getSelectedScope();
    const force = dom.batchForceRefetch?.checked || false;

    // Determine which IDs to fetch based on scope
    let ids = state.queue;
    if (scope === 'no_artwork') {
        try {
            const r = await fetch(`${API}/tester/queue?all=1&scope=no_artwork`);
            const d = await r.json();
            ids = d.ids || state.queue;
        } catch {}
    } else if (scope === 'unreviewed') {
        try {
            const r = await fetch(`${API}/tester/queue?all=1&review_status=unreviewed`);
            const d = await r.json();
            ids = d.ids || state.queue;
        } catch {}
    } else if (scope === 'broken') {
        try {
            const r = await fetch(`${API}/tester/queue?all=1&review_status=broken`);
            const d = await r.json();
            ids = d.ids || state.queue;
        } catch {}
    } else if (scope === 'all') {
        try {
            const r = await fetch(`${API}/tester/queue?all=1`);
            const d = await r.json();
            ids = d.ids || state.queue;
        } catch {}
    }

    if (ids.length === 0) {
        alert('No items match the selected scope.');
        return;
    }

    state.batchWorkers = workers;
    closeBatchModal();

    try {
        const resp = await fetch(`${API}/tester/batch-fetch`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ ids, workers, force }),
        });
        const data = await resp.json();

        if (!data.ok) return;

        // Show live dashboard
        if (dom.batchLiveOverlay) dom.batchLiveOverlay.style.display = 'flex';
        if (dom.btnBatchLiveDone) dom.btnBatchLiveDone.style.display = 'none';
        if (dom.batchLiveTitle) dom.batchLiveTitle.textContent = 'BATCH FETCH RUNNING';
        if (dom.batchLiveActive) dom.batchLiveActive.innerHTML = '';
        if (dom.batchLiveRecent) dom.batchLiveRecent.innerHTML = '';
        if (dom.batchLiveFailures) dom.batchLiveFailures.innerHTML = '';
        if (dom.batchLiveFailuresSection) dom.batchLiveFailuresSection.style.display = 'none';

        pollBatchStatus();
    } catch (err) {
        console.error('Batch fetch error:', err);
    }
}

async function pollBatchStatus() {
    try {
        const resp = await fetch(`${API}/tester/batch-fetch`);
        const data = await resp.json();

        const results = data.results || {};
        const total = results.total || data.items?.length || 1;
        const ok = results.ok || 0;
        const failed = results.failed || 0;
        const done = ok + failed;
        const pct = Math.min(100, (done / total) * 100);

        // Update progress bar
        if (dom.batchProgressFill) dom.batchProgressFill.style.width = `${pct}%`;

        // Update header stats
        const workers = data.workers || 1;
        if (dom.batchLiveElapsed) dom.batchLiveElapsed.textContent = formatElapsed(data.elapsed || 0);
        if (dom.batchLiveWorkers) dom.batchLiveWorkers.textContent = `${workers}x workers`;
        if (dom.batchLiveCounter) dom.batchLiveCounter.textContent = `${done} / ${total}`;
        if (dom.batchLiveOk) dom.batchLiveOk.textContent = `${ok} OK`;
        if (dom.batchLiveFailed) dom.batchLiveFailed.textContent = `${failed} FAILED`;

        // Update mini indicator
        if (dom.batchMiniText) dom.batchMiniText.textContent = `${done}/${total}`;

        const items = data.items || [];
        const active = items.filter(i => i.status === 'running');
        const pending = items.filter(i => i.status === 'pending');
        const completed = items.filter(i => i.status === 'ok');
        const failedItems = items.filter(i => i.status === 'failed');

        if (dom.batchLiveRunning) {
            dom.batchLiveRunning.textContent = `${active.length} running, ${pending.length} pending`;
        }

        // Render active items
        if (dom.batchLiveActive) {
            dom.batchLiveActive.innerHTML = active.map(it => renderLiveItem(it, 'running')).join('') ||
                '<div class="batch-live-item" style="opacity:0.4">No active fetches</div>';
        }

        // Render recent completed (last 8 OK items by duration, most recent first)
        if (dom.batchLiveRecent) {
            const recent = completed.slice(-8).reverse();
            dom.batchLiveRecent.innerHTML = recent.map(it => renderLiveItem(it, 'ok')).join('') ||
                '<div class="batch-live-item" style="opacity:0.4">No completed items yet</div>';
        }

        // Render failures
        if (dom.batchLiveFailures && dom.batchLiveFailuresSection) {
            if (failedItems.length > 0) {
                dom.batchLiveFailuresSection.style.display = 'block';
                dom.batchLiveFailures.innerHTML = failedItems.map(it => renderLiveItem(it, 'failed')).join('');
            } else {
                dom.batchLiveFailuresSection.style.display = 'none';
            }
        }

        if (data.status === 'running') {
            setTimeout(pollBatchStatus, 1000);
        } else {
            if (dom.batchLiveTitle) {
                dom.batchLiveTitle.textContent = failed > 0
                    ? `BATCH FETCH COMPLETE (${failed} failed)`
                    : 'BATCH FETCH COMPLETE';
            }
            if (dom.btnBatchLiveDone) dom.btnBatchLiveDone.style.display = 'inline-block';
            if (dom.btnBatchLiveMinimize) dom.btnBatchLiveMinimize.style.display = 'none';
            // Hide mini indicator when done
            if (dom.batchMiniIndicator) dom.batchMiniIndicator.style.display = 'none';
        }
    } catch (err) {
        console.error('Batch poll error:', err);
    }
}

function renderLiveItem(item, statusClass) {
    const platform = item.platform || '';
    const chain = item.chain || '';
    const meta = [chain, platform].filter(Boolean).join(' · ');
    let progress = '';
    let extra = '';

    if (statusClass === 'running') {
        progress = item.progress || 'Starting...';
        extra = `<span class="batch-live-item-meta">${item.duration ? item.duration + 's' : '...'}</span>`;
    } else if (statusClass === 'ok') {
        const actions = item.actions?.length || 0;
        progress = `${actions} action${actions !== 1 ? 's' : ''} · ${meta}`;
        extra = `<span class="batch-live-item-meta">${item.duration || 0}s</span>`;
    } else if (statusClass === 'failed') {
        progress = item.error || 'Unknown error';
        extra = `<span class="batch-live-item-meta">${item.duration || 0}s</span>`;
    }

    const icon = statusClass === 'ok' ? '✓' : statusClass === 'failed' ? '×' : '→';
    const safeName = escapeHtml(item.name || `#${item.id}`);
    const safeProgress = escapeHtml(progress);

    return `
        <div class="batch-live-item ${statusClass}">
            <div class="batch-live-item-icon">${icon}</div>
            <div class="batch-live-item-name" title="${safeName}">${safeName}</div>
            <div class="batch-live-item-progress" title="${safeProgress}">${safeProgress}</div>
            ${extra}
        </div>
    `;
}

function formatElapsed(seconds) {
    if (seconds < 60) return `${seconds}s`;
    const m = Math.floor(seconds / 60);
    const s = seconds % 60;
    return `${m}m ${s}s`;
}

function escapeHtml(str) {
    const div = document.createElement('div');
    div.textContent = str || '';
    return div.innerHTML;
}

function minimizeBatchLive() {
    if (dom.batchLiveOverlay) dom.batchLiveOverlay.style.display = 'none';
    if (dom.batchMiniIndicator) dom.batchMiniIndicator.style.display = 'flex';
}

function expandBatchLive() {
    if (dom.batchLiveOverlay) dom.batchLiveOverlay.style.display = 'flex';
    if (dom.batchMiniIndicator) dom.batchMiniIndicator.style.display = 'none';
}

function closeBatchLive() {
    if (dom.batchLiveOverlay) dom.batchLiveOverlay.style.display = 'none';
    if (dom.batchMiniIndicator) dom.batchMiniIndicator.style.display = 'none';
}

// ── Search ───────────────────────────────────────────────────────

let searchDebounce = null;
let searchSelectedIdx = -1;

async function doSearch(query) {
    if (query.length < 2) {
        dom.searchResults.classList.remove('visible');
        dom.searchResults.innerHTML = '';
        return;
    }

    try {
        const resp = await fetch(`${API}/tester/search?q=${encodeURIComponent(query)}`);
        const results = await resp.json();
        dom.searchResults.innerHTML = '';
        searchSelectedIdx = -1;

        if (results.length === 0) {
            dom.searchResults.innerHTML = '<div class="search-no-results">No matches</div>';
            dom.searchResults.classList.add('visible');
            return;
        }

        results.forEach((item) => {
            const div = document.createElement('div');
            div.className = 'search-result';
            div.dataset.id = item.id;

            const name = document.createElement('span');
            name.className = 'search-result-name';
            name.textContent = item.name || 'Untitled';

            const artist = document.createElement('span');
            artist.className = 'search-result-artist';
            artist.textContent = ` — ${item.artist || 'Unknown'}`;

            div.appendChild(name);
            div.appendChild(artist);

            div.addEventListener('click', () => {
                jumpToId(item.id);
                dom.searchResults.classList.remove('visible');
                dom.searchInput.value = '';
            });

            dom.searchResults.appendChild(div);
        });

        dom.searchResults.classList.add('visible');
    } catch (err) {
        console.error('Search failed:', err);
    }
}

function jumpToId(id) {
    const idx = state.queue.indexOf(id);
    if (idx >= 0) {
        loadItem(idx);
    } else {
        // Item exists but not in current filtered queue — load it directly
        // Find its position by loading it outside the queue
        state.queue.push(id);
        loadItem(state.queue.length - 1);
    }
}

function handleSearchKeydown(e) {
    const items = dom.searchResults.querySelectorAll('.search-result');
    if (!items.length) return;

    if (e.key === 'ArrowDown') {
        e.preventDefault();
        searchSelectedIdx = Math.min(searchSelectedIdx + 1, items.length - 1);
        items.forEach((el, i) => el.classList.toggle('selected', i === searchSelectedIdx));
        items[searchSelectedIdx]?.scrollIntoView({ block: 'nearest' });
    } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        searchSelectedIdx = Math.max(searchSelectedIdx - 1, 0);
        items.forEach((el, i) => el.classList.toggle('selected', i === searchSelectedIdx));
        items[searchSelectedIdx]?.scrollIntoView({ block: 'nearest' });
    } else if (e.key === 'Enter' && searchSelectedIdx >= 0) {
        e.preventDefault();
        items[searchSelectedIdx]?.click();
    } else if (e.key === 'Escape') {
        dom.searchResults.classList.remove('visible');
        dom.searchInput.blur();
    }
}

// ── Error console ────────────────────────────────────────────────

let errorEntries = [];

// Known-benign noise — messages we still surface for transparency but mark
// as "benign" so they don't inflate the "N errors" counter or scare users
// when nothing is actually broken. Each pattern is matched case-insensitive
// against the message; the classifier runs inside addConsoleEntry so every
// call site (postMessage shim, direct calls, Performance scan) gets the
// same treatment for free.
//
// - `bundle.js` ships with the fxhash project template; artists who write
//   plain p5 without a bundler never produce it but don't strip the
//   <script> tag, so it 404s on a huge fraction of fxhash pieces.
// - favicon / apple-touch-icon are browser auto-requests on every page
//   that NFT backups almost never ship.
const BENIGN_ERROR_PATTERNS = [
    /\bbundle\.js\b/i,
    /\bfavicon\.ico\b/i,
    /\bapple-touch-icon(?:-precomposed)?(?:-\d+x\d+)?\.png\b/i,
];

function isBenignError(message) {
    if (typeof message !== 'string' || !message) return false;
    return BENIGN_ERROR_PATTERNS.some(p => p.test(message));
}

// Listen for postMessage events from the injected tester-console shim.
// This is the primary path — the shim runs BEFORE any artwork code and
// surfaces everything (synchronous errors, XHR/fetch failures, resource
// load errors) that attachIframeListeners would miss due to window-object
// reset during iframe navigation.
window.addEventListener('message', (e) => {
    const d = e.data;
    if (!d || typeof d !== 'object' || d.type !== 'tester-console') return;
    const level = d.level === 'warn' ? 'warn'
        : d.level === 'info' ? 'info'
        : 'error';
    const message = typeof d.message === 'string' ? d.message : String(d.message || '');
    if (!message) return;
    addConsoleEntry(level, message);
});

function clearConsole() {
    errorEntries = [];
    dom.errorConsole.innerHTML = '<div class="console-no-errors">No errors</div>';
    dom.errorCount.textContent = '';
}

function addConsoleEntry(level, message) {
    // Remove the "no errors" placeholder
    const placeholder = dom.errorConsole.querySelector('.console-no-errors');
    if (placeholder) placeholder.remove();

    // Downgrade known-benign errors (e.g. fxhash template bundle.js 404s,
    // favicon requests) to a dedicated "benign" level. Still visible, but
    // visually de-emphasized and excluded from the error/warn counters.
    if (level === 'error' && isBenignError(message)) {
        level = 'benign';
    }

    const entry = { level, message, time: new Date().toLocaleTimeString() };
    errorEntries.push(entry);

    const div = document.createElement('div');
    div.className = `console-entry level-${level}`;

    const badge = document.createElement('span');
    badge.className = 'console-badge';
    badge.textContent = level;

    const text = document.createTextNode(message);
    div.appendChild(badge);
    div.appendChild(text);
    dom.errorConsole.appendChild(div);
    dom.errorConsole.scrollTop = dom.errorConsole.scrollHeight;

    const errorCount = errorEntries.filter(e => e.level === 'error').length;
    const warnCount = errorEntries.filter(e => e.level === 'warn').length;
    const parts = [];
    if (errorCount) parts.push(`${errorCount} error${errorCount > 1 ? 's' : ''}`);
    if (warnCount) parts.push(`${warnCount} warn`);
    dom.errorCount.textContent = parts.join(', ');
}

function copyErrors() {
    if (errorEntries.length === 0) return;
    const text = errorEntries.map(e => `[${e.level.toUpperCase()}] ${e.message}`).join('\n');
    navigator.clipboard.writeText(text).then(() => {
        dom.btnCopyErrors.textContent = 'Copied!';
        setTimeout(() => { dom.btnCopyErrors.textContent = 'Copy'; }, 1500);
    });
}

function toggleConsole() {
    dom.errorConsole.classList.toggle('collapsed');
    dom.btnToggleConsole.textContent = dom.errorConsole.classList.contains('collapsed') ? '+' : '_';
}

function attachIframeListeners(iframe) {
    // Attach listeners BEFORE load so we catch errors during initial parse/load
    const tryAttach = () => {
        try {
            const win = iframe.contentWindow;
            const doc = win && win.document;
            if (!win || !doc) return false;

            // JS errors
            win.addEventListener('error', (e) => {
                if (e.message) {
                    const msg = e.message;
                    const src = e.filename ? ` (${e.filename.split('/').pop()}:${e.lineno})` : '';
                    addConsoleEntry('error', msg + src);
                } else if (e.target && e.target !== win) {
                    // Resource load error bubbled to window
                    const el = e.target;
                    const src = el.src || el.href || '';
                    if (src) {
                        const file = src.split('/').pop().split('?')[0];
                        addConsoleEntry('error', `Failed to load: ${file}`);
                    }
                }
            }, true); // capture phase catches resource errors too

            // Unhandled promise rejections
            win.addEventListener('unhandledrejection', (e) => {
                const msg = e.reason ? (e.reason.message || String(e.reason)) : 'Unhandled rejection';
                addConsoleEntry('error', msg);
            });

            // Resource load errors (scripts, stylesheets, images, video, audio)
            doc.addEventListener('error', (e) => {
                const el = e.target;
                if (el && el !== doc) {
                    const src = el.src || el.href || '';
                    if (src) {
                        const file = src.split('/').pop().split('?')[0];
                        addConsoleEntry('error', `Failed to load: ${file}`);
                    }
                }
            }, true);

            // Intercept fetch/XHR failures
            const origFetch = win.fetch;
            if (origFetch) {
                win.fetch = function (...args) {
                    return origFetch.apply(this, args).then((resp) => {
                        if (!resp.ok) {
                            const url = typeof args[0] === 'string' ? args[0] : (args[0]?.url || '');
                            const file = url.split('/').pop().split('?')[0];
                            addConsoleEntry('error', `Fetch ${resp.status}: ${file}`);
                        }
                        return resp;
                    }).catch((err) => {
                        const url = typeof args[0] === 'string' ? args[0] : (args[0]?.url || '');
                        const file = url.split('/').pop().split('?')[0];
                        addConsoleEntry('error', `Fetch failed: ${file}`);
                        throw err;
                    });
                };
            }

            // Intercept XMLHttpRequest failures
            const OrigXHR = win.XMLHttpRequest;
            if (OrigXHR) {
                const origOpen = OrigXHR.prototype.open;
                OrigXHR.prototype.open = function (method, url, ...rest) {
                    this._testerUrl = url;
                    return origOpen.call(this, method, url, ...rest);
                };
                const origSend = OrigXHR.prototype.send;
                OrigXHR.prototype.send = function (...args) {
                    this.addEventListener('loadend', () => {
                        if (this.status >= 400 || this.status === 0) {
                            const file = (this._testerUrl || '').split('/').pop().split('?')[0];
                            if (file) {
                                addConsoleEntry('error', `XHR ${this.status || 'failed'}: ${file}`);
                            }
                        }
                    });
                    return origSend.apply(this, args);
                };
            }

            return true;
        } catch (err) {
            return false;
        }
    };

    // Try immediately (catches errors during HTML parse)
    if (!tryAttach()) {
        // Retry on load if early attach failed
        iframe.addEventListener('load', () => {
            if (!tryAttach()) {
                addConsoleEntry('warn', 'Cannot attach console listeners to iframe');
            }
        });
    }

    // Also re-attach on load in case the document was replaced
    iframe.addEventListener('load', () => {
        tryAttach();

        // Retroactively check Performance API for resource failures during initial load
        try {
            const win = iframe.contentWindow;
            if (!win || !win.performance) return;
            const entries = win.performance.getEntriesByType('resource');
            for (const entry of entries) {
                // responseStatus available in modern browsers
                if (entry.responseStatus && entry.responseStatus >= 400) {
                    const file = entry.name.split('/').pop().split('?')[0];
                    addConsoleEntry('error', `${entry.responseStatus}: ${file}`);
                } else if (entry.transferSize === 0 && entry.decodedBodySize === 0 && entry.duration > 0) {
                    // Fallback: zero transfer with nonzero duration usually means failure
                    const file = entry.name.split('/').pop().split('?')[0];
                    addConsoleEntry('warn', `Possible load failure: ${file}`);
                }
            }
        } catch (e) {
            // Performance API not available or cross-origin
        }
    });
}

// ── Keyboard shortcuts ───────────────────────────────────────────

document.addEventListener('keydown', (e) => {
    const tag = e.target.tagName;
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') {
        if (e.key === 'Escape') closeNoteModal();
        return;
    }

    switch (e.key) {
        case 'ArrowLeft':
            e.preventDefault();
            navigate(-1);
            break;
        case 'ArrowRight':
            e.preventDefault();
            navigate(1);
            break;
        case '1':
            setStatus('ok');
            break;
        case '2':
            setStatus('needs_review');
            break;
        case '3':
            setStatus('broken');
            break;
        case 'n':
        case 'N':
            openNoteModal();
            break;
        case 's':
        case 'S':
            dom.skipReviewed.checked = !dom.skipReviewed.checked;
            state.skipReviewed = dom.skipReviewed.checked;
            break;
        case 'Escape':
            closeNoteModal();
            break;
    }
});

// ── Init ─────────────────────────────────────────────────────────

async function loadPlatforms() {
    try {
        const platforms = await fetchPlatforms();
        const select = dom.filterPlatform;
        platforms.forEach((p) => {
            const opt = document.createElement('option');
            opt.value = p.platform;
            opt.textContent = `${p.platform} (${p.cnt})`;
            select.appendChild(opt);
        });
    } catch (err) {
        console.error('Failed to load platforms:', err);
    }
}

function openTesterInfo() {
    const overlay = document.getElementById('tester-info-modal-overlay');
    const checkbox = document.getElementById('tester-info-dismiss-checkbox');
    if (!overlay) return;
    if (checkbox) checkbox.checked = false;
    overlay.style.display = 'flex';
}

function closeTesterInfo() {
    const overlay = document.getElementById('tester-info-modal-overlay');
    const checkbox = document.getElementById('tester-info-dismiss-checkbox');
    if (!overlay) return;
    if (checkbox && checkbox.checked) {
        localStorage.setItem('nftToolTesterInfoDismissed', '1');
    }
    overlay.style.display = 'none';
}

document.addEventListener('DOMContentLoaded', () => {
    loadPlatforms();
    // Honor #item-<id> deep links from the Collection detail panel —
    // passes the target through to loadQueue so the correct item renders
    // first (even when it's not in the default filtered queue).
    const hash = window.location.hash;
    let targetId = null;
    if (hash && hash.startsWith('#item-')) {
        const id = parseInt(hash.slice(6));
        if (id) targetId = id;
    }
    loadQueue(targetId);

    // Tab switching + split view toggle
    document.querySelectorAll('.tester-tab').forEach((btn) => {
        btn.addEventListener('click', () => switchTab(btn.dataset.tab));
    });
    $id('btn-view-toggle').addEventListener('click', toggleSplitView);

    // Tester info modal — auto-open on first visit, re-open via floating button
    const testerInfoOverlay = $id('tester-info-modal-overlay');
    const testerInfoClose = $id('tester-info-modal-close');
    const testerInfoStart = $id('tester-info-start-btn');
    const testerInfoTrigger = $id('btn-tester-info');
    if (testerInfoOverlay) {
        if (testerInfoClose) testerInfoClose.addEventListener('click', closeTesterInfo);
        if (testerInfoStart) testerInfoStart.addEventListener('click', closeTesterInfo);
        testerInfoOverlay.addEventListener('click', (e) => {
            if (e.target === testerInfoOverlay) closeTesterInfo();
        });
        if (testerInfoTrigger) {
            testerInfoTrigger.addEventListener('click', (e) => {
                e.preventDefault();
                openTesterInfo();
            });
        }
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape' && testerInfoOverlay.style.display !== 'none') {
                closeTesterInfo();
            }
        });
        if (localStorage.getItem('nftToolTesterInfoDismissed') !== '1') {
            openTesterInfo();
        }
    }

    dom.btnApply.addEventListener('click', () => loadQueue());
    if (dom.btnFetchAll) dom.btnFetchAll.addEventListener('click', startBatchFetch);
    if (dom.btnOpenBatch) dom.btnOpenBatch.addEventListener('click', openBatchModal);
    if (dom.btnBatchModalClose) dom.btnBatchModalClose.addEventListener('click', closeBatchModal);
    if (dom.btnBatchModalCancel) dom.btnBatchModalCancel.addEventListener('click', closeBatchModal);
    if (dom.btnBatchModalStart) dom.btnBatchModalStart.addEventListener('click', startBatchFetch);

    // Worker selector buttons
    document.querySelectorAll('.batch-worker-btn').forEach(btn => {
        btn.addEventListener('click', () => {
            document.querySelectorAll('.batch-worker-btn').forEach(b => b.classList.remove('active'));
            btn.classList.add('active');
            updateBatchSummary();
        });
    });

    // Scope change listeners
    document.querySelectorAll('input[name="batch-scope"]').forEach(el => {
        el.addEventListener('change', updateBatchSummary);
    });

    // Live dashboard buttons
    if (dom.btnBatchLiveClose) dom.btnBatchLiveClose.addEventListener('click', closeBatchLive);
    if (dom.btnBatchLiveMinimize) dom.btnBatchLiveMinimize.addEventListener('click', minimizeBatchLive);
    if (dom.btnBatchLiveDone) dom.btnBatchLiveDone.addEventListener('click', closeBatchLive);
    if (dom.btnBatchMiniExpand) dom.btnBatchMiniExpand.addEventListener('click', expandBatchLive);
    // Click outside modal to close
    if (dom.batchModalOverlay) {
        dom.batchModalOverlay.addEventListener('click', (e) => {
            if (e.target === dom.batchModalOverlay) closeBatchModal();
        });
    }
    dom.btnBatchClose.addEventListener('click', () => { dom.batchDashboard.style.display = 'none'; });

    // Medium click-to-edit
    dom.infoMedium.addEventListener('click', () => {
        if (!state.currentItem) return;
        dom.infoMediumSelect.value = state.currentItem.medium || '';
        dom.infoMedium.style.display = 'none';
        dom.infoMediumSelect.style.display = 'inline-block';
        dom.infoMediumSelect.focus();
    });

    dom.infoMediumSelect.addEventListener('change', async () => {
        if (!state.currentItem) return;
        const newMedium = dom.infoMediumSelect.value;
        try {
            const resp = await fetch(`${API}/tester/medium/${state.currentItem.id}`, {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ medium: newMedium }),
            });
            const data = await resp.json();
            if (data.ok) {
                state.currentItem.medium = newMedium || null;
                // If the DB ext changed (backend found the correct file), update locally
                if (data.backup_media_ext) {
                    state.currentItem.backup_media_ext = data.backup_media_ext;
                    state.currentItem.backup_url = data.backup_url;
                }
                updateInfoBar(state.currentItem);
                renderPreview(state.currentItem);
            }
        } catch (err) {
            console.error('Failed to update medium:', err);
        }
    });

    dom.infoMediumSelect.addEventListener('blur', () => {
        dom.infoMediumSelect.style.display = 'none';
        dom.infoMedium.style.display = '';
    });

    dom.btnPrev.addEventListener('click', () => navigate(-1));
    dom.btnNext.addEventListener('click', () => navigate(1));

    dom.btnOk.addEventListener('click', () => setStatus('ok'));
    dom.btnReview.addEventListener('click', () => setStatus('needs_review'));
    dom.btnBroken.addEventListener('click', () => setStatus('broken'));

    dom.btnNote.addEventListener('click', openNoteModal);
    dom.btnRefetch.addEventListener('click', refetchBackup);
    dom.btnRefetchConfirm.addEventListener('click', executeRefetch);
    dom.btnRefetchCancel.addEventListener('click', closeRefetchModal);
    document.getElementById('btn-patch').addEventListener('click', openPatchModal);
    document.getElementById('btn-patch-fetch').addEventListener('click', executePatchFetch);
    document.getElementById('btn-patch-close').addEventListener('click', closePatchModal);
    dom.btnCopyErrors.addEventListener('click', copyErrors);
    dom.btnClearErrors.addEventListener('click', clearConsole);
    dom.btnToggleConsole.addEventListener('click', toggleConsole);
    document.getElementById('btn-backup-log').addEventListener('click', generateBackupLog);
    clearConsole();

    // Search
    dom.searchInput.addEventListener('input', (e) => {
        clearTimeout(searchDebounce);
        searchDebounce = setTimeout(() => doSearch(e.target.value.trim()), 200);
    });
    dom.searchInput.addEventListener('keydown', handleSearchKeydown);
    // Close dropdown when clicking outside
    document.addEventListener('click', (e) => {
        if (!e.target.closest('.tester-search')) {
            dom.searchResults.classList.remove('visible');
        }
    });
    dom.btnSaveNote.addEventListener('click', saveNote);
    dom.btnCancelNote.addEventListener('click', closeNoteModal);
    dom.btnIpfsIssue.addEventListener('click', openIpfsIssueModal);
    dom.btnSaveIpfsIssue.addEventListener('click', saveIpfsIssue);
    dom.btnCancelIpfsIssue.addEventListener('click', closeIpfsIssueModal);

    // Report modal — opens a copy-ready template for GitHub issues or DMs.
    const btnReport = document.getElementById('btn-report');
    if (btnReport) btnReport.addEventListener('click', openReportModal);
    const btnReportCopy = document.getElementById('btn-report-copy');
    if (btnReportCopy) btnReportCopy.addEventListener('click', copyReportToClipboard);
    const btnReportGithub = document.getElementById('btn-report-github');
    if (btnReportGithub) btnReportGithub.addEventListener('click', openReportOnGitHub);
    const btnReportClose = document.getElementById('btn-report-close');
    if (btnReportClose) btnReportClose.addEventListener('click', closeReportModal);
    const reportOverlay = document.getElementById('report-modal');
    if (reportOverlay) {
        reportOverlay.addEventListener('click', (e) => {
            if (e.target === reportOverlay) closeReportModal();
        });
    }
    // Click the Discord handle to copy it to the clipboard — saves a step
    // since Discord usernames aren't a clickable link like X/Twitter.
    const discordSpan = document.querySelector('.report-modal-discord');
    if (discordSpan) {
        discordSpan.style.cursor = 'pointer';
        discordSpan.addEventListener('click', () => {
            navigator.clipboard.writeText('nemocake').then(() => {
                const orig = discordSpan.innerHTML;
                discordSpan.innerHTML = 'Copied: <code>nemocake</code>';
                setTimeout(() => { discordSpan.innerHTML = orig; }, 1500);
            }).catch(() => {});
        });
    }

    dom.skipReviewed.addEventListener('change', (e) => {
        state.skipReviewed = e.target.checked;
    });

});
