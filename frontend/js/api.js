/**
 * NFT Preservation Tool - API Client
 * Handles all communication with the Flask backend
 */

const API_BASE = `${window.location.origin}/api`;

const api = {
    /**
     * Fetch single NFT metadata
     */
    async fetchSingleNFT(network, contract, tokenId) {
        const response = await fetch(`${API_BASE}/nft/${network}/${contract}/${tokenId}`);
        if (!response.ok) {
            const error = await response.json();
            throw new Error(error.error || 'Failed to fetch NFT metadata');
        }
        return response.json();
    },

    /**
     * Fetch NFTs from a wallet
     */
    async fetchWalletNFTs(network, address, apiKey, historical = false) {
        const response = await fetch(`${API_BASE}/wallet/fetch`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                network,
                address,
                api_key: apiKey,
                historical
            })
        });
        if (!response.ok) {
            const error = await response.json();
            throw new Error(error.error || 'Failed to fetch wallet NFTs');
        }
        return response.json();
    },

    /**
     * Enrich NFTs with metadata and prices
     */
    async enrichNFTs(nfts, apiKey) {
        const response = await fetch(`${API_BASE}/wallet/enrich`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                nfts,
                api_key: apiKey
            })
        });
        if (!response.ok) {
            const error = await response.json();
            throw new Error(error.error || 'Failed to enrich NFTs');
        }
        return response.json();
    },

    /**
     * Export NFTs to CSV
     */
    async exportCSV(nfts, network) {
        const response = await fetch(`${API_BASE}/wallet/export`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ nfts, network })
        });
        if (!response.ok) {
            throw new Error('Failed to export CSV');
        }
        return response.blob();
    },

    /**
     * Proxy image through backend (returns base64 data URL)
     */
    async proxyImage(url, cachedUrl = '') {
        const params = new URLSearchParams();
        if (url) params.append('url', url);
        if (cachedUrl) params.append('cached_url', cachedUrl);

        const response = await fetch(`${API_BASE}/proxy/image?${params}`);
        if (!response.ok) {
            return null;
        }
        const data = await response.json();
        return data.success ? data.data : null;
    },

    /**
     * Get raw proxied image URL (for img src)
     */
    getProxyImageUrl(url, cachedUrl = '') {
        const params = new URLSearchParams();
        if (url) params.append('url', url);
        if (cachedUrl) params.append('cached_url', cachedUrl);
        return `${API_BASE}/proxy/image/raw?${params}`;
    },

    /**
     * Fetch ETH transaction price
     */
    async fetchEthPrice(txHash, wallet = '') {
        const params = wallet ? `?wallet=${wallet}` : '';
        const response = await fetch(`${API_BASE}/proxy/eth-price/${txHash}${params}`);
        if (!response.ok) {
            return { crypto_amount: 'N/A', usd_amount: 'N/A' };
        }
        return response.json();
    },

    /**
     * Fetch XTZ transaction price
     */
    async fetchCandidates(nfts, apiKey, timeWindow = 24) {
        const response = await fetch(`${API_BASE}/wallet/candidates`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                nfts,
                api_key: apiKey,
                time_window: timeWindow
            })
        });
        if (!response.ok) {
            const error = await response.json();
            throw new Error(error.error || 'Failed to fetch candidates');
        }
        return response.json();
    },

    /**
     * Fetch collection metadata (legacy)
     */
    async fetchCollection() {
        const response = await fetch(`${API_BASE}/collection/`);
        if (!response.ok) {
            throw new Error('Failed to fetch collection data');
        }
        return response.json();
    },

    /**
     * Fetch DB-backed collection (paginated, filterable)
     */
    async fetchDBCollection(params = {}) {
        const qs = new URLSearchParams(params);
        const response = await fetch(`${API_BASE}/db/collection?${qs}`);
        if (!response.ok) {
            throw new Error('Failed to fetch collection');
        }
        return response.json();
    },

    async fetchDBItem(id) {
        const response = await fetch(`${API_BASE}/db/collection/${id}`);
        if (!response.ok) {
            throw new Error('Item not found');
        }
        return response.json();
    },

    async fetchDBStats() {
        const response = await fetch(`${API_BASE}/db/stats`);
        if (!response.ok) {
            throw new Error('Failed to fetch stats');
        }
        return response.json();
    },

    async fetchDBArtists() {
        const response = await fetch(`${API_BASE}/db/artists`);
        if (!response.ok) return [];
        return response.json();
    },

    async fetchDBPlatforms() {
        const response = await fetch(`${API_BASE}/db/platforms`);
        if (!response.ok) return [];
        return response.json();
    },

    async fetchDBGaps() {
        const response = await fetch(`${API_BASE}/db/gaps`);
        if (!response.ok) return {};
        return response.json();
    },

    async triggerImport(source, params = {}) {
        const qs = new URLSearchParams(params);
        const response = await fetch(`${API_BASE}/db/import/${source}?${qs}`, { method: 'POST' });
        if (!response.ok) {
            const err = await response.json();
            throw new Error(err.error || 'Import failed');
        }
        return response.json();
    },

    async triggerBackfillEth(apiKey) {
        const response = await fetch(`${API_BASE}/db/import/backfill-eth`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ api_key: apiKey })
        });
        if (!response.ok) {
            const err = await response.json();
            throw new Error(err.error || 'ETH backfill failed');
        }
        return response.json();
    },

    async triggerDownloadBackups() {
        const response = await fetch(`${API_BASE}/db/import/download-backups`, { method: 'POST' });
        if (!response.ok) {
            const err = await response.json();
            throw new Error(err.error || 'Download failed');
        }
        return response.json();
    },

    async triggerBackfillXtz() {
        const response = await fetch(`${API_BASE}/db/import/backfill-xtz`, { method: 'POST' });
        if (!response.ok) {
            const err = await response.json();
            throw new Error(err.error || 'XTZ backfill failed');
        }
        return response.json();
    },

    async triggerRecomputeScores() {
        const response = await fetch(`${API_BASE}/db/recompute-scores`, { method: 'POST' });
        if (!response.ok) throw new Error('Recompute failed');
        return response.json();
    },

    getMediaUrl(id) {
        return `${API_BASE}/db/collection/${id}/media`;
    },

    async fetchValuation(params = {}) {
        const qs = new URLSearchParams(params);
        const response = await fetch(`${API_BASE}/db/valuation?${qs}`);
        if (!response.ok) throw new Error('Failed to fetch valuation');
        return response.json();
    },

    async fetchXtzPrice(blockLevel, wallet = '', timestamp = '') {
        const params = new URLSearchParams();
        if (wallet) params.append('wallet', wallet);
        if (timestamp) params.append('timestamp', timestamp);
        const response = await fetch(`${API_BASE}/proxy/xtz-price/${blockLevel}?${params}`);
        if (!response.ok) {
            return { crypto_amount: 'N/A', usd_amount: 'N/A', op_hash: null };
        }
        return response.json();
    }
};
