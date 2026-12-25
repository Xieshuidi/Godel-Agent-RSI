"""Fetch public primary-source citation metadata. Never invent missing fields."""

import argparse
import hashlib
from html.parser import HTMLParser
import json
import sys
import subprocess
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from solver_versioning import json_bytes, now, write_new

SOURCES = {
    "Godel Agent": "https://aclanthology.org/2025.acl-long.1354/",
    "MGSM": "https://arxiv.org/abs/2210.03057",
    "Darwin Godel Machine": "https://arxiv.org/abs/2505.22954",
    "STOP": "https://arxiv.org/abs/2310.02304",
    "Promptbreeder": "https://arxiv.org/abs/2309.16797",
    "Reflexion": "https://arxiv.org/abs/2303.11366",
    "TextGrad": "https://arxiv.org/abs/2406.07496",
    "ADAS": "https://arxiv.org/abs/2408.08435",
}


class CitationParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.fields = {}

    def handle_starttag(self, tag, attributes):
        attributes = dict(attributes)
        name = attributes.get("name", "")
        if tag == "meta" and name.startswith("citation_"):
            self.fields.setdefault(name, []).append(attributes.get("content", ""))


def fetch(item):
    name, url = item
    result = {"label": name, "source": url, "verified_at": now()}
    try:
        # System curl uses the host's working TLS/proxy configuration.
        response = subprocess.run(
            ["curl.exe", "--fail", "--silent", "--show-error", "--location",
             "--max-time", "30", url], capture_output=True, timeout=35, check=True)
        body = response.stdout
        if len(body) > 2000000:
            raise ValueError("Reference page exceeds size bound")
        parser = CitationParser()
        parser.feed(body.decode("utf-8"))
        result.update(fields=parser.fields, source_sha256=hashlib.sha256(body).hexdigest(),
                      verified=bool(parser.fields.get("citation_title")), fetch_method="system_curl")
    except Exception as exc:
        result.update(verified=False, error_type=type(exc).__name__)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=False)
    records = [fetch(item) for item in SOURCES.items()]
    write_new(args.output_dir / "reference_metadata.json", json_bytes(records))
    lines = ["# Verified Reference Metadata", "",
             "Public primary-source metadata, checked at " + now() + ".",
             "Unverified records are excluded from the bibliography below.", ""]
    for record in records:
        if not record["verified"]:
            lines.extend([f"- {record['label']} remains unverified.", ""])
            continue
        fields = record["fields"]
        title = fields["citation_title"][0]
        authors = ", ".join(fields.get("citation_author", []))
        date = (fields.get("citation_publication_date") or fields.get("citation_date") or ["Date unavailable"])[0]
        lines.extend([f"## {record['label']}", "", title, "", authors, "", date, "",
                      f"`{record['source']}`", ""])
    write_new(args.output_dir / "reference_catalog.md", ("\n".join(lines) + "\n").encode("utf-8"))
    print(json.dumps([{"label": row["label"], "verified": row["verified"],
                       "title": row.get("fields", {}).get("citation_title")} for row in records], indent=2))


if __name__ == "__main__":
    main()
