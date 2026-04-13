"""
Setup Wizard — Interactive first-run configuration.

Creates .env file with user's API keys and wallet addresses,
initializes the database, and runs an initial wallet scan.
"""
import os

ENV_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), '.env')


def run_setup():
    print("=" * 50)
    print("  NFT Preservation Tool — Setup")
    print("=" * 50)
    print()

    # Check if .env already exists
    if os.path.exists(ENV_PATH):
        print(f"  .env file found at {ENV_PATH}")
        resp = input("  Overwrite existing config? (y/N): ").strip().lower()
        if resp != 'y':
            print("  Keeping existing config.")
            _run_scan_prompt()
            return

    print()
    print("  Step 1: Alchemy API Key")
    print("  Get a free key at https://www.alchemy.com/")
    alchemy_key = input("  Enter your Alchemy API key: ").strip()
    if not alchemy_key:
        print("  Warning: No Alchemy key provided. ETH scanning will not work.")

    print()
    print("  Step 2: Ethereum Wallet")
    print("  Enter your ETH wallet address (or comma-separated for multiple)")
    eth_wallet = input("  ETH address: ").strip()

    print()
    print("  Step 3: Tezos Wallet (optional)")
    print("  Enter your XTZ wallet address (or leave blank to skip)")
    xtz_wallet = input("  XTZ address: ").strip()

    print()
    print("  Step 4: Backup Directory")
    print("  Where should artwork files be stored? (default: ./backups)")
    backup_dir = input("  Backup dir: ").strip() or './backups'

    # Write .env
    lines = [
        f"ALCHEMY_API_KEY={alchemy_key}",
        f"WALLET_ETH={eth_wallet}",
        f"WALLET_XTZ={xtz_wallet}",
        f"BACKUP_DIR={backup_dir}",
    ]

    with open(ENV_PATH, 'w') as f:
        f.write('\n'.join(lines) + '\n')

    print()
    print(f"  Config saved to {ENV_PATH}")

    # Create backup directory
    if not os.path.isabs(backup_dir):
        backup_dir = os.path.join(os.path.dirname(ENV_PATH), backup_dir)
    os.makedirs(backup_dir, exist_ok=True)
    print(f"  Backup directory: {os.path.abspath(backup_dir)}")

    _run_scan_prompt()


def _run_scan_prompt():
    print()
    resp = input("  Run initial wallet scan now? (Y/n): ").strip().lower()
    if resp != 'n':
        # Reload config with new .env values
        from dotenv import load_dotenv
        load_dotenv(ENV_PATH, override=True)

        # Re-import config to pick up new values
        import importlib
        import backend.config
        importlib.reload(backend.config)

        from backend.services.wallet_scan import scan_all_wallets
        print()
        scan_all_wallets()

    print()
    print("  Setup complete! Next steps:")
    print("    python manage.py backfill-eth     Enrich ETH metadata")
    print("    python manage.py backfill-xtz     Enrich XTZ metadata")
    print("    python manage.py recompute-scores Compute preservation scores")
    print("    python manage.py serve            Launch the dashboard")
    print()
