# Zotero Journal Abbreviation Normalizer

A Python tool that automatically normalizes journal abbreviations in your Zotero library using the official NLM (National Library of Medicine) Catalog.

## Features

-   **Automatic Lookup**: Fetches official ISO abbreviations from PubMed/NLM.
-   **Smart Matching**: Prioritizes ISSN for accuracy, falls back to loose title matching.
-   **Interactive Setup**: Easy-to-use wizard for selecting Groups or Collections.
-   **URL Support**: Paste Zotero URLs directly to target specific collections.
-   **Safety First**:
    -   **Dry Run Mode**: See exactly what will change before applying updates.
    -   **Interactive Apply**: Review planned changes and apply them instantly with a single keypress.
-   **Detailed Reporting**: Generates a report with direct NLM links for any journals that couldn't be found.

## Setup

### 1. Installation

Ensure you have [uv](https://github.com/astral-sh/uv) installed (or use standard pip).

```bash
# Clone the repository
git clone <your-repo-url>
cd zotero_abbreviations_NLM

# Install dependencies
uv sync
```

### 2. Configuration

1.  Copy the example environment file:
    ```bash
    cp .env.example .env
    ```
2.  Open `.env` and fill in your details:
    *   `ZOTERO_API_KEY`: Create a key at [zotero.org/settings/keys](https://www.zotero.org/settings/keys). Give it **Read/Write** access.
    *   `ZOTERO_USER_ID`: Find this at [zotero.org/settings/keys](https://www.zotero.org/settings/keys) (next to "Your UserID").
    *   `EMAIL`: Your email address (required by NLM/PubMed API policy).
    *   `PUBMED_API_KEY`: (Optional) Get one from NCBI settings for higher rate limits.

## Usage

### Interactive Mode (Recommended)

Simply run the script without arguments:

```bash
uv run normalize_journals.py
```

Follow the prompts to:
1.  Select **Personal Collection**, **Shared Group**, or **Entire Library**.
2.  Paste a Zotero URL (e.g., `https://www.zotero.org/groups/12345/my-group/library`).
3.  Choose whether to run a **Dry Run** (simulated) or apply changes live.

### Command Line Flags

For advanced users or automation:

```bash
# Personal Library (Dry Run)
uv run normalize_journals.py --all --dry-run

# Specific Collection
uv run normalize_journals.py --collection <COLLECTION_KEY> --dry-run

# Shared Group Library
uv run normalize_journals.py --group-id <GROUP_ID> --dry-run
```

## Troubleshooting

### Missing Abbreviations
If the script cannot find an abbreviation, it will print a report at the end with direct links to the NLM Catalog. Use these links to manually verify if an abbreviation exists for that journal.

### "Rate Limit Scceeded"
The script respects NLM rate limits (3 requests/sec without key, 10/sec with key). If you see slowdowns, add a `PUBMED_API_KEY` to your `.env`.
