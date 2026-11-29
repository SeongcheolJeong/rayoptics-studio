# RayOptics Studio

로컬에서 실행하는 독립형 렌즈 설계 플랫폼입니다. 브라우저 편집기와 Python API가 같은 주소에서 동작합니다. RayOptics 0.9.8이 모델 구성, 광선 추적, 수차 분석을 담당합니다. 프로젝트와 초안은 기본적으로 `~/.rayoptics-studio/`에 저장합니다. 첫 실행에서는 RayOptics의 Sasian Triplet 예제를 엽니다.

## 설치 및 실행

[GitHub Release v1.3.1](https://github.com/SeongcheolJeong/rayoptics-studio/releases/tag/v1.3.1)에서 필요한 파일을 받습니다.

| 파일 | 용도 |
| --- | --- |
| `rayoptics_studio-1.3.1-py3-none-any.whl` | 설계 편집기, RayOptics 백엔드, 광학 분석, 최적화, 온도별 PSF 및 CameraE2E 내보내기 |
| `rayoptics-studio-db-1.3.1.zip` | 검색 가능한 특허 기록 1,769건과 구성 822개의 SQLite 카탈로그 |
| `rayoptics-studio-results-1.3.1.zip` | 특허 해석 JSON·CSV·보고서, Sasian Triplet 온도별 회절 PSF 및 CameraE2E 영상 생성 결과 |
| `SHA256SUMS` | 위 세 파일의 SHA-256 검증 목록 |

GitHub CLI에 저장소 접근 권한이 있는 계정으로 로그인한 경우, 다음 명령으로 세 패키지를 받아 검증할 수 있습니다.

```sh
gh release download v1.3.1 --repo SeongcheolJeong/rayoptics-studio --dir rayoptics-release
cd rayoptics-release
shasum -a 256 -c SHA256SUMS
```

Python 3.12 이상 환경에서 Studio를 설치합니다. wheel에는 빌드된 웹 화면이 들어 있습니다.

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install ./rayoptics_studio-1.3.1-py3-none-any.whl
rayoptics-studio
```

브라우저에서 [설계 스튜디오](http://127.0.0.1:8766/)를 엽니다. 특허 검색과 저장된 해석을 함께 사용하려면 같은 릴리스의 DB와 결과 ZIP을 한 디렉터리에 풉니다. 아래 명령은 macOS와 Linux에서 실행할 수 있습니다.

```sh
mkdir -p "$HOME/.rayoptics-studio/data"
python -m zipfile -e rayoptics-studio-db-1.3.1.zip "$HOME/.rayoptics-studio/data"
python -m zipfile -e rayoptics-studio-results-1.3.1.zip "$HOME/.rayoptics-studio/data"
```

[특허 라이브러리](http://127.0.0.1:8766/#patents)에서 검색하거나 해석 보고서를 열 수 있습니다. DB만 설치한 상태에서도 처방을 검색하고 지원되는 구성을 설계 편집기로 불러올 수 있습니다. 기본 데이터 경로는 Studio 작업 디렉터리(`--home`) 아래의 `data`입니다. 별도 위치를 사용하는 경우 `rayoptics-studio --data-dir /path/to/data`로 실행합니다. 포트는 `--port`로 바꿀 수 있습니다.

### 소스에서 실행

Node.js 22.12 이상과 Python 3.12 이상이 필요합니다. 저장소 루트에서 실행합니다.

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -r backend/requirements.txt
npm ci
npm run build
python studio.py
```

UI 개발 서버는 백엔드가 실행 중일 때 `npm run dev`로 시작합니다. UI 빌드 후 `python -m pip wheel . --no-deps --wheel-dir release`로 앱 wheel을 만듭니다. 로컬 API 명세는 [OpenAPI](http://127.0.0.1:8766/docs)에 있습니다.

## 설계 흐름

1. **설계 스튜디오**에서 광선이나 처방표의 면을 선택합니다. Inspector에서 반경·두께·반구경·유리·코닉 상수·조리개 면을 편집하고 **변경 적용**을 누릅니다. 유리 카탈로그에서 제조사를 선택하고 재료명으로 검색해 d선 굴절률과 아베수를 비교한 뒤 적용할 수 있습니다. 광학계 탭에서 조리개, 초점, 시야, 파장을 설정할 수 있습니다. 레이아웃은 실제 교점과 면 프로파일을 같은 길이 축척으로 그립니다. 시야별 광선 숨기기, 렌즈군 확대, 드래그 이동, 전체 맞춤을 지원합니다.
2. **모델 라이브러리**에서 기본 예제, 저장한 버전 또는 로컬의 신뢰하는 ROA·ZMX·SEQ 렌즈를 엽니다. **새 설계**는 초점거리·입사동 직경·반시야각을 입력받아 N-BK7 단렌즈로 시작합니다. **버전 저장**은 현재 모델과 면 변수 메타데이터를 새 버전으로 보관합니다.
3. **광학 분석**에서 스폿, 이미지 X/Y 기하 MTF, 단색 회절 PSF·MTF, 왜곡, 주광선각, Ray fan, OPD fan, 파면, 상면만곡, 일차광학, 공차 민감도를 확인합니다. 분석 화면에서 시야, 파장, 동공 샘플링을 조절할 수 있습니다. 스폿은 도달한 광선의 중심 기준 RMS 반경(µm)이며 기하 MTF는 그 광선 분포의 푸리에 응답(lp/mm)입니다. 회절 분석은 선택한 시야·파장에서 추적된 동공 파면의 광경로차로 스칼라 FFT PSF를 계산합니다. PSF의 비간섭 MTF와 공간주파수 축, 동공 샘플 수, OPD RMS, 샘플링 경고를 함께 표시합니다. 현재 회절 분석은 중심 광학계, 평면상, 유한 상거리 및 근축 축척 조건을 사용합니다.
4. **AI 최적화**는 매 회차 실제 추적 결과에 가우시안 프로세스를 적합해 다음 후보를 고릅니다. 개선 후보를 적용하기 전에 현재값과 후보값, 목적함수, 변경된 변수를 비교합니다. 최적화는 기준 파장의 최악 시야에 대해 수행하며, 가용 동공 도달률과 EFL 변화 3% 제한을 확인합니다. 탐색 범위 안에서 개선 후보를 찾지 못하면 현재 설계를 유지합니다. Inspector에서 개별 변수도 선택할 수 있습니다.
5. **온도별 PSF**에서 온도에 따른 광선 분포·초점 편차를 비교합니다. **Diffraction PSF / MTF**의 **온도 처방**을 바꾸면 같은 열환경에서 계산한 단색 회절 PSF와 MTF도 볼 수 있습니다.
6. **내보내기**에서 RayOptics 네이티브 설계(ROA) 또는 **CameraE2E optics**(JSON)를 내려받습니다. CameraE2E 출력은 mm 단위의 축대칭 투과 렌즈, 축상 시야와 하나 이상의 비축 시야를 사용합니다. **모든 온도의 PSF 포함**이 기본값입니다. 상대조도와 분광 투과율을 1로 두는 가정을 확인하고 **파일 다운로드**를 누릅니다.

이 플랫폼의 광학 결과는 모델 계산값입니다. 기하 MTF 및 기하 PSF에는 회절, 코팅 손실, 산란, 실물 렌즈 측정값이 포함되지 않습니다. 자동 최적화는 현재 mm 처방을 지원합니다. 가져온 렌즈의 수치 수렴이나 지원 프로파일에 따라 개별 분석 및 외부 출력의 가용성이 달라집니다.

## 열환경과 센서면

[온도별 PSF 화면](http://127.0.0.1:8766/#thermal)에서 기본 −20, 20, 60 °C를 원하는 온도 2~9개로 바꿀 수 있습니다. 가져온 처방에 기준 온도가 있으면 그 온도에서 시작합니다. 기준 온도는 입력 처방의 치수와 굴절률에 대응합니다. 경통의 축방향 선팽창계수와 마지막 렌즈–센서 간격의 고정 여부를 입력한 뒤 **조건 적용**을 누릅니다. 설정은 초안, 버전, 내려받은 ROA에 보존됩니다.

- 각 온도에서 유리의 분산·굴절률, 반경과 중심 두께, 경통이 정하는 공기 간격을 반영한 처방을 따로 계산합니다. 물체 거리와 사용자 초점 이동량은 유지합니다. 기본 경통 CTE 23 ppm/K는 사용자가 바꿀 수 있는 가정값입니다.
- 기하 PSF 비교는 선택한 시야·파장에서 주광선을 원점으로 삼고, 모든 온도에 동일한 길이 축척과 강도 눈금을 적용합니다. 스폿 RMS는 교점의 무게중심 기준입니다. 양의 근축 초점 편차는 센서 뒤쪽에 초점이 맺힌다는 의미입니다.
- SCHOTT 유리는 배포된 opticalglass 카탈로그의 유리별 열광학 계수와 −30~70 °C 선팽창계수를 사용합니다. 대기압은 101325 Pa, 지원 파장은 365~1014 nm입니다. 다른 유리 또는 범위는 **재질별 열 계수 직접 지정**에서 상대 dn/dT, CTE, 적용 범위, 출처를 입력할 수 있습니다. 직접 입력한 dn/dT는 파장에 공통인 선형 계수입니다. [SCHOTT TIE-19](https://media.schott.com/api/public/content/0dcd87a2d36942a3946d033f0a9065e6?v=30bde1df)
- 이 모델은 렌즈 전체가 지정 온도에 도달한 정상 상태와 자유 열팽창을 가정합니다. 온도 구배, 열응력, 코팅·접착제 변형은 별도의 열·구조 해석이 필요합니다. 열팽창계수가 다른 유리를 접합한 면은 오류로 알려줍니다. 센서 소자의 온도별 암전류·노이즈는 CameraE2E에서 별도로 설정합니다.

## CameraE2E에서 온도별 PSF 사용

**PSF 계산 방식**에서 빠른 기하 추적과 동공 파면 FFT 기반 회절 추적을 선택할 수 있습니다. 기하 PSF는 65×65 격자에 광선 에너지를 누적합니다. 회절 PSF는 온도·시야·파장별 파면을 전파하고, 결과를 동일한 물리 격자로 변환합니다. 각 회절 커널은 원본 FFT 에너지의 99% 이상을 보존하고, 변환 전후 픽셀 간격과 보존 에너지 비율을 기록합니다. Studio의 동공 샘플링은 각 온도·시야·파장의 파면 변화와 FFT 경계 에너지를 검사합니다. 자동 확장 출력은 33×33에서 시작해 필요한 조건에서만 65×65, 129×129, 257×257로 올립니다. 표준 모드의 상한은 65×65입니다. 요청한 모든 조건에서 샘플링 기준을 충족해야 파일이 생성됩니다.

회절 분석 화면과 회절 출력의 각 조건에는 원형 입사동공 안에서 시도한 샘플 수, 유효한 OPD 수, 개구에 막힌 샘플 수와 최초 차단면, 추적 또는 OPD 계산 실패 수가 표시됩니다. 개구에 막힌 동공 위치의 복소 진폭은 0으로 처리합니다. 이 마스크는 PSF의 모양에 반영되며, 영상의 절대 밝기를 계산하려면 별도의 투과율과 상대조도 모델이 필요합니다.

두 방식 모두 렌즈의 모든 고유 시야 반경·파장을 사용하고, 전체 온도·시야·파장에 같은 물리적 픽셀 간격을 적용합니다. 각 온도의 유효초점거리, 이상 상고와 주광선 상고, 광선 도달수, 재질 데이터 출처가 파일에 함께 들어갑니다. 각 PSF의 에너지 합은 1입니다.

```python
import json
from pathlib import Path
from pyisetcam.optics import oi_create, oi_compute

path = Path("Sasian-Triplet-thermal.geometric.optics.json")
bundle = json.loads(path.read_text(encoding="utf-8"))
print(bundle["thermal"]["temperatures_c"])
oi = oi_create("raytrace", path, temperature_c=60.0)  # 파일에 저장된 온도 선택
# scene은 해당 렌즈의 물체 거리, 시야 범위 및 파장 범위에 맞게 준비합니다.
image = oi_compute(oi, scene)
```

`temperature_c`를 생략하면 기준 온도를 사용합니다. 기록된 온도 사이의 보간과 범위를 벗어난 외삽은 지원하지 않습니다. 파일 최상위에는 기존 `camerae2e.rayoptics.v1` 기준 온도 입력이 있으며 `thermal`에는 `camerae2e.rayoptics.thermal.v1` 형식으로 다른 온도의 전체 광학 입력이 담깁니다. 온도 선택 인자가 없는 이전 버전의 CameraE2E에서는 선택한 `thermal.states` 항목의 `optics` 사전을 `oi_create("raytrace", optics)`에 전달할 수 있습니다.

내보내기 API는 `POST /api/models/{id}/studio/export`입니다. `{"acceptApproximateRadiometry":true,"temperatureMode":"all"}`은 저장된 모든 온도를, `"temperatureMode":"nominal"`은 기준 처방 하나를 출력합니다. `thermal`에 다른 설정을 넘기면 해당 요청에 적용됩니다. `psfKind`는 `"geometric"`(기본) 또는 `"diffraction"`입니다. 회절 출력에는 `"diffractionSampling":"extended"`를 추가해 자동 확장을 선택할 수 있습니다. API의 기본값은 `"standard"`입니다. 기존 단일 온도 API 요청과의 호환을 위해 두 온도 관련 필드를 모두 생략하면 단일 처방을 출력합니다.

## 특허 렌즈 라이브러리

[특허 렌즈](http://127.0.0.1:8766/#patents)에서 공개번호, 회사·브랜드, 실시예 제목, 처방 ID 또는 구성 ID로 검색합니다. 예를 들어 `p0248:wide-angle`은 Canon 광각 구성을 찾습니다. **설계에서 열 수 있음** 필터를 적용하고 줌·초점 구성을 선택한 뒤 **설계에서 열기**를 누르면 편집 가능한 모델이 열립니다. 면을 수정한 작업은 **버전 저장**으로 작업 공간에 저장합니다.

처방 상세에서 구성별 곡률·간격·분산·개구와 출처를 확인할 수 있습니다. 원문 색인, 실시예, 줌·초점 구성은 서로 다른 단위입니다. 같은 특허의 공개공보와 등록공보도 각 공개번호로 검색할 수 있습니다. Optical Bench의 브랜드는 색인의 제품명을 따릅니다.

[Studio 추적 결과](http://127.0.0.1:8766/#patents?status=measured)에는 특허의 센서면과 작동 F수를 적용해 다시 추적한 구성별 결과가 있습니다. RMS는 도달한 광선의 무게중심 기준 기하 스폿 반경입니다. 각 구성에서 중심·중간·최외곽 시야를 계산하므로 서로 다른 줌 위치의 최외곽 값에는 실제 시야각도 함께 확인해야 합니다. 투과한 광선의 개수는 입사동공의 균일 격자를 기준으로 집계합니다. 특허에 유리의 굴절률과 아베수만 있으면 모델 유리를 사용합니다. 이 자료로 실제 제품의 투과율이나 온도 계수를 정할 수는 없습니다.

SQLite 카탈로그는 DB 패키지에, 추적 결과 JSON은 실행 결과 패키지에 들어 있습니다. 자료를 갱신하려면 원본 수집 폴더가 있는 컴퓨터에서 `python tools/build_patent_catalog.py --workspace <CameraE2E 작업공간> --upstream <Lens_Patent_DB 경로>`를 실행합니다. Studio를 실행한 뒤 `python tools/trace_patent_cases.py --output cases.json p0248:wide-angle`로 같은 분석을 다시 계산할 수 있습니다.

### 전체 DB 분석 파일

특허 렌즈 화면 상단의 **전체 결과 ZIP**에서 현재 카탈로그의 모든 검색 기록과 계산 결과를 ZIP으로 저장합니다. `records.json`의 구성 ID는 면별 처방에 연결되고, 원천 URL은 같은 공개번호의 실시예 파일이나 공보에 연결됩니다. 같은 공개번호라도 실시예가 다르면 서로 다른 모델입니다.

- `native_configurations.csv`에는 d선의 근축 유효초점거리(EFL), 마지막 광학면 기준 후초점거리(BFL), 공보와의 차이 및 계산 제한이 있습니다. 불명확한 가변 간격과 확인된 원문 보정은 JSON에 면 번호와 함께 기록됩니다.
- `diffraction_fields.csv`에는 광축과 최외곽 시야의 단색 MTF50(X/Y), EE80 반경 및 동공 표본 수가 있습니다. 해석 격자의 광로차 조건을 충족하지 못하면 해당 측정값은 비어 있습니다.
- `patent_source_analysis.json`과 `patent_documents.json`은 각각 파일에서 복원한 광학계의 결과와 공식 문헌에 기재된 사양을 담습니다. `patent_legacy_audit.json`에는 과거 수집 DB별 공개번호 대조와 추가 공보의 결과가 있습니다.

원천 데이터가 있는 컴퓨터에서 `tools/analyze_patent_paraxial.py`, `tools/trace_patent_cases.py`, `tools/trace_patent_diffraction.py`로 Studio 구성을 재해석할 수 있습니다. 공식 사양표는 `tools/analyze_patent_documents.py`, 과거 DB의 공개번호 대조와 추가 공보 계산은 `tools/analyze_patent_legacy.py`로 재생성합니다.

외부 원천 모델을 재계산하려면 수집 당시의 CameraE2E 체크아웃, 해당 파서의 의존성이 설치된 Python 환경, 원천 파일이 필요합니다. `tools/analyze_patent_sources.py --help`에서 원천 작업공간, 카탈로그, 색인 캐시, 동공 격자 인자를 확인합니다. 배포 결과는 17×17 격자와 9×9 격자를 비교한 뒤 RMS 차이가 10%를 넘는 시야를 33×33으로 다시 계산했습니다.

### 데이터 패키지 재생성

배포 관리자는 `python tools/package_studio_data.py --source-release /path/to/original-release --output release`로 DB 및 결과 ZIP을 다시 만들 수 있습니다. 원본 v1.3.0 배포 파일을 입력으로 사용합니다. 패키지별 매니페스트에는 출처, 파일 크기와 SHA-256이 들어 있습니다. 배포용 SQLite는 원본 CSV의 로컬 절대경로를 상대경로로 변환합니다. 두 패키지는 배포 DB의 체크섬과 해석에 사용한 원본 DB의 체크섬을 함께 기록합니다.

## 검증

백엔드 테스트에는 `httpx`가 필요합니다. UI 빌드 후 저장소 루트에서 `python -m pip install ".[test]"`를 실행합니다. 단위 테스트는 `backend`에서 `python -m unittest discover -s tests`로 실행합니다. CameraE2E 소비자 검증에는 해당 패키지가 추가로 필요합니다. 브라우저 회귀 테스트는 소스의 Node 의존성과 Playwright Chromium을 설치한 뒤 `npm run build`, `npm run test:ui`로 실행합니다. 설치된 Chrome을 쓰려면 `STUDIO_BROWSER_CHANNEL=chrome`, 특정 Python 환경은 `STUDIO_PYTHON=/absolute/path/to/python`으로 지정합니다.

[RayOptics 공식 문서](https://ray-optics.readthedocs.io/en/latest/)
