"""Render the offline scientific comparison from the installed Studio data artifacts."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from html import escape
from pathlib import Path

STUDIO = Path(__file__).resolve().parents[1]


def text(value):
    return escape(str(value), quote=True)


def num(value, places=2):
    return "—" if value is None else f"{value:,.{places}f}"


def table(headers, rows):
    head = "".join(f"<th scope='col'>{text(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{text(v)}</td>" for v in row) + "</tr>" for row in rows)
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def source_link(url, title):
    return f'<a href="{text(url)}">{text(title)}</a>'


def legacy_section(legacy):
    totals = legacy["summary"]
    pub = legacy["supplementalPublications"][0]
    records = pub["configurations"]
    examples = sorted({r["example"] for r in records})
    rows = []
    for example in examples:
        w, t = (next(r for r in records if r["example"] == example and r["state"] == s)
                for s in ("wide-angle", "telephoto"))
        pair = lambda k, n=2: f"{num(w[k], n)} / {num(t[k], n)}"
        rows.append([f"실시예 {example}", f"{w['surfaceTable']} · {w['specificationTable']}",
                     pair("reportedEflMm"), pair("eflMm", 3), pair("bflMm", 3), pair("fullFieldDeg", 0),
                     pair("nominalEntrancePupilMm"), num(w["computedZoomRatio"], 3)])
    discrepancies = ", ".join(f"실시예 {r['example']} {'광각' if r['state']=='wide-angle' else '망원'} {r['eflErrorPct']:+.2f}%"
                              for r in records if r["sourceAgreement"]=="mismatch")
    comparison = table(["실시예", "처방 · 줌 표", "공개 EFL (mm)", "계산 EFL (mm)", "계산 BFL (mm)",
                        "전시야각 (°)", "명목 입사동공 (mm)", "계산 줌 비"], rows)
    return f"""<h2>과거 SQLite 보관본에서 추가 확인한 줌 렌즈</h2>
<p>SQLite 파일 {totals["databaseCount"]}개에서 중복을 제거한 공개번호 {totals["uniqueDatabasePublications"]}개를 대조했다.
기존 Studio 목록의 {totals["catalogPublicationCount"]:,}개 공개번호와 겹치는 번호는 {totals["uniqueDatabasePublicationsInCatalog"]}개였다.
추가로 확인한 Fujinon의 {text(pub["publicationNumber"])}에서 실시예 {len(examples)}개의 광각·망원 처방을 계산했다. 두 값이 있는 열의 순서는 광각 / 망원이다.</p>
{comparison}
<p>동공 직경은 공개 EFL을 F/#로 나눈 값이다. 줌 비는 계산한 망원 EFL과 광각 EFL의 비다.
{len(records)}개 구성 중 {totals["supplementalConfigurationsWithinThreshold"]}개는 공개 EFL과 ±{legacy["sourceAgreementThresholdPct"]:g}% 이내로 일치했다.
범위를 벗어난 구성은 {discrepancies}다. 실시예 7의 표 19에서 비어 있는 16번 면은 본문에 명시된 평면을 적용했다.
BFL의 기준점은 마지막 렌즈면의 정점이다. 특허가 마지막 렌즈와 광학 부재 PP 사이의 거리만 공개했으므로 센서까지의 거리는 미확정이다. {source_link(pub['sourceUrl'], '수치표 및 원문')} · {source_link(pub['pdfUrl'], '중국 등록공보 PDF')}</p>"""


def sampling_section(summary):
    check = summary.get("samplingComparison")
    if not check:
        return ""
    a, b = check["crossCheckSampling"], check["primarySampling"]
    message = (f"입사동공 {a}×{a}와 {b}×{b}에서 RMS를 비교한 {check['pairedFields']:,}개 시야 가운데 "
               f"{check['over10PctFields']:,}개에서 차이가 10%를 넘었다. 변화율은 두 RMS의 절댓값 차이를 더 촘촘한 격자의 RMS로 나누어 계산했다.")
    refined = summary.get("refinement33")
    if refined:
        n = refined["sampling"]
        message += (f" 해당 시야 {refined['attemptedFields']:,}개를 {n}×{n}으로 다시 추적했다. "
                    f"{b}×{b}와 비교한 차이가 10% 이내인 시야는 {refined['within10PctFields']:,}개, "
                    f"10%를 넘은 시야는 {refined['over10PctFields']:,}개였다.")
        missing = refined.get("zeroReferenceFields", 0) + refined.get("unavailableFields", 0)
        if missing:
            message += f" {missing:,}개 시야는 상대 차이를 산출할 수 없었다."
    return f"<p>{text(message)}</p>"


def render(data_dir):
    def load(stem):
        return json.loads((data_dir / f"patent_{stem}.json").read_text(encoding="utf-8"))

    p, g, d, ext, doc, legacy = [
        load(k) for k in ("paraxial", "case_studies", "diffraction", "source_analysis", "documents", "legacy_audit")
    ]
    by_p = {r["simulationId"]: r for r in p["results"]}
    by_g = {r["simulationId"]: r for r in g["cases"]}
    by_d = {r["simulationId"]: r for r in d["cases"]}
    status = Counter(r["status"] for r in by_p.values())
    computed = len(by_p) - status["blocked"]
    native = [r["nativeCrossCheck"] for r in by_p.values() if r.get("nativeCrossCheck")]
    max_error = max(max(abs(n["eflDifferenceMm"]), abs(n["bflDifferenceMm"])) for n in native)
    geom_fields = sum(len(r["fields"]) for r in by_g.values())
    df = [f for r in by_d.values() for f in r["fields"]]
    passed = sum(f["status"] == "computed" for f in df)
    rows = []
    for sid in ("p0248:wide-angle", "p0014:intermediate", "p0192:intermediate"):
        case = by_g[sid]
        for idx, geo in ((0, case["fields"][0]), (-1, case["fields"][-1])):
            wave = by_d[sid]["fields"][idx]
            rows.append(
                [
                    sid,
                    num(geo["angleDeg"]),
                    num(case["fNumber"]),
                    num(geo["rmsUm"]),
                    f"{geo['admitted']:,}/{geo['attempted']:,}",
                    num(wave.get("ee80RadiusUm")),
                    f"{num(wave.get('mtf50XlpMm'), 1)} / {num(wave.get('mtf50YlpMm'), 1)}",
                ]
            )
    compare = table(
        [
            "구성",
            "시야 (°)",
            "F/#",
            "기하 RMS (µm)",
            "입사동공 도달/시도",
            "회절 EE80 (µm)",
            "MTF50 X/Y (lp/mm)",
        ],
        rows,
    )
    refs = " · ".join(
        source_link(by_p[i]["sourceUrl"], by_p[i]["publicationNumber"])
        for i in ("p0248:wide-angle", "p0014:intermediate", "p0192:intermediate")
    )
    cases = [
        ("p0352:intermediate", "군별 초점거리 표와 혼입된 값"),
        ("p0086:wide-angle", "물체 거리가 초점거리로 입력된 값"),
        ("p0161:base", "동일 행에 붙은 후면과 IR 필터 처방"),
    ]
    evidence = table(
        ["구성", "확인한 원문 문제", "기존 목록 EFL (mm)", "원문 EFL (mm)", "행렬 EFL (mm)"],
        [
            [
                sid,
                label,
                num(by_p[sid]["archivedEflMm"]),
                num(by_p[sid]["declaredEflMm"]),
                num(by_p[sid]["eflMm"]),
            ]
            for sid, label in cases
        ],
    )
    e = ext["summary"]
    highlights = []
    for source_kind, preferred in (("photons_to_photos", "CH352160"), ("deeplens", "JP1991141313")):
        available = [
            (src, cfg)
            for src in ext["sources"]
            if src["sourceKind"] == source_kind
            for cfg in src["configurations"]
            if cfg.get("eflMm") is not None and cfg.get("status") == "computed"
        ]
        if not available:
            continue
        src, cfg = next(
            (v for v in available if v[0]["publicationNumber"] == preferred), available[0]
        )
        traced = cfg.get("raytrace") or {}
        field = (traced.get("fields") or [{}])[0]
        metrics = f"근축 EFL {num(cfg['eflMm'])} mm, BFL {num(cfg.get('bflMm'))} mm."
        if field.get("rmsUm") is not None:
            metrics += f" {num(field.get('angleDeg'), 1)}°의 기하 RMS는 {num(field['rmsUm'])} µm이고, {field['attempted']}개 중 {field['admitted']}개가 영상면에 도달했다."
        else:
            metrics += " 이 파일에 기록된 결과는 근축 계산이다."
        highlights.append(
            f"<li><strong>{text(src['publicationNumber'])} · {text(src['sourceKind'])}</strong> {metrics} {source_link(src['sourceUrl'], '보관 파일 출처')}</li>"
        )
    blocks = [
        (status["matched"], "원문 EFL과 일치", "match"),
        (status["mismatch"], "허용차 초과", "miss"),
        (status["computed"], "원문 기준값 미확정", "calc"),
        (status["blocked"], "계산 보류", "hold"),
    ]
    bar = "".join(
        f'<span class="{cls}" style="width:{value / len(by_p) * 100:.3f}%" title="{label} {value}"></span>'
        for value, label, cls in blocks
    )
    legend = "".join(
        f'<li><i class="{cls}"></i>{label} <b>{value:,}</b></li>' for value, label, cls in blocks
    )
    reasons = p["summary"]["blockerCounts"]
    gap_count = reasons.get("unresolved_gap", 0)
    cross = len(native)
    nd = p["referenceWavelengthNm"]
    return f"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>특허 렌즈 전수 광학 분석 · RayOptics Studio</title>
<style>
*{{box-sizing:border-box}}html{{background:#eef2f1;color:#182b29;font:16px/1.75 system-ui,"Apple SD Gothic Neo","Malgun Gothic",sans-serif}}body{{margin:0}}main{{max-width:1120px;margin:auto;background:white;padding:clamp(22px,5vw,68px)}}header{{border-bottom:2px solid #17665c;padding-bottom:1.1rem}}.product{{letter-spacing:.13em;color:#17665c;font-size:.78rem;font-weight:700}}h1{{font-size:clamp(2rem,4.4vw,3.35rem);letter-spacing:-.06em;line-height:1.12;margin:.35em 0 .5em}}h2{{margin:2.4em 0 .5em;font-size:1.45rem;letter-spacing:-.025em}}p{{max-width:90ch;margin:.55em 0 1em}}.bar{{display:flex;height:14px;border-radius:4px;overflow:hidden;margin:1.2em 0 .6em}}.legend{{display:flex;flex-wrap:wrap;gap:.65em 1.3em;padding:0;list-style:none}}.legend i{{display:inline-block;width:.65em;height:.65em;margin-right:.45em}}.match{{background:#22816f}}.miss{{background:#b05a29}}.calc{{background:#59849d}}.hold{{background:#9ba8a8}}.scroll{{overflow-x:auto}}table{{width:100%;border-collapse:collapse;font-size:.86rem;font-variant-numeric:tabular-nums}}th,td{{padding:.65em .75em;border-bottom:1px solid #d9e3df;text-align:right;white-space:nowrap}}th:first-child,td:first-child{{text-align:left}}th{{background:#edf4f0}}a{{color:#17665c}}li{{margin:.4em 0}}small{{font-size:.8rem;color:#526561}}@media print{{html{{background:white}}main{{padding:8mm;max-width:100%}}table{{font-size:8pt}}p,li{{font-size:9pt}}h2{{break-after:avoid}}tr{{break-inside:avoid}}.bar,.legend i{{print-color-adjust:exact}}}}
</style><main><header><div class="product">RAYOPTICS STUDIO</div><h1>특허 렌즈 전수 광학 분석</h1>
<p>v9 원본 처방 {len(by_p):,}개 구성 중 {computed:,}개에서 근축 초점거리를 계산했다. 면별 굴절률과 간격, 시야 및 작동 조리개까지 해석한 {len(by_g):,}개 구성에는 영상면 기하 광선과 단색 회절 분석을 추가했다.</p></header>
<h2>처방을 어느 범위까지 계산할 수 있었나</h2><div class="bar" role="img" aria-label="보관 구성별 분석 상태">{bar}</div><ul class="legend">{legend}</ul>
<p>근축 결과 {computed:,}개 중 공개 표에서 같은 구성의 기준 EFL을 식별한 구성은 {status["matched"] + status["mismatch"]:,}개다. 이 중 {status["matched"]:,}개가 원문 대비 ±{p["sourceAgreementThresholdPct"]:g}% 이내다. 나머지 {status["computed"]:,}개는 계산값만 제공한다. 계산을 보류한 {status["blocked"]:,}개 중 {gap_count:,}개는 면 사이의 거리 미확정이 첫 차단 사유였다.</p>
<p>부호가 있는 곡률반경과 d선({nd:g} nm)의 굴절률로 광선 전달 행렬을 구성했다. EFL은 유효초점거리, BFL은 평행광 초점과 표에 수록된 마지막 광학면 정점 사이의 축상 거리다. 두 값의 단위는 mm다. 같은 d선으로 RayOptics의 {cross:,}개 모델을 다시 계산했을 때 두 방식의 최대 차이는 {max_error:.1e} mm였다. 이 비교는 수치 구현의 일관성을 확인한다.</p>
<h2>영상면의 기하 번짐과 회절 응답</h2><p>기하 계산은 {len(by_g):,}개 구성, {geom_fields:,}개 시야에서 수행했다. 회절은 {len(by_d):,}개 구성의 축상·최외곽 {len(df):,}개 시야를 시도해 {passed:,}개의 파면을 해석했다. 기준을 충족하지 못한 {len(df) - passed:,}개 시야는 회절 결과에서 제외했다.</p>{compare}
<p><small>표의 파장 {d["wavelengthNm"]:g} nm. 기하 RMS는 도달한 광선의 중심점 주위 제곱평균제곱근 반경이다. EE80은 계산된 단색 PSF 에너지 80%를 감싸는 반경이다. MTF50은 영상 좌표 X·Y에서 변조가 0.5로 내려가는 공간주파수다. 도달 수에는 표의 유효구경을 적용했다. 광선 수 비율만으로 절대 광량을 산출할 수 없다. {refs}</small></p>
<h2>원문 대조로 달라진 해석</h2>{evidence}
<p>숫자가 붙은 가변 거리 기호는 해당 구성의 실제 간격이 있어야 쓸 수 있다. 면 번호가 건너뛰거나 재질의 굴절률이 모순되면 그 지점에서 계산을 중단했다. 표의 원문과 시뮬레이션 입력은 분석 결과에서 각각 조회할 수 있다.</p>
<h2>별도 보관한 공개 설계 파일</h2>
<p>출처 파일 {e["sources"]:,}개에서 확인한 구성 {e["configurations"]:,}개 중 {e["computedConfigurations"]:,}개의 근축 결과와 {e["nativeConfigurations"]:,}개의 네이티브 광선 결과를 기록했다. 같은 특허의 다른 파일·중복 사례가 들어 있으므로 이 수를 v9의 {len(by_p):,}개 구성과 합산하면 안 된다.</p>
{sampling_section(e)}<ul>{"".join(highlights)}</ul><p>공식 특허 문서 {doc["summary"]["documents"]:,}건의 보관 표 {doc["summary"]["tableCount"]:,}개는 별도로 관리한다. 문서 식별과 실시예·구성의 실행 가능 여부는 따로 집계했다.</p>
{legacy_section(legacy)}
<h2>계산 조건</h2><p>기하·회절 계산은 공개 처방의 영상면에서 수행했으며 재초점을 적용하지 않았다. 작동 조리개는 기준 파장에서 공개 F/#를 재현하도록 설정한다. 재질 등급이 없으면 공개 n<sub>d</sub>와 V<sub>d</sub>를 사용하며, 회절은 균일 진폭의 스칼라 동공 모델을 사용한다. 코팅 투과율, 산란 및 검출기 응답은 계산 범위 밖이다. 실물 렌즈의 측정값은 확보하지 않았다.</p>
</main></html>"""


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=STUDIO / "backend/app/data")
    parser.add_argument("--output", type=Path, help="Write a single standalone HTML instead of the release and package copies.")
    args = parser.parse_args()
    report = render(args.data).encode("utf-8")
    paths = [args.output] if args.output is not None else [
        STUDIO / "release/Patent-lens-full-analysis.html", args.data / "patent_report.html"
    ]
    for path in paths:
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(report)
        print(path)
