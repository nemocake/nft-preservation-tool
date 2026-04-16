# NFT Preservation Tool

A local-first tool for archiving your NFT collection. Scan your Ethereum and Tezos wallets, enrich each piece with on-chain metadata, download the actual artwork files to disk, rewrite HTML/JS art to run offline, and score every item on a five-factor preservation scale. Everything lives on your machine — your keys, your data, your art.

![NFT Preservation Tool dashboard](docs/dashboard.png)

## TL;DR

**What it does:** pulls your NFTs from Ethereum + Tezos, downloads the actual artwork to your disk, rewrites generative HTML pieces to play offline, and scores how preservation-safe each one is. No cloud. No accounts. Read-only — never asks for your seed phrase or signatures.

**Get started** (need Python 3.10+ and a free [Alchemy API key](https://www.alchemy.com/)):

```bash
git clone https://github.com/nemocake/nft-preservation-tool.git && cd nft-preservation-tool
python -m venv venv && source venv/bin/activate   # Windows: venv\Scripts\activate
pip install -r requirements.txt
python manage.py setup && python manage.py serve
```

`setup` will prompt for your Alchemy key + wallet addresses, then scan. `serve` opens the dashboard at <http://localhost:5000>. Next time, just double-click `start.bat` (Windows) or `start.command` (macOS/Linux) — no terminal needed.

The rest of this README is a deeper tour: full pipeline, scoring algorithm, configuration, troubleshooting.

## Who this is for

Collectors of on-chain art who want a real offline archive, not a marketplace view. If you own generative HTML pieces on fxhash, Art Blocks, Bright Moments, or onchfs — or you just want to know which of your NFTs are actually safe if the hosting service goes dark — this tool maps the risk and helps you fix it. ETH (ERC-721 + ERC-1155) and XTZ (FA2) today.

## Quick start

Windows:

```bat
git clone https://github.com/nemocake/nft-preservation-tool.git
cd nft-preservation-tool
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
python manage.py setup
python manage.py serve
```

macOS / Linux:

```bash
git clone https://github.com/nemocake/nft-preservation-tool.git
cd nft-preservation-tool
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python manage.py setup
python manage.py serve
```

`setup` asks for an [Alchemy API key](https://www.alchemy.com/) (free tier is fine) and your wallet address(es), writes a `.env`, and runs an initial scan. `serve` launches the dashboard at http://localhost:5000 by default. If port 5000 is already taken on your machine, set `PORT=5055` (or any free port) in `.env` and the dashboard will move with it.

### One-click start (after first install)

Once `pip install` and `python manage.py setup` have run once, you don't need the terminal again. Pick the launcher for your OS and double-click:

- **Windows:** double-click `start.bat`. For a persistent shortcut, run `create_shortcut.ps1` once — it drops an icon on your desktop that launches the tool directly.
- **macOS:** double-click `start.command`. First time only, macOS may prompt you via Gatekeeper (*System Settings → Privacy & Security*); if it blocks you silently, run `xattr -d com.apple.quarantine start.command` in Terminal once.
- **Linux / any shell:** `./start.command` also works from a terminal.

Each launcher:

1. Auto-activates the local `venv/` if present.
2. Boots the Flask server on port `5000` (or your `.env` `PORT`).
3. **Automatically opens your default browser** to the dashboard — about 1.5s after the server binds the port, so the first page load is ready. Set `NO_OPEN_BROWSER=1` in `.env` to suppress this if you prefer to navigate manually.

Close the terminal window (or `Ctrl+C` inside it) to stop the server.

## What you'll see after setup

- **Immediately**: every NFT your wallet has ever received, with names, artists where we can resolve them, platform tags, and the raw `token_uri`. Preservation scores start low because nothing has been enriched or backed up yet.
- **After `backfill-eth` / `backfill-xtz`**: metadata filled in (descriptions, media URLs, editions), platform and medium auto-classified, durability scores populated based on whether storage is on-chain, Arweave, IPFS, or plain HTTPS.
- **After `download-backups` + `localize-deps`**: artwork files living under `backups/`, HTML pieces with their JS dependencies rewritten to local paths. Preservation scores jump into the 80s–100s for pieces you've fully archived.

Setup is non-blocking — you don't need to run the whole pipeline before browsing. Layer on enrichment and backups as you go.

![First-visit onboarding panel](docs/onboarding.png)

*The onboarding panel auto-opens on first visit and explains the two-step workflow. The floating ⓘ About button in the bottom-left re-opens it any time.*

## The full pipeline

Each command is idempotent and safe to re-run. `--limit N` caps work, `--dry-run` previews without writing, `--force` re-processes already-complete items.

| Step | Command | What it does |
|------|---------|--------------|
| 1 | `scan-wallet [--skip-prices]` | Pull NFT inbound transfers for every configured wallet (Alchemy for ETH, TzKT for XTZ), upsert into SQLite, fetch acquisition prices. |
| 2 | `backfill-eth [--limit N] [--force]` | Hydrate token URIs and metadata via Alchemy's `getNFTMetadata`. Then auto-classify platform (fxhash, Art Blocks, Foundation, etc.) and medium (image, video, HTML, 3D). |
| 3 | `backfill-xtz [--limit N] [--force]` | Same, via TzKT. Includes `tezos-storage://` resolution for on-chain references. |
| 4 | `init-backups` | Create a folder per NFT under `backups/` and drop a `token_uri.json` sidecar. Gives you the folder structure before any large downloads. |
| 5 | `download-backups [--limit N] [--dry-run] [--missing-media]` | Download the actual artwork (image, animation, HTML). Falls back across five IPFS gateways, handles Arweave and `data:` URIs, respects size and rate limits. `--missing-media` narrows to items that have a folder but no artwork file yet — useful for targeted retries. |
| 6 | `download-html [--dry-run] [--limit N]` | For software/generative pieces, fetch the rendered HTML specifically (separate from the image thumbnail). |
| 7 | `localize-deps [--dry-run] [--limit N]` | Walk every downloaded HTML file, pull down external JS/CSS/font dependencies (p5.js, Three.js, CDN scripts, etc.), and rewrite the tags to local paths. This is what makes art truly offline-playable. |
| 8 | `inject-seeds [--dry-run]` | For fxhash pieces, inject the on-chain iteration hash so the art regenerates identically offline. |
| 9 | `fix-root-deps [--dry-run] [--limit N]` | Rewrite root-relative asset paths (`/assets/foo.js`) so backups work when opened outside a webserver. |
| 10 | `scan-backups` | Reconcile the on-disk `backups/` tree with the database. Recognizes both tool-native folders and imported [ClubNFT](https://clubnft.com/) exports. |
| 11 | `recompute-scores` | Recalculate preservation scores for every item. |
| – | `stats` | One-screen summary of the collection. |
| – | `backup-log` | Write a human-readable `BACKUP_LOG.txt` of per-item backup status. |
| – | `serve` | Launch the dashboard. |

Generative art pipeline for HTML/software pieces is effectively: `download-html` → `localize-deps` → `fix-root-deps` → `inject-seeds` (fxhash only) → `recompute-scores`.

![Backup Tester split view](docs/backup-tester.png)

*The Backup Tester shows each piece in a four-panel split view — rendered artwork, thumbnail, on-chain metadata, and the actual files in the backup folder — with keyboard-driven approve / review / broken flags plus Re-fetch, Patch, and IPFS Issue controls for fixing anything that didn't land cleanly.*

### Report a token

Every piece in the Backup Tester has a **Report** button in the bottom action row. Clicking it opens a pre-filled template with the token's on-chain identity (name, chain, contract, token ID, platform, URIs) and the current console output — exactly the context needed to diagnose a broken fetch.

From the modal you can:

- **Copy to clipboard** — paste into Discord, email, or anywhere you want to share the diagnosis.
- **Open GitHub issue** — launches a new issue on this repo with the body pre-populated; you just tweak the *Issue* and *Additional context* sections, hit Submit, and you're done.
- **Reach out directly** — the modal links my X/Twitter (**[@nemocake](https://www.x.com/DlSPUTED)**) and my Discord handle (`nemocake`, click-to-copy) in the same place.

Real reports are the fastest way the fetch pipeline improves. If a piece renders blank, throws a weird error, or pulls the wrong metadata — send it. Nine times out of ten the fix is a small heuristic tweak that benefits every future user's scan of the same contract.

## Preservation scoring

Each artwork gets a 0–100 score derived from five factors. Raw total is out of 99, scaled to 100.

| Factor | Weight | Signal |
|--------|--------|--------|
| **Storage durability** | 40 pts | Where the token URI and media live. On-chain > Arweave > IPFS > HTTPS. A centralized `token_uri` caps the whole score (weakest-link penalty). |
| **Local backup** | 25 pts | Full media on disk (25), metadata-only folder (10), HTML-index match only (5), nothing (0). |
| **Metadata completeness** | 14 pts | 10 on-chain fields: name, artist, contract, token ID, chain, platform, medium, description, token URI, render URL. Excludes acquisition date/price (our data, not the chain's) and edition (rarely reliably exposed). |
| **Media accessibility** | 15 pts | Local file (15), URL that should resolve (10), nothing (0). |
| **Custody** | 5 pts | In a configured `VAULT_*` address (5), held externally (2), burned (1), unknown (0). |

A score in the 90s means on-chain or Arweave storage + a local backup + full metadata + in your vault. A score in the 20s means a centralized `token_uri` with no backup — the piece could disappear overnight if the hosting service goes down.

## Configuration

All settings live in `.env` (copy from `.env.example`, or let `setup` build it for you):

**Required**
- `ALCHEMY_API_KEY` — free at [alchemy.com](https://www.alchemy.com/); used for all Ethereum calls.
- `WALLET_ETH` — your Ethereum wallet address(es), comma-separated for multiple.

**Optional**
- `WALLET_XTZ` — Tezos address(es). Omit if you have no Tezos NFTs (no API key needed for TzKT).
- `VAULT_ETH`, `VAULT_XTZ` — long-term storage / cold wallets. Items held in these addresses get full custody credit.
- `BACKUP_DIR` — where to store artwork files on disk. Defaults to `./backups`.
- `COLLECTION_DIR` — override for a pre-organized ClubNFT export tree. Defaults to `BACKUP_DIR`.
- `PORT` — dashboard port. Defaults to `5000`. Set this if another service on your machine (often another dev server) is already using 5000.

The SQLite database lives at `backend/data/collection.db` and is created on first run.

## Verifying file-level CIDs

Every time the tool saves a file into a backup folder — the artwork, its thumbnail, a localized dependency, an IPFS-sourced asset, a patched HTML — it appends an entry to that folder's `ipfs_manifest.json` recording where the bytes came from. If the source was IPFS, the entry captures the CID.

That lets you (or any future collector) re-pin the files locally and confirm the CIDs still match what was on-chain. With a running IPFS node (`ipfs daemon`), the check for any file marked pinnable in the manifest is:

```
ipfs add --only-hash --cid-version=0 <pristine_path>
```

The output should match `source_cid` from the manifest entry. If it does, the bytes are pristine and you can safely re-pin to any IPFS service.

Each entry also records a `pristine_path` — for files the tool patched (e.g. HTML we injected a seed or CDN rewrite into), the pristine path points at the `.bak` snapshot taken before the first mutation. Re-pin the `.bak`, not the live file, to reproduce the original CID.

**Note on folder-style pieces.** Some NFTs are deployed to IPFS as a folder of files rather than a single file — common for HTML art with separate JS, CSS, and fonts. Each individual file inside still reproduces its own CID, but reproducing the wrapper folder's CID requires identical filenames, no sidecar files, and no added deps. The tool adds `token_uri.json`, `BACKUP_NOTE.md`, and `ipfs_manifest.json` alongside the artwork, and may rename the main HTML. So file-level CIDs verify cleanly; the folder CID does not out of the box. A future release may add an optional pristine-folder mirror that makes folder-level re-pinning a one-step operation.

## Optional: IPFS Kubo for rescue

When public IPFS gateways all fail for a given CID, you can fall back to a local IPFS node. Install [Kubo](https://docs.ipfs.tech/install/command-line/), run `ipfs daemon` in a separate terminal, then:

```
python manage.py kubo check
python manage.py kubo fetch <CID>
python manage.py kubo rescue <item_id> [--type thumb|art]
python manage.py kubo rescue-all [--limit N]
```

This is the last-resort recovery path for CIDs that aren't pinned on any public gateway.

## Data model

Three tables in SQLite (`backend/services/schema.sql`):

- **`nfts`** — one row per NFT, keyed on `(contract_address, token_id, chain)`. Stores identity, metadata, acquisition history, backup status, preservation score, and custody info. `acquired_by_wallet` records which of your wallets received the token; `owner_address` tracks current ownership separately.
- **`unmatched_backups`** — folders on disk that couldn't be matched to any NFT row, including a spam quarantine.
- **`wallets`** — optional DB-side wallet registry (separate from `.env`), used by some routes.
- **`import_log`** — audit trail of every scan / backfill / download run.

## Architecture

The interesting code is under `backend/services/`:

- **`wallet_scan.py`, `ethereum.py`, `tezos.py`** — pull inbound NFT transfers from chain APIs.
- **`backfill_metadata.py`** — hydrate token URIs, image/animation URLs, platform, medium.
- **`backup_download.py`, `fetch/`** — IPFS/Arweave resolution, download with fallback, MIME detection.
- **`fetch/pipeline.py`, `offline_backup.py`, `fetch/localize.py`** — HTML dependency crawling, rewriting to local paths, fxhash seed injection, Bright Moments inline-IPFS fixes.
- **`preservation_v2.py`** — the five-factor scoring algorithm.
- **`import_clubnft.py`** — reconcile on-disk backup folders with the database.
- **`onchfs_resolver.py`, `price_service.py`, `image_service.py`** — specialized fetchers.

The web dashboard is under `backend/routes/` (Flask blueprints) + `frontend/` (plain HTML/JS, no build step).

## Tech stack

- **Backend**: Python 3.10+, Flask, SQLite. No ORM.
- **Frontend**: vanilla HTML / CSS / JS with bundled DOS-style fonts. No npm, no Node, no build step.
- **APIs**: Alchemy (Ethereum metadata + transfers), TzKT (Tezos, no key required), public IPFS gateway chain, Arweave gateway, optional Etherscan for richer price data, optional local Kubo node for rescue.
- **Storage**: SQLite for structured data, plain files on disk for artwork.

## Troubleshooting

- **"No wallets configured"** — your `.env` is missing `WALLET_ETH` or the address didn't parse. Re-run `python manage.py setup` or edit the file by hand.
- **ETH scan returns nothing** — check `ALCHEMY_API_KEY` is a valid Alchemy key for mainnet (not a Polygon/Base key). The free tier is fine; check your dashboard rate limits if scans hang.
- **IPFS downloads keep failing** — the tool already tries five public gateways with fallback. If a specific CID is hot-rate-limited everywhere, spin up a local Kubo daemon (see above) and re-run `download-backups`.
- **HTML art still shows errors offline** — run `localize-deps` and `fix-root-deps`. For fxhash pieces, also run `inject-seeds`. Check the per-item review panel in `tester.html` for specific missing assets.
- **Dashboard loads blank** — `backend/data/collection.db` doesn't exist yet. Any `python manage.py` invocation creates it.
- **macOS: "start.command cannot be opened"** — Gatekeeper is blocking the script. One-time fix: `xattr -d com.apple.quarantine start.command`, then double-click again.
- **macOS: "Open Folder" button in the dashboard does nothing** — make sure you're on the latest commit (the cross-platform fix uses `open` on macOS and `xdg-open` on Linux; the original shipped as Windows-only).

## Security & privacy

- This tool never asks for private keys, seed phrases, or signatures.
- Everything runs on your machine at `localhost:5000` (default port; change with `PORT` in `.env`) — no cloud, no telemetry.
- Your Alchemy API key and collection database stay in the project folder.

See [SECURITY.md](./SECURITY.md) for the full trust model.

## Updating the tool

The tool moves often — fixes to fetch/scan/classifier land regularly. The dashboard checks GitHub on load and shows a `● N commits behind` indicator in the onboarding modal (plus a small dot on the floating **ⓘ About** button) when a newer version is available.

Two update paths:

**Easy:** run from the project folder:

```
python manage.py update
```

This:

1. Refuses to run if you have uncommitted changes to tracked files.
2. Snapshots `.env` and `backend/data/collection.db` to `.backups/pre-update-<timestamp>/`.
3. Runs `git pull --ff-only`.
4. Runs `pip install -q -r requirements.txt` to pick up any new deps.
5. Prints the git changelog and a rollback command.

**Manual:** same thing, by hand — `git pull && pip install -r requirements.txt`.

After updating, restart the Flask server (`Ctrl+C` + `python manage.py serve`, or just double-click `start.bat` / `start.command` again).

### Your data stays local across updates

Everything user-owned is already gitignored, so `git pull` cannot touch it:

- `.env` (API keys + wallet addresses)
- `backend/data/collection.db` (your scan + review data)
- `backups/` (downloaded art files)
- `venv/` (your Python environment)

On top of that, `init_db()` takes a daily snapshot of the database to `backend/data/collection.db.bak-<YYYYMMDD>` before any schema migrations run (keeps the last 5). And `manage.py update` snapshots `.env` + the DB before every pull. So there are always multiple rollback points available.

**Rollback example** — the update's summary prints these commands verbatim, but for reference:

```
git reset --hard <previous-commit>
cp .backups/pre-update-<timestamp>/collection.db backend/data/
cp .backups/pre-update-<timestamp>/.env .env
```

## License

MIT. See [LICENSE](./LICENSE).
