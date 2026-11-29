"""Join batch calculations by exact configuration or source identity and export the library."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import sqlite3
import zipfile
from collections import Counter, defaultdict
from functools import cached_property, lru_cache
from pathlib import Path

DATASETS = {
    "paraxial": ("patent_paraxial.json", "results", "simulationId"),
    "geometry": ("patent_case_studies.json", "cases", "simulationId"),
    "diffraction": ("patent_diffraction.json", "cases", "simulationId"),
    "sources": ("patent_source_analysis.json", "sources", "sourceUrl"),
    "documents": ("patent_documents.json", "documents", "sourceUrl"),
}


RESULT_FILES = tuple(value[0] for value in DATASETS.values()) + (
    "patent_legacy_audit.json", "patent_report.html",
)


class OptionalDataError(ValueError):
    """Actionable error from opening an installed catalog or results bundle."""


def _signature(path):
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return (stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _release_manifest(catalog, kind, digest, filenames):
    path = catalog.with_name(f"{kind}-manifest.json")
    if not path.exists():
        return None
    try:
        manifest = json.loads(path.read_bytes())
        if (
            manifest["schemaVersion"] != 1
            or manifest["kind"] != kind
            or manifest["catalogSha256"] != digest
        ):
            raise ValueError("배포 DB의 SHA-256과 매니페스트가 일치하지 않습니다.")
        files = {row["path"]: row for row in manifest["files"]}
        for filename in filenames:
            data = catalog.with_name(filename)
            expected = files[filename]
            actual = digest if data == catalog else _digest(data)
            if data.stat().st_size != expected["bytes"] or actual != expected["sha256"]:
                raise ValueError(f"{filename}의 파일 크기 또는 SHA-256이 일치하지 않습니다.")
    except (KeyError, OSError, ValueError, TypeError) as exc:
        raise OptionalDataError(f"{path.name} 검증 실패 · {exc}") from exc
    return manifest


@lru_cache(maxsize=4)
def _catalog_release(catalog, db_signature, manifest_signature):
    digest = _digest(catalog)
    return digest, _release_manifest(catalog, "db", digest, [catalog.name])


def catalog_release(catalog):
    return _catalog_release(
        catalog, _signature(catalog), _signature(catalog.with_name("db-manifest.json"))
    )


def _analysis_json(path, catalog_hashes):
    try:
        payload = json.loads(path.read_bytes())
    except (OSError, ValueError) as error:
        raise OptionalDataError(f"{path.name} 읽기 실패 · {error}") from error
    if not isinstance(payload, dict) or payload.get("schemaVersion") != 1:
        raise OptionalDataError(f"{path.name}의 분석 포맷이 호환되지 않습니다.")
    if "sourceCatalogSha256" in payload and payload["sourceCatalogSha256"] not in catalog_hashes:
        raise OptionalDataError(f"{path.name}의 sourceCatalogSha256이 현재 DB와 일치하지 않습니다.")
    return payload


def compact(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def csv_bytes(rows, headings):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, headings, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        # Preserve numeric columns and quote formula-like text supplied by a source.
        writer.writerow(
            {
                k: "'" + v
                if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@"))
                else v
                for k, v in row.items()
                if k in headings
            }
        )
    return stream.getvalue().encode("utf-8-sig")


class AnalysisLibrary:
    def __init__(self, catalog):
        self.catalog = catalog
        self.catalog_sha, db_manifest = catalog_release(catalog)
        results_manifest = _release_manifest(catalog, "results", self.catalog_sha, RESULT_FILES)
        self.compatible_source_hashes = {self.catalog_sha}
        if results_manifest and db_manifest:
            original = db_manifest.get("sourceCatalogSha256", self.catalog_sha)
            if (
                not isinstance(original, str)
                or len(original) != 64
                or original != results_manifest.get("sourceCatalogSha256", self.catalog_sha)
            ):
                raise OptionalDataError("DB ZIP과 Results ZIP의 원본 카탈로그 SHA-256이 일치하지 않습니다.")
            if db_manifest.get("version") != results_manifest.get("version"):
                raise OptionalDataError("DB ZIP과 Results ZIP의 배포 버전이 일치하지 않습니다.")
            # A release may remove local paths from the DB without altering the
            # optical data. Both verified manifests bind the original analysis input.
            self.compatible_source_hashes.add(original)
        self.indices = {}
        self.payloads = {}
        for name, (filename, key, identifier) in DATASETS.items():
            path = catalog.with_name(filename)
            index = {}
            self.indices[name] = index
            if not path.is_file():
                continue
            payload = _analysis_json(path, self.compatible_source_hashes)
            self.payloads[name] = payload
            for row in payload[key]:
                identity = row[identifier]
                if identity in index:
                    raise ValueError(f"Duplicate analysis identity in {filename}: {identity}")
                index[identity] = row

    @cached_property
    def archives(self):
        path = self.catalog.with_name("patent_legacy_audit.json")
        if not path.is_file():
            return {}
        return _analysis_json(path, self.compatible_source_hashes)

    @cached_property
    def cases_by_item(self):
        grouped = defaultdict(list)
        for case in self.indices["geometry"].values():
            grouped[case["simulationId"].split(":", 1)[0]].append(case)
        return grouped

    @cached_property
    def measured_counts(self):
        return {key: len(rows) for key, rows in self.cases_by_item.items()}

    def source_result(self, ref, kind):
        row = self.indices[kind].get(ref.get("sourceUrl"))
        if row and ref.get("sourceSha256") and row.get("sourceSha256") != ref["sourceSha256"]:
            return None
        return row

    def annotate(self, item):
        for c in item["configurations"]:
            c["paraxialAnalysis"] = self.indices["paraxial"].get(c["id"])
            c["diffractionAnalysis"] = self.indices["diffraction"].get(c["id"])
        for ref in item["sources"]:
            for kind, prop in (("sources", "opticalAnalysis"), ("documents", "documentAnalysis")):
                result = self.source_result(ref, kind)
                if result:
                    ref[prop] = result

    @cached_property
    def inventory(self):
        rows = []
        with sqlite3.connect(
            self.catalog.resolve().as_uri() + "?mode=ro&immutable=1", uri=True
        ) as db:
            refs = {
                p: json.loads(data) for p, data in db.execute("SELECT publication,data FROM refs")
            }
            configs = defaultdict(list)
            for key, item in db.execute("SELECT id,item FROM configurations ORDER BY id"):
                configs[item].append(key)
            for key, pub, data in db.execute("SELECT id,publication,data FROM items ORDER BY id"):
                item = json.loads(data)
                related = refs.get(pub, [])
                models = [r for ref in related if (r := self.source_result(ref, "sources"))]
                docs = [r for ref in related if (r := self.source_result(ref, "documents"))]
                ids = configs[key]
                native = item["sourceKind"] == "v9-prescription"
                if native:
                    if any(i in self.indices["geometry"] for i in ids):
                        coverage = "native_raytraced"
                    elif any(
                        self.indices["paraxial"].get(i, {}).get("eflMm") is not None for i in ids
                    ):
                        coverage = "native_paraxial"
                    else:
                        coverage = "native_blocked" if ids else "no_named_configuration"
                elif any(c["status"] == "computed" for m in models for c in m["configurations"]):
                    coverage = "publication_model_computed"
                elif any(d["specifications"] for d in docs):
                    coverage = "publication_specifications"
                else:
                    coverage = "publication_source_review_only"
                rows.append(
                    dict(
                        id=key,
                        publicationNumber=pub,
                        title=item["title"],
                        company=item["company"],
                        sourceKind=item["sourceKind"],
                        exampleLabel=item.get("exampleLabel"),
                        coverage=coverage,
                        configurationIds=ids,
                        sourceUrls=[r["sourceUrl"] for r in related],
                        nativeSurfaceCount=item["surfaceCount"],
                        sourceTableIndex=item.get("tableIndex"),
                        primarySourceUrl=item.get("sourceUrl"),
                        **(
                            {
                                "issue": "Surface rows have no resolved configuration."
                            }
                            if coverage == "no_named_configuration"
                            else {}
                        ),
                    )
                )
        return rows

    @cached_property
    def summary(self):
        p = list(self.indices["paraxial"].values())
        g = list(self.indices["geometry"].values())
        wave = [f for c in self.indices["diffraction"].values() for f in c["fields"]]
        models = list(self.indices["sources"].values())
        source_configs = [c for r in models for c in r["configurations"]]
        source_fields = [f for c in source_configs for f in c.get("raytrace", {}).get("fields", [])]
        docs = self.indices["documents"].values()
        return dict(
            schemaVersion=1,
            catalogSha256=self.catalog_sha,
            records=len(self.inventory),
            publications=len({r["publicationNumber"] for r in self.inventory}),
            nativeConfigurations=sum(len(r["configurationIds"]) for r in self.inventory),
            nativePrescriptions=sum(r["sourceKind"] == "v9-prescription" for r in self.inventory),
            paraxialComputed=sum(r.get("eflMm") is not None for r in p),
            paraxialStatusCounts=dict(Counter(r["status"] for r in p)),
            geometricConfigurations=len(g),
            geometricFields=sum(len(r["fields"]) for r in g),
            diffractionFields=len(wave),
            diffractionComputedFields=sum(f["status"] == "computed" for f in wave),
            sourceFiles=len(models),
            sourceComputedFiles=sum(
                any(c["status"] == "computed" for c in m["configurations"]) for m in models
            ),
            sourceConfigurations=len(source_configs),
            sourceComputedConfigurations=sum(c["status"] == "computed" for c in source_configs),
            sourceRaytracedConfigurations=sum(
                any(f.get("rmsUm") is not None for f in c.get("raytrace", {}).get("fields", []))
                for c in source_configs
            ),
            sourceRaytracedFields=sum(f.get("rmsUm") is not None for f in source_fields),
            documentCount=len(docs),
            documentTables=sum(d["tableCount"] for d in docs),
            documentsWithSpecifications=sum(bool(d["specifications"]) for d in docs),
            sourceSamplingComparison=self.payloads.get("sources", {})
            .get("summary", {})
            .get("samplingComparison"),
            sourceRefinement33=self.payloads.get("sources", {})
            .get("summary", {})
            .get("refinement33"),
            legacyDatabases=len(self.archives.get("databases", [])),
            supplementalPublications=len(self.archives.get("supplementalPublications", [])),
            tabulatedPairs=sum(len(d["specifications"]) for d in docs),
            recordCoverage=dict(Counter(r["coverage"] for r in self.inventory)),
        )

    def export(self):
        if set(self.payloads) != set(DATASETS):
            raise ValueError("Some batch analysis files are missing.")
        ids = {i for r in self.inventory for i in r["configurationIds"]}
        urls = {u for r in self.inventory for u in r["sourceUrls"]}
        if (
            ids != self.indices["paraxial"].keys()
            or urls != self.indices["sources"].keys() | self.indices["documents"].keys()
        ):
            raise ValueError("Batch results do not cover the complete patent catalog.")
        traced = self.indices["geometry"].keys()
        if traced != self.indices["diffraction"].keys() or not traced <= ids:
            raise ValueError("Inconsistent configuration identities in the raytracing results.")
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as z:

            def add(name, data):
                # Identical analysis inputs produce identical downloads.
                info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                z.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)

            add("summary.json", compact(self.summary))
            add("records.json", compact(self.inventory))
            add(
                "records.csv",
                csv_bytes(
                    (
                        dict(
                            r,
                            configurationIds="|".join(r["configurationIds"]),
                            linkedSources=len(r["sourceUrls"]),
                        )
                        for r in self.inventory
                    ),
                    [
                        "id",
                        "publicationNumber",
                        "company",
                        "exampleLabel",
                        "title",
                        "sourceKind",
                        "coverage",
                        "configurationIds",
                        "linkedSources",
                    ],
                ),
            )
            report = self.catalog.with_name("patent_report.html")
            if report.is_file():
                add("report.html", report.read_bytes())
            if self.archives:
                add("patent_legacy_audit.json", compact(self.archives))
            for name, (filename, _, _) in DATASETS.items():
                add(filename, compact(self.payloads[name]))
            paraxial = self.indices["paraxial"].values()
            add(
                "native_configurations.csv",
                csv_bytes(
                    (
                        dict(r, issueCodes="|".join(i["code"] for i in r["issues"]))
                        for r in paraxial
                    ),
                    [
                        "simulationId",
                        "publicationNumber",
                        "status",
                        "eflMm",
                        "bflMm",
                        "declaredEflMm",
                        "eflErrorPct",
                        "sourceImageGapMm",
                        "imageGapMinusBflMm",
                        "objectConjugate",
                        "issueCodes",
                    ],
                ),
            )
            geometric = self.indices["geometry"].values()
            add(
                "native_geometric_fields.csv",
                csv_bytes(
                    (
                        dict(f, simulationId=r["simulationId"], wavelengthNm=r["wavelengthNm"])
                        for r in geometric
                        for f in r["fields"]
                    ),
                    [
                        "simulationId",
                        "wavelengthNm",
                        "angleDeg",
                        "rmsUm",
                        "admitted",
                        "attempted",
                        "craDeg",
                        "distortionPct",
                    ],
                ),
            )
            sources = self.indices["sources"].values()

            def source_configs():
                for source in sources:
                    for c in source["configurations"]:
                        yield dict(
                            c,
                            sourceUrl=source["sourceUrl"],
                            publicationNumber=source["publicationNumber"],
                            fileName=source["fileName"],
                            issueCodes="|".join(i["code"] for i in c["issues"]),
                        )

            add(
                "source_configurations.csv",
                csv_bytes(
                    source_configs(),
                    [
                        "publicationNumber",
                        "sourceUrl",
                        "fileName",
                        "index",
                        "label",
                        "surfaceCount",
                        "status",
                        "eflMm",
                        "bflMm",
                        "sourceFocalLengthMm",
                        "sourceFNumber",
                        "eflDifferencePct",
                        "issueCodes",
                    ],
                ),
            )
            add(
                "source_geometric_fields.csv",
                csv_bytes(
                    (
                        dict(
                            f,
                            sourceUrl=c["sourceUrl"],
                            index=c["index"],
                            label=c["label"],
                            sampling=c["raytrace"]["sampling"],
                            rmsUmAt33=(f.get("refinement33") or {}).get("rmsUm"),
                            changeVs17Pct=(f.get("refinement33") or {}).get("changeVs17Pct"),
                        )
                        for c in source_configs()
                        for f in c.get("raytrace", {}).get("fields", [])
                    ),
                    [
                        "sourceUrl",
                        "index",
                        "label",
                        "angleDeg",
                        "rmsUm",
                        "admitted",
                        "attempted",
                        "apertureBlocked",
                        "traceFailed",
                        "craDeg",
                        "sampling",
                        "rmsUmAt9",
                        "samplingDeltaUm",
                        "samplingChangePct",
                        "samplingQuality",
                        "rmsUmAt33",
                        "changeVs17Pct",
                    ],
                ),
            )
            add(
                "official_specifications.csv",
                csv_bytes(
                    (
                        dict(s, publicationNumber=d["publicationNumber"], sourceUrl=d["sourceUrl"])
                        for d in self.indices["documents"].values()
                        for s in d["specifications"]
                    ),
                    [
                        "publicationNumber",
                        "sourceUrl",
                        "tableIndex",
                        "label",
                        "focalLengthMm",
                        "fNumber",
                        "equivalentEntrancePupilMm",
                    ],
                ),
            )
            wave = self.indices["diffraction"].values()
            add(
                "diffraction_fields.csv",
                csv_bytes(
                    (dict(f, simulationId=r["simulationId"]) for r in wave for f in r["fields"]),
                    [
                        "simulationId",
                        "fieldIndex",
                        "angleDeg",
                        "status",
                        "sampling",
                        "finiteOpdCount",
                        "attemptedOpdCount",
                        "mtf50XlpMm",
                        "mtf50YlpMm",
                        "ee80RadiusUm",
                        "mtfFrequencyStepLpMm",
                        "reason",
                    ],
                ),
            )
            add(
                "README.txt",
                (
                    "RayOptics Studio · 특허 DB 전체 분석\n\n"
                    "records.json은 기록별 configurationIds와 sourceUrls를 담습니다. "
                    "같은 공개번호에는 서로 다른 실시예나 줌 구성이 있을 수 있습니다.\n"
                    "native_configurations.csv는 d선 근축 계산입니다. "
                    "diffraction_fields.csv에는 단색 MTF50과 EE80 반경이 있습니다. "
                    "빈 값의 사유와 단위, 개구·동공 표본, 계산 조건, 출처는 각 JSON에 있습니다. "
                    "patent_source_analysis.json은 파일별 광학계 계산입니다. "
                    "patent_documents.json은 공보의 사양표입니다. "
                    "단위별 집계는 summary.json을 참고하세요.\n"
                ).encode(),
            )
        return out.getvalue()


def get_analysis(catalog: Path):
    catalog = catalog.resolve()
    if not catalog.is_file():
        raise OptionalDataError(
            f"특허 DB를 설치하세요. GitHub Release의 DB ZIP을 {catalog.parent} 에 풀어 "
            f"{catalog.name}을 설치한 뒤 다시 시도하세요."
        )
    missing = []
    signature = []
    for path in (catalog, *(catalog.with_name(name) for name in RESULT_FILES)):
        identity = _signature(path)
        if identity is None:
            missing.append(path.name)
        signature.append(identity)
    for manifest in ("db-manifest.json", "results-manifest.json"):
        signature.append(_signature(catalog.with_name(manifest)))
    install = f"DB와 같은 버전의 GitHub Release Results ZIP을 {catalog.parent} 에 풀고 다시 시도하세요."
    if missing:
        raise OptionalDataError(f"분석 자료 설치가 필요합니다. {install} 누락 파일: {', '.join(missing)}")
    try:
        return _load_analysis(catalog, tuple(signature))
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, sqlite3.Error) as error:
        raise OptionalDataError(f"분석 자료를 확인할 수 없습니다. {error} {install}") from error


@lru_cache(maxsize=2)
def _load_analysis(catalog, signature):
    # Atomic replacement or extraction of a new release changes the cache key.
    library = AnalysisLibrary(catalog)
    _ = library.summary  # Validate joins and the historical catalog before serving results.
    return library
