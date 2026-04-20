# Dev Branch — Active Improvements

This branch holds work-in-progress features and fixes that aren't ready for `main` yet. Use at your own risk — behavior may change between commits, and the DB schema or manifest formats could be adjusted in place.

## Recent work

### IPFS re-pin manifest (`90f4ef5`)
- Each backup folder now writes an `ipfs_manifest.json` that records the CID for every file pulled from IPFS plus how it got there (initial fetch, crawl, manifest pass, patch-fetch, etc.).
- Gives per-file provenance so future `re-pin` / verify passes can check content hashes and re-fetch only what drifted.

### Broader fetch asset discovery (`32bcd3c`)
Two gaps in the initial-fetch scanner were forcing users to click **Patch** after every refetch. Closed both:

1. **`fetch('./x')`, `new Audio('./x')`, `.src = './x'`** — these patterns (and backtick-string variants) are now part of `_RELATIVE_ASSET_RE` in `backend/services/fetch/assets.py`. Runtime data loads like `await fetch('./tiles/sprites.json')` are caught on the first pass.
2. **JSON manifests** — added `download_manifest_assets()`, a new pipeline step after the IPFS crawl. It walks the backup folder for `.json` files, extracts string values that look like relative asset paths (based on known extensions), and fetches any that aren't local yet.
   - Skips `metadata.json`, `token_uri.json`, and `ipfs_manifest.json` (our own files, not asset manifests).
   - Paths are resolved relative to the manifest's own directory, so `tiles/sprites.json` listing `"BC/foo.png"` correctly maps to `tiles/BC/foo.png`.
   - Template variables (`${...}`, `{{...}}`) are filtered out to avoid wasted IPFS requests.

Verified end-to-end on nullMachines #82 (contract `0xf312d72391144d3a95eaab07a991d2b1b45244ae`, token `81`): a fresh wipe + single refetch pulls all 141 tile PNGs across 18 subdirectories. Previously this required a manual batch-download script.

## Known gaps / in progress

- **Dynamic fetch calls** like `fetch(jsonSrc)` where `jsonSrc` is a runtime variable still can't be statically discovered. They get caught transitively when the caller passes a literal path (the common case), but obfuscated or fully dynamic loads need a different approach (maybe a light headless-browser scan).
- **Template-literal paths** (`fetch(\`./data/${id}.json\`)`) are skipped entirely for now. If these appear in the wild we'd need to substitute known values (token id, hash) into the template before fetching.
- **Manifest extension list** (`_MANIFEST_EXTS` in `assets.py`) is finite. If a piece references an extension we don't recognize, those entries are ignored.

## Testing

- Add a new NFT through the DB directly or via `python manage.py scan-wallet`.
- Run `python manage.py backfill-eth` to populate token_uri + metadata URLs.
- Open the tester at `http://localhost:5000/tester`, find the piece, click **Re-fetch**.
- Watch the console for `Manifest pass: N additional file(s)` to confirm the new step ran.
- Open in a standalone window (some iframe-hostile pieces don't render in the tester's sandbox).
