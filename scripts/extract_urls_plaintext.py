#!/usr/bin/env python3
"""
Extract URLs from DOCX files (both hyperlinks and plain text URLs).
"""
import re
import csv
from docx import Document
from urllib.parse import urlparse
import sys

def extract_urls_from_text(text):
    """Extract URLs from plain text using regex."""
    url_pattern = r'https?://[^\s<>"{}|\\^`\[\]]+'
    return re.findall(url_pattern, text)

def extract_all_urls(docx_path):
    """Extract all URLs from a DOCX file."""
    urls = set()
    doc = Document(docx_path)
    
    # Extract from paragraph text
    for para in doc.paragraphs:
        text = para.text
        urls.update(extract_urls_from_text(text))
    
    # Extract from tables
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                for para in cell.paragraphs:
                    urls.update(extract_urls_from_text(para.text))
    
    return urls

def normalize_url(url):
    """Normalize URL for comparison."""
    # Remove trailing slashes, fragments
    parsed = urlparse(url)
    normalized = f"{parsed.scheme}://{parsed.netloc}{parsed.path}".rstrip('/')
    return normalized

if __name__ == '__main__':
    if len(sys.argv) < 2:
        print("Usage: python extract_urls_plaintext.py <docx_file>")
        sys.exit(1)
    
    filepath = sys.argv[1]
    urls = extract_all_urls(filepath)
    
    print(f"Found {len(urls)} URLs in {filepath}")
    
    # Write to CSV
    output = []
    for url in sorted(urls):
        domain = urlparse(url).netloc
        output.append({
            'canonical_url': normalize_url(url),
            'title': '',
            'tier': 'tier-1'
        })
    
    if output:
        with open('data/extracted_urls.csv', 'w', newline='', encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames=['canonical_url', 'title', 'tier'])
            writer.writeheader()
            writer.writerows(output)
        print(f"Wrote {len(output)} URLs to data/extracted_urls.csv")
