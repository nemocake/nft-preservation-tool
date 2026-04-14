# Security & privacy

## The short version

This tool reads your public wallet address, fetches the metadata that on-chain NFTs already point to, downloads the artwork files, and saves everything to your own disk. It runs entirely on `localhost` (default port 5000; change with `PORT=xxxx` in `.env`). It never asks for a private key and it never signs anything. Nothing about your collection is uploaded to a third-party service.

## What this tool will never do

- Ask for a private key, seed phrase, or mnemonic
- Sign a message or a transaction
- Move or touch funds
- Open a port beyond `127.0.0.1`
- Send telemetry, analytics, or crash reports

## What actually leaves your machine

| Service | What it sees | Why |
|---------|--------------|-----|
| Alchemy | Your ETH wallet address | To fetch ETH NFT metadata and transfer history |
| TzKT | Your XTZ wallet address | To fetch XTZ NFT metadata |
| IPFS & Arweave gateways | Your IP and the specific artwork URLs | To download the art files |

These are the same services that see your requests whenever you view an NFT on OpenSea, Objkt, or Etherscan. You're not disclosing anything new by running this tool.

## Why local-first is the security story

- No account, no login, nothing to phish or breach.
- Your data never touches a cloud backend — it's just files on your disk.
- You can stop the tool, delete the database, or move everything to another machine at any time.

## Common-sense hygiene

- Don't commit `.env` — it holds your Alchemy API key. Already in `.gitignore`.
- Stop the dashboard (Ctrl+C) when you're not using it.
- Don't click links inside NFT descriptions you don't recognize.
- If your Alchemy key ever ends up somewhere public, rotate it at the Alchemy dashboard.

## For the extra cautious

If you run hardware-wallet signing software or a browser extension wallet on the same machine, you can add some extra margin: use a separate browser profile for the dashboard, generate a dedicated Alchemy API key just for this tool, and close the dashboard before approving transactions elsewhere. None of this is required for normal use — it's for people who want belt-and-suspenders.

## Reporting issues

If you find something that looks like a real security problem, please open a GitHub issue on the repo rather than posting publicly elsewhere.
