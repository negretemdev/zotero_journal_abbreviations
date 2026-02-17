import os
import time
import logging
import argparse
import requests
import re
import urllib.parse
from dotenv import load_dotenv
from typing import Optional, Dict, List, Any


# Configure logging
def setup_logging(dry_run: bool):
    log_format = "%(asctime)s - %(levelname)s - %(message)s"
    logging.basicConfig(level=logging.INFO, format=log_format)
    if dry_run:
        logging.info("DRY RUN MODE: No changes will be made to Zotero.")


class ZoteroClient:
    BASE_URL = "https://api.zotero.org"

    def __init__(self, api_key: str, user_id: str, group_id: Optional[str] = None):
        self.api_key = api_key
        self.user_id = user_id
        self.group_id = group_id
        self.headers = {"Zotero-API-Key": api_key, "Content-Type": "application/json"}
        self.session = requests.Session()
        self.session.headers.update(self.headers)

        if group_id:
            self.base_api_url = f"{self.BASE_URL}/groups/{group_id}"
        else:
            self.base_api_url = f"{self.BASE_URL}/users/{user_id}"

    def fetch_items(
        self, limit: int = 100, collection_key: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """Fetch journalArticle items from Zotero library, up to 'limit' items."""
        items = []
        start = 0
        batch_size = 100

        while len(items) < limit:
            # Adjust batch size for the last request if near limit
            current_limit = min(batch_size, limit - len(items))

            params = {
                "itemType": "journalArticle",
                "limit": current_limit,
                "start": start,
            }
            if collection_key:
                url = f"{self.base_api_url}/collections/{collection_key}/items"
            else:
                url = f"{self.base_api_url}/items"

            try:
                response = self.session.get(url, params=params)
                response.raise_for_status()
                batch = response.json()

                if not batch:
                    break

                items.extend(batch)
                start += len(batch)
                logging.info(f"Fetched {len(items)} items so far...")

                if len(batch) < current_limit:
                    # Less items returned than requested means end of collection
                    break

                time.sleep(1)  # Respect Zotero rate limits
            except requests.exceptions.RequestException as e:
                logging.error(f"Failed to fetch items from Zotero: {e}")
                break
        return items

    def update_item(
        self, item_key: str, item_version: int, journal_abbrev: str
    ) -> bool:
        """Update the journalAbbreviation field for a specific item."""
        url = f"{self.base_api_url}/items/{item_key}"
        headers = self.headers.copy()
        headers["If-Unmodified-Since-Version"] = str(item_version)

        data = {"journalAbbreviation": journal_abbrev}

        try:
            response = self.session.patch(
                url, headers=headers, json=data
            )  # Using PATCH for partial update if supported, else PUT
            response.raise_for_status()
            return True
        except requests.exceptions.RequestException as e:
            logging.error(f"Failed to update item {item_key}: {e}")
            return False


class PubMedClient:
    ESEARCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
    ESUMMARY_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"

    def __init__(self, email: Optional[str] = None, api_key: Optional[str] = None):
        self.params = {"db": "nlmcatalog", "retmode": "json"}
        if email:
            self.params["email"] = email
        if api_key:
            self.params["api_key"] = api_key
        self.api_key = api_key
        self.cache: Dict[str, Optional[str]] = {}
        self.last_request_time = 0
        self.session = requests.Session()

    def _wait_for_rate_limit(self):
        # With API Key: 10 requests/second (0.1s delay)
        # Without API Key: 3 requests/second (0.33s delay)
        min_interval = 0.1 if self.api_key else 0.4

        current_time = time.time()
        elapsed = current_time - self.last_request_time
        if elapsed < min_interval:
            time.sleep(min_interval - elapsed)
        self.last_request_time = time.time()

    def get_journal_abbreviation(self, journal_title: str, issn: Optional[str] = None) -> Optional[str]:
        """
        Get the ISO abbreviation for a journal title from NLM/PubMed.
        Prioritizes ISSN search if available.
        """
        # Normalize whitespace
        journal_title = " ".join(journal_title.split())

        if journal_title in self.cache:
            return self.cache[journal_title]
        
        # Try ISSN search first if available
        if issn:
            # Handle multiple ISSNs (e.g., "1438-9029, 1438-9010")
            issn_candidates = [s.strip() for s in issn.split(',')]
            
            for candidate in issn_candidates:
                if not candidate:
                    continue
                    
                issn_term = f"{candidate}[ISSN]"
                self._wait_for_rate_limit()
                
                try:
                    search_params = self.params.copy()
                    search_params["term"] = issn_term
                    response = self.session.get(self.ESEARCH_URL, params=search_params)
                    response.raise_for_status()
                    data = response.json()
                    
                    id_list = data.get("esearchresult", {}).get("idlist", [])
                    
                    if id_list:
                        # Found by ISSN! Fetch details.
                        abbrev = self._fetch_abbreviation_from_ids(id_list[:5])
                        if abbrev:
                            self.cache[journal_title] = abbrev
                            return abbrev
                            
                except requests.exceptions.RequestException as e:
                    logging.warning(f"PubMed ISSN search failed for '{journal_title}' ({candidate}): {e}")
                    # Continue to next candidate or fallback
        
        # Fallback to Title search
        term = f"{journal_title}[Title]"

        self._wait_for_rate_limit()
        try:
            # Step 1: Search for the journal
            search_params = self.params.copy()
            search_params["term"] = term
            response = self.session.get(self.ESEARCH_URL, params=search_params)
            response.raise_for_status()
            data = response.json()

            id_list = data.get("esearchresult", {}).get("idlist", [])
            if not id_list:
                logging.warning(f"No match found for journal: '{journal_title}'")
                self.cache[journal_title] = None
                return None

            # Step 2: Fetch details for the first few matches
            abbrev = self._fetch_abbreviation_from_ids(id_list[:20])
            
            if abbrev:
                self.cache[journal_title] = abbrev
                return abbrev

            logging.warning(
                f"Abbreviation not found in NLM record for: '{journal_title}'"
            )
            self.cache[journal_title] = None
            return None

        except requests.exceptions.RequestException as e:
            logging.error(f"PubMed API request failed for '{journal_title}': {e}")
            return None

    def _fetch_abbreviation_from_ids(self, ids_to_check: List[str]) -> Optional[str]:
        """Helper to fetch summaries for a list of IDs and return the first valid abbreviation."""
        self._wait_for_rate_limit()
        summary_params = self.params.copy()
        summary_params["id"] = ",".join(ids_to_check)

        try:
            response = self.session.get(
                self.ESUMMARY_URL, params=summary_params, timeout=20
            )
            response.raise_for_status()
            summary_data = response.json()
        except requests.exceptions.RequestException as e:
            logging.error(f"PubMed Summary API request failed: {e}")
            return None

        # Iterate through results to find the first valid abbreviation
        results = summary_data.get("result", {})
        for uid in ids_to_check:
            if uid not in results:
                continue

            doc = results[uid]
            # Try specific fields
            abbrev = (
                doc.get("ncbitamedlineta")
                or doc.get("isoabbreviation")
                or doc.get("medlineta")
            )

            if abbrev:
                return abbrev
        return None


def extract_id_from_input(input_str: str, id_type: str) -> Optional[str]:
    """
    Extracts Group ID or Collection Key from a URL or returns the input if it's a raw ID.
    
    Args:
        input_str: The raw user input (URL or ID).
        id_type: 'group' or 'collection'.
    
    Returns:
        The extracted ID/Key, or None if invalid.
    """
    input_str = input_str.strip()
    
    # If it looks like a simple ID (digits for group, alphanumeric for collection), returns as is
    # Zotero Collection Keys are usually 8 chars alphanumeric. Group IDs are digits.
    if id_type == 'group':
        if input_str.isdigit():
            return input_str
        # Try Regex for URL
        match = re.search(r'groups/(\d+)', input_str)
        if match:
            return match.group(1)
            
    elif id_type == 'collection':
        if re.match(r'^[A-Z0-9]{8}$', input_str):
            return input_str
        # Try Regex for URL
        # Matches .../collections/ABC12345... or .../items/ABC12345...
        match = re.search(r'(?:collections|items)/([A-Z0-9]{8})', input_str)
        if match:
            return match.group(1)

    # Fallback: if not a URL but maybe just a key/ID that didn't match strict rules?
    # If it contains slashes, it's likely a malformed URL or one we didn't parse.
    if '/' not in input_str:
        return input_str
        
    logging.warning(f"Could not extract {id_type} ID from input: '{input_str}'")
    return None


def main():
    parser = argparse.ArgumentParser(
        description="Normalize journal abbreviations in Zotero library using NLM/PubMed."
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Run without making changes to Zotero."
    )
    parser.add_argument(
        "--limit", type=int, default=1000, help="Max items to fetch (default: 1000)."
    )

    # Scope arguments
    # Safety: For User Library, require --collection or --all.
    # For Group Library, --group-id alone implies "whole group".
    parser.add_argument(
        "--collection", type=str, help="Zotero Collection Key to limit scope."
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Process the entire library (required for Personal Library if no collection).",
    )
    parser.add_argument("--group-id", type=str, help="Zotero Group ID.")

    args = parser.parse_args()

    setup_logging(args.dry_run)

    # Check if we need interactive setup
    if not (args.group_id or args.collection or args.all):
        print("\n" + "="*50)
        print(" ZOTERO JOURNAL NORMALIZER - INTERACTIVE SETUP")
        print("="*50 + "\n")
        
        print("No arguments provided. Please select a target:")
        print(" [1] Specific Collection (Personal Library)")
        print(" [2] Shared Group Library")
        print(" [3] Entire Personal Library")
        
        choice = input("\nEnter choice [1/2/3]: ").strip()
        
        if choice == '1':
            col_input = input("Enter Personal Collection Key or URL: ").strip()
            args.collection = extract_id_from_input(col_input, 'collection')
            
            if not args.collection:
                logging.error("Invalid Collection Key or URL.")
                return
            
            # Warn if user accidentally pasted a group collection URL
            if "/groups/" in col_input:
                print("WARNING: You selected 'Personal Library' but pasted a Group URL.")
                confirm_group = input("Did you mean to process a Shared Group? [y/N]: ").strip().lower()
                if confirm_group == 'y':
                    # Switch to group processing logic
                    args.group_id = extract_id_from_input(col_input, 'group')
                    print(f"-> Switching to Group Mode. Group ID: {args.group_id}")
            
            print(f"-> Selected Personal Collection: {args.collection}")

        elif choice == '2':
            user_input = input("Enter Shared Group ID or URL: ").strip()
            args.group_id = extract_id_from_input(user_input, 'group')
            if not args.group_id:
                logging.error("Invalid Group ID or URL.")
                return
            print(f"-> Selected Group ID: {args.group_id}")
            
            # Optional: Sub-collection within group
            sub_choice = input("Filter by specific collection in this group? [y/N]: ").strip().lower()
            if sub_choice == 'y':
                col_input = input("Enter Collection Key or URL: ").strip()
                args.collection = extract_id_from_input(col_input, 'collection')
                if args.collection:
                    print(f"-> Selected Collection: {args.collection}")

        elif choice == '3':
            confirm = input("Process ENTIRE personal library? [y/N]: ").strip().lower()
            if confirm == 'y':
                args.all = True
            else:
                return

        # Dry run prompt
        dr_input = input("\nRun in DRY-RUN mode (no changes applied)? [Y/n]: ").strip().lower()
        if dr_input != 'n':
            args.dry_run = True
            setup_logging(True) # Re-setup logging for dry-run format
        else:
            args.dry_run = False
            setup_logging(False)

        print("\n" + "="*50 + "\n")


    # Validate scope safety
    if not args.group_id and not args.collection and not args.all:
        parser.error(
            "For Personal Library, you must specify either --collection or --all (for safety)."
        )

    start_msg = "Starting journal abbreviation normalization..."
    if args.group_id:
        start_msg += f" [Group: {args.group_id}]"
    if args.collection:
        start_msg += f" [Collection: {args.collection}]"
    elif args.all:
        start_msg += " [Scope: ALL items]"

    logging.info(start_msg)

    load_dotenv()

    api_key = os.getenv("ZOTERO_API_KEY")
    user_id = os.getenv("ZOTERO_USER_ID")
    email = os.getenv("EMAIL")
    pubmed_api_key = os.getenv("PUBMED_API_KEY")

    if not api_key or not user_id:
        logging.error("ZOTERO_API_KEY and ZOTERO_USER_ID must be set in .env file.")
        return

    zotero = ZoteroClient(api_key=api_key, user_id=user_id, group_id=args.group_id)
    pubmed = PubMedClient(email=email, api_key=pubmed_api_key)

    items = zotero.fetch_items(limit=args.limit, collection_key=args.collection)
    logging.info(f"Total journal articles fetched: {len(items)}")

    # 1. Collect unique titles with their ISSNs
    # We use a dict to map title -> issn (first found)
    unique_journals: Dict[str, Optional[str]] = {}
    
    for item in items:
        data = item.get("data", {})
        title = data.get("publicationTitle")
        issn = data.get("ISSN")
        
        if title:
            if title not in unique_journals:
                 unique_journals[title] = issn
            elif not unique_journals[title] and issn:
                # Update if we found an ISSN for a title that didn't have one before
                unique_journals[title] = issn

    logging.info(f"Found {len(unique_journals)} unique journal titles to process.")

    # 2. Process unique titles (Populate Cache)
    processed_count = 0
    for title, issn in unique_journals.items():
        processed_count += 1
        # Log progress every 5 titles or if total is small
        if processed_count % 5 == 0 or processed_count == len(unique_journals):
            logging.info(f"Processing unique title {processed_count}/{len(unique_journals)}: '{title}' (ISSN: {issn if issn else 'None'})")
        pubmed.get_journal_abbreviation(title, issn=issn)

    # 3. Apply updates
    stats = {"scanned": 0, "updated": 0, "skipped": 0, "not_found": 0, "errors": 0}
    not_found_list = []
    planned_updates = []  # Store (item_key, item_version, official_abbrev) for interactive dry run

    for item in items:
        stats["scanned"] += 1
        data = item.get("data", {})
        item_key = item.get("key")
        item_version = item.get("version")

        publication_title = data.get("publicationTitle")
        # We reuse the ISSN from the item, or fallback to what we collected
        issn = data.get("ISSN") 
        current_abbrev = data.get("journalAbbreviation")

        if not publication_title:
            continue

        # Get official abbreviation (from cache, using ISSN just in case)
        official_abbrev = pubmed.get_journal_abbreviation(publication_title, issn=issn)

        if not official_abbrev:
            stats["not_found"] += 1
            # Check if we already added this title to the list
            if not any(entry['title'] == publication_title for entry in not_found_list):
                 not_found_list.append({'title': publication_title, 'issn': issn})
            continue

        if current_abbrev != official_abbrev:
            logging.info(
                f"Match found for '{publication_title}': '{official_abbrev}' (Current: '{current_abbrev}')"
            )

            if args.dry_run:
                # Store for potential interactive update
                planned_updates.append((item_key, item_version, official_abbrev))
                logging.info(
                    f"[DRY RUN] Would update item {item_key} to '{official_abbrev}'"
                )
            else:
                success = zotero.update_item(item_key, item_version, official_abbrev)
                if success:
                    stats["updated"] += 1
                    logging.info(f"Updated item {item_key}")
                else:
                    stats["errors"] += 1
        else:
            stats["skipped"] += 1

    logging.info("Normalization complete.")
    logging.info(f"Summary: {stats}")
    
    if not_found_list:
        print("\n" + "="*80)
        print(" MISSING ABBREVIATIONS REPORT (ACTION REQUIRED)")
        print("="*80)
        print(" The following journals could not be resolved automatically.")
        print(" Please use the links below to find the correct abbreviation manually.")
        print("-" * 80)
        
        for entry in not_found_list:
            title = entry['title']
            issn = entry.get('issn')
            
            print(f" Journal: {title}")
            if issn:
                print(f" ISSN:    {issn}")
            
            # Generate NLM Catalog Links
            title_term = urllib.parse.quote_plus(title)
            print(f" -> Search Title: https://www.ncbi.nlm.nih.gov/nlmcatalog/?term={title_term}")
            
            if issn:
                issn_term = urllib.parse.quote_plus(issn)
                print(f" -> Search ISSN:  https://www.ncbi.nlm.nih.gov/nlmcatalog/?term={issn_term}")
            
            print("-" * 40)
            
        print("="*80 + "\n")

    # Interactive Dry Run: Prompt to apply changes
    if args.dry_run and planned_updates:
        print("\n" + "="*40)
        print(f"Dry run complete. Found {len(planned_updates)} items to update.")
        confirm = input("Do you want to apply these changes now? [y/N]: ").strip().lower()
        if confirm == 'y':
            print("Applying updates...")
            apply_stats = {"updated": 0, "errors": 0}
            
            for item_key, item_version, official_abbrev in planned_updates:
                success = zotero.update_item(item_key, item_version, official_abbrev)
                if success:
                    apply_stats["updated"] += 1
                    logging.info(f"Updated item {item_key}")
                else:
                    apply_stats["errors"] += 1
            
            print(f"Updates applied. Success: {apply_stats['updated']}, Errors: {apply_stats['errors']}")
        else:
            print("No changes applied.")

    logging.info("Normalization complete.")
    logging.info(f"Summary: {stats}")
    if not_found_list:
        logging.warning(f"Abbreviations NOT found for: {not_found_list}")


if __name__ == "__main__":
    main()
