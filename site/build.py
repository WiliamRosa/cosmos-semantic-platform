"""Build the Cosmos Data&AI website (cosmosdata.ai) into site/dist.

The pages live in site/src: the company home (/), Cosmos Semantic (/semantic/) and CosmosProof
(/proof/). Cosmos Semantic media and logos are copied from where the repository already keeps them
(docs/assets, the published LinkedIn posts and marketing/brand), so nothing is committed twice.
CosmosProof lives in its own repository; its logo and app screenshots are copied into
site/media/cosmosproof from there (brand/ and deploy/azure/marketplace/screenshots/).

Usage: python site/build.py
"""

from __future__ import annotations

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "site" / "src"
DIST = ROOT / "site" / "dist"
POSTS = ROOT / "marketing" / "linkedin" / "posts"
BRAND = ROOT / "marketing" / "brand"
MEDIA_DIR = ROOT / "site" / "media"
PROOF = MEDIA_DIR / "cosmosproof"

# Published path under dist/ -> logo file; the logo's single source is marketing/brand.
LOGOS = {
    "favicon.svg": BRAND / "cosmos-semantic-icon.svg",
    "assets/apple-touch-icon.png": BRAND / "png" / "cosmos-semantic-icon-180.png",
    "assets/logo-horizontal-dark.svg": BRAND / "cosmos-semantic-horizontal-dark.svg",
}

# Published path under dist/assets -> source in the repository.
MEDIA = {
    "social-preview.png": ROOT / "docs" / "assets" / "social-preview.png",
    # Current console, captured from the live demo by site/media/capture.py.
    "console-overview.png": MEDIA_DIR / "console-overview.png",
    "console-answer.png": MEDIA_DIR / "console-answer.png",
    "console-process.png": MEDIA_DIR / "console-process.png",
    "console-demo.mp4": MEDIA_DIR / "console-demo.mp4",
    # Azure Marketplace deploy walkthrough, recorded on a real deployment of the published offer.
    "azure-deploy.mp4": MEDIA_DIR / "azure-deploy.mp4",
    "azure-deploy.en.vtt": MEDIA_DIR / "azure-deploy.en.vtt",
    "azure-deploy-poster.jpg": MEDIA_DIR / "azure-deploy-poster.jpg",
    # CosmosProof: logo and app screenshots from the CosmosProof repository.
    "cosmosproof/logo-horizontal-dark.svg": PROOF / "cosmosproof-horizontal-dark.svg",
    "cosmosproof/icon.svg": PROOF / "cosmosproof-icon.svg",
    "cosmosproof/icon-180.png": PROOF / "cosmosproof-icon-180.png",
    **{
        f"cosmosproof/{name}": PROOF / name
        for name in (
            "01-overview.png",
            "02-findings-evidence.png",
            "03-overview-dark.png",
            "04-resources.png",
            "05-connections.png",
        )
    },
    # As published on LinkedIn.
    "cosmos-semantic-carousel.pdf": POSTS / "2026-11-20-carousel" / "cosmos-semantic-carousel.pdf",
    "walkthrough.mp4": POSTS / "2026-11-20-walkthrough" / "cosmos-semantic-walkthrough.mp4",
}


def main() -> None:
    # Empty dist/ instead of deleting it: on Windows an editor or shell holding the folder open
    # blocks removing the folder itself, but not its contents.
    DIST.mkdir(exist_ok=True)
    for entry in DIST.iterdir():
        shutil.rmtree(entry) if entry.is_dir() else entry.unlink()
    shutil.copytree(SRC, DIST, dirs_exist_ok=True)

    assets = DIST / "assets"
    assets.mkdir(exist_ok=True)
    sources = list(MEDIA.values()) + list(LOGOS.values())
    missing = [str(path.relative_to(ROOT)) for path in sources if not path.is_file()]
    if missing:
        raise SystemExit("missing media: " + ", ".join(missing))
    for name, path in MEDIA.items():
        (assets / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, assets / name)
    for name, path in LOGOS.items():
        shutil.copy2(path, DIST / name)

    size = sum(f.stat().st_size for f in DIST.rglob("*") if f.is_file())
    print(f"built {DIST.relative_to(ROOT)} ({size / 1_000_000:.1f} MB)")


if __name__ == "__main__":
    main()
