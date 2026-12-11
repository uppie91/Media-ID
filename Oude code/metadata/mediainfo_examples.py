"""
MEDIAINFO integration example: How to use the MEDIAINFO module for top-level media processing.

This demonstrates:
1. Setting up the MediaInfoResolver with an orchestrator
2. Resolving top-level media directories
3. Formatting and renaming directories with IMDb IDs

Usage scenario:
When a user drops a media directory (film or series) into the library,
this module determines its type, retrieves metadata via OMDB/TVDB/TMDB,
and returns a properly formatted directory name:
    Original: "The Inception"
    Resolved: "Inception (2010) {imdb-tt1375666}"
"""

import logging
import os
from pathlib import Path

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
log = logging.getLogger(__name__)


def example_resolve_top_level_media():
    """
    Example: Resolve top-level media directory and format its name.
    """
    from metadata.mediainfo import MediaInfoResolver
    from metadata.cache import TTLCache
    from metadata.orchestrator import MetadataOrchestrator
    from metadata.providers.tmdb import TMDbProvider
    from metadata.providers.omdb import OMDbProvider
    from metadata.providers.tvdb import TVDBProvider

    # Step 1: Initialize providers with credentials (from config.json)
    # In production, these would come from your config loading
    tmdb_provider = TMDbProvider()
    omdb_provider = OMDbProvider(api_key="your_omdb_key")
    tvdb_provider = TVDBProvider(api_key="your_tvdb_key")

    # Step 2: Create orchestrator and cache
    cache = TTLCache(ttl=3600, negative_ttl=300)
    orchestrator = MetadataOrchestrator(
        tmdb_provider=tmdb_provider,
        omdb_provider=omdb_provider,
        tvdb_provider=tvdb_provider,
        cache=cache,
    )

    # Step 3: Create resolver
    resolver = MediaInfoResolver(orchestrator=orchestrator, cache=cache)

    # Step 4: Resolve a directory
    test_directories = [
        r"\\NAS\Films\The Inception",
        r"\\NAS\Films\Inception (2010)",
        r"\\NAS\TVShows\Breaking Bad",
        r"\\NAS\TVShows\Breaking Bad (2008)",
    ]

    for directory_path in test_directories:
        log.info(f"\n{'='*60}")
        log.info(f"Processing: {directory_path}")
        log.info('='*60)

        result = resolver.resolve_media(
            directory_path=directory_path,
            # Optional: provide hints if known
            # title_hint="Inception",
            # year_hint=2010,
            # media_type="movie",  # or "series", or None for auto-detect
        )

        if result.success:
            log.info(f"✓ Success!")
            log.info(f"  Media Type:     {result.media_type}")
            log.info(f"  Title:          {result.title}")
            log.info(f"  Year:           {result.year}")
            log.info(f"  IMDb ID:        {result.imdb_id}")
            log.info(f"  Confidence:     {result.confidence}%")
            log.info(f"  Source:         {result.source}")
            log.info(f"  Formatted Name: {result.formatted_name}")

            # Step 5: Use the formatted name to rename the directory
            if result.formatted_name:
                new_name = result.formatted_name
                basename = os.path.basename(directory_path.rstrip(os.sep))
                if basename != new_name:
                    new_path = str(Path(directory_path).parent / new_name)
                    log.info(f"  Suggested rename: {basename} → {new_name}")
                    # In production: os.rename(directory_path, new_path)
        else:
            log.error(f"✗ Failed: {result.error_message}")
            if result.warnings:
                for warning in result.warnings:
                    log.warning(f"  - {warning}")


def example_batch_process_media():
    """
    Example: Process a batch of media directories (e.g., from a folder scan).
    """
    from metadata.mediainfo import MediaInfoResolver
    from metadata.cache import TTLCache
    from metadata.orchestrator import MetadataOrchestrator

    # Setup (abbreviated from full example above)
    cache = TTLCache(ttl=3600)
    orchestrator = MetadataOrchestrator(
        # ... initialize providers ...
    )
    resolver = MediaInfoResolver(orchestrator=orchestrator, cache=cache)

    # Scan a directory for immediate subdirectories
    media_root = r"\\NAS\Films"
    results = []

    if os.path.isdir(media_root):
        for item in os.listdir(media_root):
            item_path = os.path.join(media_root, item)
            if os.path.isdir(item_path):
                log.info(f"Resolving: {item}")
                result = resolver.resolve_media(item_path)
                results.append({
                    "original": item,
                    "result": result,
                })

    # Summarize
    log.info(f"\n{'='*60}")
    log.info(f"Batch Processing Summary")
    log.info('='*60)
    successful = sum(1 for r in results if r["result"].success)
    log.info(f"Total directories: {len(results)}")
    log.info(f"Successfully resolved: {successful}")
    log.info(f"Failed: {len(results) - successful}")

    for record in results:
        if record["result"].success:
            log.info(
                f"  ✓ {record['original']} → "
                f"{record['result'].formatted_name}"
            )
        else:
            log.error(
                f"  ✗ {record['original']}: {record['result'].error_message}"
            )


def example_import_into_project():
    """
    Example: How to import and use MEDIAINFO in your main application.
    """
    # In your main app file (e.g., app.py or main orchestrator):

    from metadata.mediainfo import MediaInfoResolver
    from metadata.cache import TTLCache
    from metadata.orchestrator import MetadataOrchestrator
    import json

    # Load config
    with open("config.json", "r") as f:
        config = json.load(f)

    # Initialize orchestrator with your providers
    # (assume you have a setup_providers() function)
    orchestrator = setup_providers(config)

    # Create resolver
    cache = TTLCache(ttl=3600, negative_ttl=300)
    mediainfo_resolver = MediaInfoResolver(
        orchestrator=orchestrator,
        cache=cache,
    )

    # Use in your main flow
    def process_new_media_directory(directory_path):
        """Main entry point for processing a new media directory."""
        result = mediainfo_resolver.resolve_media(
            directory_path=directory_path,
        )

        if result.success:
            # Rename directory
            new_path = str(
                Path(directory_path).parent / result.formatted_name
            )
            if directory_path != new_path:
                os.rename(directory_path, new_path)
                return new_path
            return directory_path
        else:
            # Log error for review
            log.error(
                f"Could not resolve {directory_path}: {result.error_message}"
            )
            return None


if __name__ == "__main__":
    # Uncomment to run examples (requires proper setup of credentials)
    # example_resolve_top_level_media()
    # example_batch_process_media()
    log.info("MEDIAINFO module integration examples")
    log.info("See function docstrings for usage patterns")
