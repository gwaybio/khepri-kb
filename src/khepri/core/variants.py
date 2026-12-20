"""Normalize an HGVS variant for the grounder (claim ``variant`` object) via VariantValidator.

The variant text and reference sequence stay exactly as the paper wrote them; this adds the GRCh38
genomic HGVS, the MANE Select transcript (c.) and protein (p.) equivalents, and the tool, its version
and the date. Gene-agnostic: the gene, chromosome accession and MANE Select transcript come from
VariantValidator's answer (``annotations.mane_select``), never from a hardcoded table.

A variant with no reference sequence is never normalized: a bare ``c.`` position is ambiguous between
transcripts, so the tool refuses instead of guessing one. Protein-level (``p.``) input is refused too
(it maps to more than one genomic change).

    uv run khepri normalize-variant --text c.68_69del --reference NM_007294.4
    uv run khepri normalize-variant --claim claims/pending/pending_1234abcd.json [--gene BRCA1]

Prints the variant object as JSON (the claim file is never written).
Exit: 0 normalized, 1 the variant cannot be normalized (reason printed), 2 could not run (network).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

BASE = "https://rest.variantvalidator.org/VariantValidator/variantvalidator"
TOOL = "VariantValidator"
GENOME_BUILD = "GRCh38"
NOT_STATED = "not stated"
REFSEQ_RE = re.compile(r"^(NM|NC|NG|NR|NP)_[0-9]+\.[0-9]+$")

Fetch = Callable[[str], Any]


class CannotNormalize(Exception):
    """The variant is not one this tool can map; the message says why and what must be supplied."""


class CannotRun(Exception):
    """VariantValidator could not be reached or answered something unusable."""


def fetch_json(url: str) -> Any:
    last: Exception | None = None
    for attempt in range(4):
        try:
            with urllib.request.urlopen(url, timeout=60) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            last = e
            if e.code not in (429, 500, 502, 503, 504):
                break
        except (urllib.error.URLError, TimeoutError, ValueError) as e:
            last = e
        time.sleep(1 + attempt * 2)
    raise CannotRun(f"{type(last).__name__}: {last}")


def description(text: str | None, reference_sequence: str | None) -> str:
    """The string to submit: the variant as written, prefixed with the paper's reference sequence if needed."""
    text = (text or "").strip()
    reference = (reference_sequence or "").strip()
    if not text:
        raise CannotNormalize("the variant text is empty")
    if ":" in text:
        acc = text.split(":", 1)[0]
        if not REFSEQ_RE.match(acc):
            raise CannotNormalize(f"{acc!r} is not a RefSeq accession with a version")
        return text
    if not reference or reference.lower() == NOT_STATED:
        raise CannotNormalize(
            f"{text!r} has no reference sequence (not stated in the paper); a bare c. position is "
            "ambiguous between transcripts, so it is not normalized. Ask the extractor to read the "
            "paper's methods for the transcript."
        )
    if not REFSEQ_RE.match(reference):
        raise CannotNormalize(f"reference sequence {reference!r} is not a RefSeq accession with a version")
    return f"{reference}:{text}"


def query(desc: str, fetch: Fetch) -> dict[str, Any]:
    url = f"{BASE}/{GENOME_BUILD}/{urllib.parse.quote(desc, safe='')}/mane_select?content-type=application/json"
    data = fetch(url)
    if not isinstance(data, dict) or "flag" not in data:
        raise CannotRun(f"unexpected VariantValidator answer: {str(data)[:200]}")
    return data


def _blocks(data: dict[str, Any]) -> list[dict[str, Any]]:
    return [v for k, v in data.items() if k not in ("flag", "metadata") and isinstance(v, dict)]


def _warnings(data: dict[str, Any]) -> str:
    ws = [w for b in _blocks(data) for w in b.get("validation_warnings") or [] if not str(w).startswith("Lovd")]
    return "; ".join(ws) or f"flag {data.get('flag')!r}"


def _is_mane(block: dict[str, Any]) -> bool:
    return bool((block.get("annotations") or {}).get("mane_select"))


def result_entries(data: dict[str, Any], desc: str) -> list[dict[str, Any]]:
    """The mapped transcript blocks of an answer, or CannotNormalize with VariantValidator's warnings."""
    good = [b for b in _blocks(data) if b.get("hgvs_transcript_variant")]
    if data.get("flag") != "gene_variant" or not good:
        raise CannotNormalize(f"VariantValidator cannot map {desc}: {_warnings(data)}")
    return good


def genomic_of(entry: dict[str, Any], desc: str) -> str:
    loci = (entry.get("primary_assembly_loci") or {}).get(GENOME_BUILD.lower()) or {}
    g = loci.get("hgvs_genomic_description")
    if not isinstance(g, str) or not re.match(r"^NC_[0-9]+\.[0-9]+:g\.", g):
        raise CannotNormalize(f"{desc} has no {GENOME_BUILD} genomic description")
    return g


def normalize(
    text: str,
    reference_sequence: str,
    fetch: Fetch = fetch_json,
    today: date | None = None,
    gene: str | None = None,
) -> dict[str, str]:
    """The normalized fields of a claim's ``variant`` object (genomic, MANE c./p., tool, version, date)."""
    desc = description(text, reference_sequence)
    if re.search(r":p\.", desc):
        raise CannotNormalize(
            f"{desc} is protein-level: it maps to more than one genomic change; "
            "ask the extractor for the c. or g. form the paper gives"
        )
    first = query(desc, fetch)
    entries = result_entries(first, desc)
    submitted_acc = desc.split(":", 1)[0].split(".")[0]
    entry = next((e for e in entries if str(e["hgvs_transcript_variant"]).split(".")[0] == submitted_acc), entries[0])
    symbol = entry.get("gene_symbol")
    if gene and symbol != gene:
        raise CannotNormalize(f"{desc} is in {symbol!r}, not {gene}")
    genomic = genomic_of(entry, desc)
    if _is_mane(entry):
        mane = entry  # written on the MANE Select transcript already
    else:  # an older transcript: project through the genome to MANE Select
        projected = [e for e in result_entries(query(genomic, fetch), genomic) if _is_mane(e)]
        projected = [e for e in projected if e.get("gene_symbol") == symbol] or projected
        if len(projected) != 1:
            raise CannotNormalize(f"{genomic} has no unique MANE Select equivalent in {symbol!r}")
        mane = projected[0]
    mane_c = str(mane["hgvs_transcript_variant"])
    if not mane_c.startswith("NM_"):
        raise CannotNormalize(f"{genomic}: MANE Select transcript {mane_c!r} is not an NM_ RefSeq")
    protein = (mane.get("hgvs_predicted_protein_consequence") or {}).get("tlr")
    if not isinstance(protein, str) or not re.match(r"^NP_[0-9]+\.[0-9]+:p\.", protein):
        raise CannotNormalize(f"{genomic} has no MANE Select protein consequence (got {protein!r})")
    version = (first.get("metadata") or {}).get("variantvalidator_version")
    if not version:
        raise CannotRun("VariantValidator did not report its version")
    return {
        "genomic_hgvs": genomic,
        "mane_c_hgvs": mane_c,
        "mane_p_hgvs": protein,
        "tool": TOOL,
        "tool_version": str(version),
        "normalized_date": (today or date.today()).isoformat(),
    }


def normalize_variant_object(
    variant: Any, fetch: Fetch = fetch_json, today: date | None = None, gene: str | None = None
) -> dict[str, str]:
    """A claim's ``variant`` object with the normalized fields added; text and reference_sequence kept as is."""
    if not isinstance(variant, dict) or not variant.get("text") or not variant.get("reference_sequence"):
        raise CannotNormalize("the variant object needs text and reference_sequence as the paper wrote them")
    out = {"text": variant["text"], "reference_sequence": variant["reference_sequence"]}
    out.update(normalize(variant["text"], variant["reference_sequence"], fetch, today, gene))
    return out


def main(argv: list[str] | None = None, fetch: Fetch = fetch_json) -> int:
    ap = argparse.ArgumentParser(prog="khepri normalize-variant", description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("--text", help="the variant exactly as the paper wrote it")
    ap.add_argument("--reference", default=NOT_STATED, help="the reference sequence as the paper wrote it")
    ap.add_argument("--claim", type=Path, help="a claim file whose `variant` object is normalized")
    ap.add_argument("--gene", help="refuse unless the variant maps to this HGNC symbol")
    args = ap.parse_args(argv)
    try:
        if args.claim:
            variant = json.loads(args.claim.read_text(encoding="utf-8")).get("variant")
        elif args.text:
            variant = {"text": args.text, "reference_sequence": args.reference}
        else:
            ap.error("give --text or --claim")
        print(json.dumps(normalize_variant_object(variant, fetch, gene=args.gene), indent=2))
        return 0
    except CannotNormalize as e:
        print(f"CANNOT NORMALIZE: {e}", file=sys.stderr)
        return 1
    except CannotRun as e:
        print(f"ERROR: could not run: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
