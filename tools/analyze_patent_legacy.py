"""Inventory old SQLite snapshots and analyze Fujinon's previously unindexed zoom examples."""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from urllib.request import Request, urlopen

from analyze_patent_paraxial import cardinal_points
from build_patent_catalog import publication_key

STUDIO=Path(__file__).resolve().parents[1]
PUB="CN101923208B"
URL="https://patents.google.com/patent/"+PUB+"/en"
ZH_URL=URL[:-2]+"zh"
PDF_URL="https://patentimages.storage.googleapis.com/05/b6/e3/7cdfb2f2cf3ed4/CN101923208B.pdf"
PDF_HASH="626c46256267dd2a0f5dc154699a22af8949fe51e75b2a54977c3d48a15eeb0b"
IMAGES=(
    ("https://patentimages.storage.googleapis.com/4c/64/f6/33738646d8d9a5/BSA00000142439600101.png","6a00ee8a3189ad58b480286f8cf979490092a71c5dbd3104c98d512181c0131e"),
    ("https://patentimages.storage.googleapis.com/d0/24/c5/a774751684d563/BSA00000142439600111.png","a9b267b30265764486f8f60ae0e7bae9334af84eab2c05a888f96774f6dc1971"),
)
# Table 1 is supplied only as two raster panels in the original publication.
# Transcribed vertex radius / gap / post-surface nd; V1..3 refer to Table 2.
TABLE_ONE=(
    (16.0325,1.10,1.88300),(7.5316,2.83,1),(22.5577,.80,1.90336),(6.9429,2.81,1),
    (-25.6834,.70,1.88300),(19.3144,.15,1),(14.1334,3.58,1.94595),(-17.9589,.61,1),
    (-11.0757,.80,2.00007),(-29.9935,"V1",1),(0.,"V2",1),(16.3008,1.81,1.58313),
    (-99.3360,.10,1),(14.4204,3.81,1.49700),(-14.4204,.10,1),(-492.1124,1.88,1.77250),
    (-20.6652,.10,1),(62.4418,.65,2.00007),(8.6987,.54,1),(15.6768,3.09,1.61800),(-15.6768,"V3",1),
)


def digest(path):
    with path.open("rb") as fh:
        return hashlib.file_digest(fh,"sha256").hexdigest()


def cached(url,path):
    if not path.exists():
        path.parent.mkdir(exist_ok=True,parents=True)
        request=Request(url,headers={"User-Agent":"RayOptics Studio research library/1.0"})
        with urlopen(request,timeout=30) as response, tempfile.TemporaryDirectory(dir=path.parent) as temp:
            staged=Path(temp)/"download"
            staged.write_bytes(response.read())
            os.replace(staged,path)
    return path


def source_tables(page):
    tables={}
    number=None
    for paragraph in re.split(r'<div id="p\d+" num="\d+" class="description-paragraph">',page)[1:]:
        body=paragraph.split("</div>",1)[0]
        rendered=html.unescape(re.sub(r"<[^>]+>"," ",body)).strip()
        title=re.fullmatch(r"\[\s*(?:Table|表)\s*(\d+)\s*\]",rendered,re.I)
        if title:
            number=int(title[1]);tables[number]=[]
        elif number:
            for row in re.findall(r'<tr class="description-tr"[^>]*>(.*?)</tr>',body,re.S):
                cells=[html.unescape(re.sub(r"<[^>]+>","",v)).strip() for v in re.findall(r"<td\b[^>]*>(.*?)</td>",row,re.S)]
                tables[number].append([" ".join(v.split()) for v in cells])
    return tables


def surfaces_from_table(table, example, planar_l23=False):
    optical=[]
    for order,row in enumerate(table[1:],1):
        if len(row)!=5 or int(row[0].strip("* "))!=order:
            raise ValueError(f"Unexpected surface-table ordering: {row}")
        if (example==7 and order==16 and row[1:4]==["","1.59","1.77250"] and planar_l23):
            radius=0.
        else:
            radius=0. if re.search(r"aperture|diaphragm|孔径光阑",row[1],re.I) else float(row[1])
        variable=re.fullmatch(r"(?:Variable|可变)\s*([123])",row[2],re.I)
        gap="V"+variable[1] if variable else float(row[2])
        nd=float(row[3]) if row[3] else 1.
        optical.append((radius,gap,nd))
    return optical


def solve(zoom,geometry,example):
    cfg=[]
    assert len(zoom)==3 and all(len(r)==7 for r in zoom)
    for state,raw in zip(("wide-angle","telephoto"),zoom[1:],strict=True):
        f,fno,fov,*vars=map(float,raw[1:])
        if not 0<fov<180 or not all(v>0 for v in (f,fno,*vars)):
            raise ValueError(f"Invalid zoom specification in example {example}")
        gaps=dict(zip(("V1","V2","V3"),vars,strict=True))
        rows=[dict(order=i,kind="stop" if g=="V2" else "surface",r=r,n=n,gap=gaps.get(g,g)) for i,(r,g,n) in enumerate(geometry,1)]
        if geometry[-1][1]!="V3" or [g for _,g,_ in geometry if isinstance(g,str)]!=["V1","V2","V3"]:
            raise ValueError("Zoom variable binding is incomplete")
        res=cardinal_points(rows)
        error=100*(res["eflMm"]/f-1)
        issues=[]
        if example==7:
            issues.append(dict(code="plane_identified_from_source_text",surfaceOrder=16,paragraph="HTML 0204",pdfPage=30,
                message="Table 19 leaves the radius empty. The Chinese description identifies the object-facing surface of L23 as planar; it is surface 16, following L21 and L22."))
        if abs(error)>1:
            issues.append(dict(code="declared_efl_mismatch",message="The d-line EFL calculated from this surface and zoom table differs by over 1% from the printed EFL."))
        cfg.append(dict(id=f"{PUB}:example-{example}:{state}",example=example,state=state,status="computed",
            surfaceTable=3*example-2,specificationTable=3*example-1,surfaceCount=len(rows),
            referenceWavelengthNm=587.6,reportedEflMm=f,fNumber=fno,fullFieldDeg=fov,nominalEntrancePupilMm=f/fno,
            lastLensToOpticalMemberMm=vars[2],sourceImageGapMm=None,
            eflMm=res["eflMm"],bflMm=res["bflMm"],eflErrorPct=error,
            sourceAgreement="matched" if abs(error)<=1 else "mismatch",
            matrix=res["matrix"],variableGapsMm=gaps,issues=issues))
    for state in cfg:
        state["reportedZoomRatio"]=cfg[1]["reportedEflMm"]/cfg[0]["reportedEflMm"]
        state["computedZoomRatio"]=cfg[1]["eflMm"]/cfg[0]["eflMm"]
    return cfg


def supplemental(cache):
    en_path=cached(URL,cache/(PUB+"-en.html"))
    zh_path=cached(ZH_URL,cache/(PUB+"-zh.html"))
    pdf=cached(PDF_URL,cache/(PUB+".pdf"))
    if digest(pdf)!=PDF_HASH:
        raise ValueError("The fingerprint of the visually checked Chinese grant changed.")
    original=zh_path.read_text()
    paragraph=re.search(r'<div id="p0204"[^>]*>(.*?)</div>',original,re.S)
    planar_l23=paragraph and "实施例7" in paragraph[1] and "透镜L23是平面朝向物侧的平凸形状" in paragraph[1]
    en=source_tables(en_path.read_text());zh=source_tables(original)
    images=[]
    for label,(url,pinned) in zip(("a","b"),IMAGES,strict=True):
        p=cached(url,cache/(PUB+"-table1"+label+".png"))
        if digest(p)!=pinned:
            raise ValueError("The source raster differs from the verified Table 1 transcription.")
        images.append(dict(url=url,sha256=pinned))
    configs=[]
    for example in range(1,8):
        t=3*example-2
        geom=TABLE_ONE if example==1 else surfaces_from_table(en[t],example,planar_l23)
        if example>1 and geom!=surfaces_from_table(zh[t],example,planar_l23):
            raise ValueError(f"Different numeric surface cells in the two renderings of Table {t}.")
        if [r[1:] for r in en[t+1][1:]]!=[r[1:] for r in zh[t+1][1:]]:
            raise ValueError(f"Different numeric zoom cells in the two renderings of Table {t+1}.")
        configs.extend(solve(en[t+1],geom,example))
    return dict(publicationNumber=PUB,title="Zoom lens and camera device",sourceUrl=URL,sourceSha256=digest(en_path),
        originalLanguageUrl=ZH_URL,originalLanguageSha256=digest(zh_path),pdfUrl=PDF_URL,pdfSha256=PDF_HASH,tableOneImages=images,
        notes="The d-line refraction calculations stop at the final zoom-lens surface. Paragraph 0100 identifies Variable 3 as its distance to optical member PP. The physical sensor spacing is unspecified. The entrance pupil diameter is nominal f/F-number. Tables 1–21 cover seven examples; higher-order asphere coefficients do not enter the paraxial calculation.",
        configurations=configs)


def audit(folder,catalog):
    with closing(sqlite3.connect(catalog.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        catalog_pubs={v for v, in db.execute("SELECT DISTINCT publication FROM items")}
    inventory=[];all_pubs=set()
    for path in sorted(folder.glob("*.sqlite")):
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as source:
            pubs=set(); tables=[]
            for (name,) in source.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
                if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*",name):
                    raise ValueError(f"Unexpected SQLite identifier in {path.name}")
                if "publication_number" not in [r[1] for r in source.execute(f'PRAGMA table_info("{name}")')]:
                    continue
                tables.append(name)
                pubs.update(publication_key(v) for v, in source.execute(f'SELECT DISTINCT publication_number FROM "{name}"') if v)
        all_pubs.update(pubs)
        inventory.append(dict(name=path.name,sha256=digest(path),publicationTables=tables,publicationCount=len(pubs),
            coveredPublicationCount=len(pubs & catalog_pubs),missingPublications=sorted(pubs-catalog_pubs)))
    return len(catalog_pubs),inventory,len(all_pubs),len(all_pubs & catalog_pubs)


def build(folder,catalog,cache):
    covered,inventory,total,overlap=audit(folder,catalog)
    unmatched={p for db in inventory for p in db["missingPublications"]}
    if unmatched!={PUB}:
        raise ValueError(f"Missing publications changed; source review required: {sorted(unmatched)}")
    extra=supplemental(cache)
    return dict(schemaVersion=1,sourceCatalogSha256=digest(catalog),databases=inventory,
        supplementalPublications=[extra],
        sourceAgreementThresholdPct=1.0,
        summary=dict(catalogPublicationCount=covered,databaseCount=len(inventory),uniqueDatabasePublications=total,
            uniqueDatabasePublicationsInCatalog=overlap,supplementalPublicationCount=len(unmatched),
            supplementalConfigurations=len(extra["configurations"]),
            supplementalConfigurationsWithinThreshold=sum(r["sourceAgreement"]=="matched" for r in extra["configurations"])),
        coverageLevel="exact normalized publication identifier only; repeated versions do not establish new prescriptions, families or configurations")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder",type=Path,default=Path.home()/"Lens_Patent_DB/data")
    parser.add_argument("--cache",type=Path,default=Path.home()/".rayoptics-studio/patent-legacy-cache")
    parser.add_argument("--catalog",type=Path,default=STUDIO/"backend/app/data/patents.sqlite3")
    parser.add_argument("--output",type=Path,default=STUDIO/"backend/app/data/patent_legacy_audit.json")
    args=parser.parse_args()
    if not any(args.folder.glob("*.sqlite")):
        parser.error("--folder must contain the archived *.sqlite databases.")
    if not args.catalog.is_file():
        parser.error("--catalog must point to the Studio patent database.")
    data=build(args.folder,args.catalog,args.cache)
    args.output.write_text(json.dumps(data,ensure_ascii=False,allow_nan=False,indent=2)+"\n")
    print(data["summary"])
