#!/usr/bin/env python3
"""
Deduplicate new sources against existing database URLs.
"""
import csv
import sys

def load_existing_urls(filepath):
    """Load existing URLs from file."""
    with open(filepath, 'r') as f:
        return set(line.strip() for line in f if line.strip())

def load_new_sources(filepath):
    """Load new sources from CSV."""
    sources = []
    with open(filepath, 'r', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for row in reader:
            sources.append(row)
    return sources

def deduplicate(new_sources, existing_urls):
    """Filter out sources that already exist."""
    unique = []
    duplicates = []
    
    for source in new_sources:
        url = source.get('canonical_url', '').strip()
        if url and url not in existing_urls:
            unique.append(source)
        else:
            duplicates.append(source)
    
    return unique, duplicates

if __name__ == '__main__':
    existing = load_existing_urls('data/existing_urls.txt')
    new = load_new_sources('data/source_registry.csv')
    
    unique, dupes = deduplicate(new, existing)
    
    print(f"Total new sources: {len(new)}")
    print(f"Existing in DB: {len(existing)}")
    print(f"Duplicates: {len(dupes)}")
    print(f"Unique new sources: {len(unique)}")
    
    # Write unique sources
    if unique:
        with open('data/source_registry_unique.csv', 'w', encoding='utf-8', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=unique[0].keys())
            writer.writeheader()
            writer.writerows(unique)
        print(f"Wrote {len(unique)} unique sources to data/source_registry_unique.csv")
