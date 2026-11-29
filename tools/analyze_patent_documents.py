"""Extract system focal length and F-number pairs from the catalog’s official documents."""

import argparse
import hashlib
import json
import math
import re
import sqlite3
from collections import Counter
from pathlib import Path


STUDIO = Path(__file__).resolve().parents[1]
NUMBER = r"(?:\d+(?:\.\d*)?|\.\d+)"
FOCAL = {"focal length", "focal length f", "fl", "f[mm]", "f (mm)", "efl", "f"}
FNUMBER = {"f-number", "f number", "fno", "fno.", "f#", "f-value (f#)"}


def number(value):
    match = re.fullmatch(rf"({NUMBER})(?:\s*mm)?", str(value).strip(), re.I)
    val = float(match[1]) if match else None
    return val if val and math.isfinite(val) else None


def pair(table, label, f, n):
    f, n = number(f), number(n)
    if f and n:
        return dict(
            tableIndex=table,
            label=str(label),
            focalLengthMm=f,
            fNumber=n,
            equivalentEntrancePupilMm=f / n,
        )


def us_specs(table):
    rows = json.loads(table["parsed_rows_json"])
    pairs = []
    required = [
        [r for r in rows if r.get("parameter") == key] for key in ("focal_length", "f_number")
    ]
    if all(len(matches) == 1 for matches in required):
        focal, fno = (rows[0]["values"] for rows in required)
        for key in focal.keys() & fno.keys():
            value = pair(
                table["table_index"],
                f"{table['example_label']} · {key}",
                focal[key],
                fno[key],
            )
            if value:
                pairs.append(value)
    return sorted(pairs, key=lambda row: row["label"])


# USPTO text retains a unique TABLE-US identifier even for a flattened table.
RAW_TABLE = re.compile(r"TABLE-US-(\d+)\b")
SERIES = rf"{NUMBER}(?:[~]?\s+{NUMBER})*"
UNIT = r"(?:\s*(?:mm|\(mm\)))?"
FL = r"(?:focal length(?: of entire imaging lens system \(f\))?|f[′']?|\(f\))"
FN = r"(?:f\s*no[.]?|f[- ]number)"
VALUE = r"\s*(?:=|:)?\s*"
PAIRED = [
    re.compile(
        rf"(?<![\w/]){one}{UNIT}{VALUE}(?P<a>{SERIES}){UNIT}\s*,?\s+{two}{VALUE}(?P<b>{SERIES})(?![.\d])",
        re.I,
    )
    for one, two in ((FL, FN), (FN, FL))
]


def raw_us_tables(text):
    return [
        (int(m[1]), line[m.end() :]) for line in text.splitlines() if (m := RAW_TABLE.search(line))
    ]


def raw_us_specs(tables, document_text):
    out = []
    for index, table in tables:
        for direction, pattern in enumerate(PAIRED):
            for match in pattern.finditer(table):
                a, b = (re.findall(NUMBER, match[key]) for key in ("a", "b"))
                fs, ns = (b, a) if direction else (a, b)
                if len(fs) != len(ns) or not fs or len(fs) > 12:
                    continue
                # An explicit mm unit anchors dimensional results. Wide=1 in
                # normalized tables cannot be converted to a physical diameter.
                has_unit = "mm" in match[0].lower() or bool(
                    re.search(
                        r"unit(?:s)?(?: of length)?(?: (?:is|are|of|in))?"
                        r"\s*[:(=]?\s*(?:mm|millimeters?)\b|"
                        r"(?:length|distance)s? (?:are |is )?(?:expressed |given )?"
                        r"in (?:mm|millimeters?)\b",
                        document_text,
                        re.I,
                    )
                )
                if not has_unit or (len(fs) > 1 and float(fs[0]) == 1):
                    continue
                for col, (f, n) in enumerate(zip(fs, ns, strict=True), 1):
                    spec = pair(index, f"TABLE-US-{index:05d} · Column {col}", f, n)
                    if spec:
                        spec["tableOrigin"] = "official_text"
                        out.append(spec)
    return out


def ep_specs(table):
    rows = [[c["text"].strip() for c in row] for row in table["rows"] if row]
    index = table["table_index"]
    pairs = []
    for row in rows:
        match = re.fullmatch(
            rf"f\s*=\s*({NUMBER})\s*mm\s+fB\s*=\s*{NUMBER}\s*mm\s+F\s*=\s*({NUMBER})\s+2Y\s*=\s*{NUMBER}\s*mm",
            row[0],
        )
        if match:
            pairs.append(pair(index, rows[0][0], *match.groups()))
    if pairs:
        return [p for p in pairs if p]
    focal = [r for r in rows if r[0].lower() in FOCAL]
    fno = [r for r in rows if r[0].lower() in FNUMBER]
    if len(focal) != 1 or len(fno) != 1:
        return []
    if [i for i, v in enumerate(focal[0][1:]) if number(v)] != [
        i for i, v in enumerate(fno[0][1:]) if number(v)
    ]:
        return []
    headers = [
        r
        for r in rows
        if any(
            re.search(r"wide|telephoto|middle|intermediate|^pos\d|^embodiment\s+\d", c, re.I)
            for c in r[1:]
        )
    ]
    for col, (f, n) in enumerate(zip(focal[0][1:], fno[0][1:], strict=False), 1):
        # Some tables place a different pair of named parameters in the next two columns.
        if col > 1 and any(number(r[col - 1]) is None and r[col - 1] for r in (focal[0], fno[0])):
            continue
        label = headers[0][col] if len(headers) == 1 and len(headers[0]) > col else ""
        value = pair(index, label or f"Column {col + 1}", f, n)
        if value:
            pairs.append(value)
    return pairs


def analyze(catalog, upstream, epo_dir):
    with sqlite3.connect(catalog) as db:
        refs = [
            r
            for (raw,) in db.execute("SELECT data FROM refs")
            for r in json.loads(raw)
            if r["sourceKind"] in ("uspto-document", "epo-document")
        ]
    manifest = json.loads((epo_dir / "manifest.json").read_bytes())
    ep = {
        d["publication_number"]: d
        for d in manifest["documents"] + manifest["bibliographic_records"]
    }
    result = []
    with sqlite3.connect(
        (upstream / "data/uspto_official_expanded_v9.sqlite").resolve().as_uri() + "?mode=ro",
        uri=True,
    ) as us:
        us.row_factory = sqlite3.Row
        for ref in refs:
            pub = ref["sourcePublicationLabel"]
            out = dict(
                publicationNumber=pub,
                sourceUrl=ref["sourceUrl"],
                sourceKind=ref["sourceKind"],
            )
            specs = []
            if pub.startswith("US"):
                doc = us.execute(
                    "SELECT * FROM official_documents WHERE publication_number=?",
                    (pub,),
                ).fetchone()
                raw = (upstream / doc["raw_html_path"]).read_bytes()
                ts = us.execute(
                    "SELECT * FROM official_tables WHERE publication_number=? ORDER BY table_index",
                    (pub,),
                ).fetchall()
                counts = Counter(t["table_type"] for t in ts)
                for t in ts:
                    if t["table_type"] == "variable_distance_data":
                        specs.extend(us_specs(t))
                text_bytes = (upstream / doc["raw_text_path"]).read_bytes()
                public_text = text_bytes.decode("utf-8")
                raw_tables = raw_us_tables(public_text)
                out.update(
                    rawTableCount=len(raw_tables),
                    sourceTextSha256=hashlib.sha256(text_bytes).hexdigest(),
                )
                if not specs:
                    specs = raw_us_specs(raw_tables, public_text)
                note = doc["prescription_status"]
            else:
                doc = ep[pub]
                xml = next(f for f in doc["files"] if f["format"] == "xml")
                raw = (epo_dir / xml["path"]).read_bytes()
                assert hashlib.sha256(raw).hexdigest() == xml["sha256"] == ref["sourceSha256"]
                path = epo_dir / "extracted" / f"{pub}.tables.json"
                ts = []
                if path.is_file():
                    extract = json.loads(path.read_bytes())
                    assert extract["source_sha256"] == xml["sha256"]
                    ts = extract["tables"]
                counts = {"xml": len(ts)}
                specs = [s for t in ts for s in ep_specs(t)]
                note = doc["status"]
            status = (
                "tabulated"
                if specs
                else "tables_only"
                if ts or out.get("rawTableCount")
                else "no_archived_tables"
            )
            out.update(
                sourceSha256=hashlib.sha256(raw).hexdigest(),
                status=status,
                archiveStatus=note,
                tableCount=len(ts),
                tableTypes=dict(counts),
                specifications=specs,
            )
            result.append(out)
    return dict(
        schemaVersion=1,
        method=(
            "Within-table pairs of explicit system focal length and F-number. "
            "Equivalent entrance pupil diameter = f/N (nominal infinity convention). "
            "Original table columns and document identity are retained."
        ),
        summary=dict(
            documents=len(result),
            tableCount=sum(r["tableCount"] for r in result),
            rawUsTableMarkers=sum(r.get("rawTableCount", 0) for r in result),
            statusCounts=dict(Counter(r["status"] for r in result)),
            specificationPairs=sum(len(r["specifications"]) for r in result),
        ),
        documents=result,
    )


if __name__ == "__main__":
    from patent_source_inputs import check_file, enclosing_source_workspace

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, default=STUDIO / "backend/app/data/patents.sqlite3")
    parser.add_argument("--upstream", type=Path, default=Path.home() / "Lens_Patent_DB")
    workspace = enclosing_source_workspace()
    parser.add_argument(
        "--epo-dir",
        type=Path,
        default=workspace / "camerae2e_db/sources/nonus_patents" if workspace else None,
        help="Archived EPO XML directory containing manifest.json and extracted tables.",
    )
    parser.add_argument(
        "--output", type=Path, default=STUDIO / "backend/app/data/patent_documents.json"
    )
    args = parser.parse_args()
    check_file(
        parser,
        args.epo_dir / "manifest.json" if args.epo_dir else None,
        "EPO manifest in --epo-dir",
    )
    check_file(
        parser,
        args.upstream / "data/uspto_official_expanded_v9.sqlite",
        "US publication tables in --upstream",
    )
    check_file(parser, args.catalog, "Studio catalog (--catalog)")
    result = analyze(args.catalog, args.upstream, args.epo_dir)
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n"
    )
    print(result["summary"])
