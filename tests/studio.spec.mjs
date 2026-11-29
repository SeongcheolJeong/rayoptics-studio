import { test, expect } from "@playwright/test";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { copyFile, mkdir, mkdtemp, readFile, rm } from "node:fs/promises";
import { homedir, tmpdir } from "node:os";
import { existsSync } from "node:fs";
import { join } from "node:path";
import { createServer } from "node:net";

const studioHome = process.env.RAYOPTICS_STUDIO_HOME || join(homedir(), ".rayoptics-studio");
const patentData = process.env.RAYOPTICS_STUDIO_DATA_DIR || join(studioHome, "data");
if (process.env.RAYOPTICS_STUDIO_DATA_DIR && !existsSync(patentData)) {
  throw new Error(`Configured RAYOPTICS_STUDIO_DATA_DIR is missing: ${patentData}`);
}
const hasResults = [
  "patent_case_studies.json", "patent_diffraction.json", "patent_source_analysis.json",
  "patent_documents.json", "patent_paraxial.json", "patent_legacy_audit.json", "patent_report.html",
].some(name => existsSync(join(patentData, name)));
let server, scratch, base;

async function startStudio(home, dataDirectory) {
  const socket = createServer();
  socket.listen(0, "127.0.0.1");
  await once(socket, "listening");
  const port = socket.address().port;
  await new Promise((resolve) => socket.close(resolve));
  const base = `http://127.0.0.1:${port}`;
  const server = spawn(
    process.env.STUDIO_PYTHON || "python",
    ["studio.py", "--home", home, "--data-dir", dataDirectory, "--port", String(port)],
    { stdio: "ignore" },
  );
  await expect
    .poll(
      async () => {
        if (server.exitCode !== null)
          throw new Error(`Studio exited with ${server.exitCode}`);
        return fetch(base + "/api/health")
          .then((r) => r.ok)
          .catch(() => false);
      },
      { timeout: 30_000 },
    )
    .toBe(true);
  return {server, base};
}

test.beforeAll(async () => {
  scratch = await mkdtemp(join(tmpdir(), "rayoptics-studio-ui-"));
  ({base, server} = await startStudio(scratch, patentData));
});

async function stopStudio(server) {
  if (server && server.exitCode === null && server.signalCode === null) {
    const stopped = once(server, "exit");
    server.kill("SIGTERM");
    await stopped;
  }
}

test.afterAll(async () => {
  await stopStudio(server);
  if (scratch) await rm(scratch, { recursive: true, force: true });
});

async function ready(page) {
  await expect(page.locator(".st-save-state")).toHaveText("초안 저장됨");
}
async function openStudio(page) {
  await page.goto(base);
  await ready(page);
  await expect(
    page.getByRole("heading", { name: "Sasian Triplet", exact: true }),
  ).toBeVisible();
}
test("trace a surface edit, undo, save, reopen and download both optical formats", async ({
  page,
}) => {
  await openStudio(page);
  await expect(page.locator(".sp-ray")).toHaveCount(14);
  const radius = page.getByRole("spinbutton", {
    name: "곡률 반경",
    exact: true,
  });
  const initial = await radius.inputValue();
  await radius.fill("24.1");
  await page.getByRole("button", { name: "변경 적용", exact: true }).click();
  await ready(page);
  await expect(page.locator(".st-prescription tbody tr").first()).toContainText(
    "24.100",
  );
  await page.getByRole("button", { name: "실행 취소", exact: true }).click();
  await ready(page);
  await expect(radius).toHaveValue(initial);
  await page.getByRole("button", { name: "버전 저장", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("설계 이름").fill("Triplet revision");
  await dialog.getByRole("button", { name: "버전 저장", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  await page.getByRole("button", { name: "모델 라이브러리" }).click();
  await page.getByRole("button", { name: "저장한 버전" }).click();
  await page.getByRole("button", { name: /Triplet revision/ }).click();
  await ready(page);
  await expect(
    page.getByRole("heading", { name: "Triplet revision" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "내보내기", exact: true }).click();
  let pending = page.waitForEvent("download");
  await dialog.getByRole("button", { name: "파일 다운로드" }).click();
  const native = await pending;
  expect(native.suggestedFilename()).toMatch(/\.roa$/);
  const readback = await page.request.post(base + "/api/studio/import", {
    multipart: {
      file: {
        name: "Roundtrip.roa",
        mimeType: "application/octet-stream",
        buffer: await readFile(await native.path()),
      },
    },
  });
  expect(readback.ok()).toBe(true);
  expect((await readback.json()).model.surfaces[1].radius).toBeCloseTo(
    Number(initial),
    8,
  );
  await page.getByRole("button", { name: "내보내기", exact: true }).click();
  await dialog.getByText("CameraE2E optics", { exact: true }).click();
  await expect(
    dialog.getByRole("button", { name: "파일 다운로드" }),
  ).toBeDisabled();
  await dialog.getByRole("checkbox").check();
  pending = page.waitForEvent("download");
  await dialog.getByRole("button", { name: "파일 다운로드" }).click();
  const optics = await pending;
  const lut = JSON.parse(await readFile(await optics.path(), "utf8"));
  expect(lut.raytrace.psf).toBeTruthy();
  expect(lut.thermal.temperatures_c).toEqual([-20, 20, 60]);
  expect(lut.raytrace.temperature_c).toBe(20);
  expect(lut.thermal.states.map((s) => s.temperature_c)).toEqual([-20, 60]);
});

test("thermal conditions persist, drive three PSFs and match the export dialog", async ({ page }) => {
  await page.goto(base + "/#thermal");
  await ready(page);
  const cards = page.locator(".th-psf-card");
  await expect(cards).toHaveCount(3);
  await expect(cards.nth(1)).toContainText("기준");
  await expect(page.getByRole("img", { name: "온도에 따른 근축 초점 편차" })).toBeVisible();
  const temps = page.getByRole("textbox", { name: "비교 온도 (°C)" });
  await temps.fill("-10, 35");
  await expect(page.getByRole("button", { name: "조건 적용" })).toBeDisabled();
  await temps.fill("35, 20, -10");
  await page.getByLabel("센서 장착").selectOption("fixed-gap");
  await page.getByRole("button", { name: "조건 적용" }).click();
  await expect(cards.last()).toContainText("35 °C");
  await page.reload();
  await expect(temps).toHaveValue("-10, 20, 35");
  await expect(page.getByLabel("센서 장착")).toHaveValue("fixed-gap");
  await page.getByRole("button", { name: "내보내기", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByText("CameraE2E optics", { exact: true }).click();
  await expect(dialog.getByLabel("출력 온도")).toHaveValue("all");
  await expect(dialog).toContainText("-10 / 20 / 35 °C");
  await dialog.getByRole("checkbox").check();
  await dialog.getByText("온도·경통 조건 편집").click();
  await dialog.getByRole("textbox", { name: "비교 온도 (°C)" }).fill("-5, 20, 30");
  const download = dialog.getByRole("button", { name: "파일 다운로드" });
  await expect(download).toBeDisabled();
  await dialog.getByRole("button", { name: "조건 적용" }).click();
  await expect(download).toBeEnabled();
  const fileEvent = page.waitForEvent("download");
  await download.click();
  const file = await fileEvent;
  const optics = JSON.parse(await readFile(await file.path(), "utf8"));
  expect(optics.thermal.temperatures_c).toEqual([-5, 20, 30]);
  expect(optics.thermal.settings.sensorMount).toBe("fixed-gap");
  expect(optics.raytrace.psf_kind).toBe("geometric");
});

test("compare a traced AI proposal, apply it, undo, and inspect wavefront analysis", async ({
  page,
}) => {
  await openStudio(page);
  await page.getByRole("button", { name: "AI 최적화" }).click();
  await page.getByLabel("설계 목표").selectOption("spot");
  await page.getByRole("button", { name: "최적화 실행" }).click();
  const apply = page.getByRole("button", { name: "후보 적용" });
  await expect(apply).toBeEnabled({ timeout: 35_000 });
  await apply.click();
  await ready(page);
  await page.getByRole("button", { name: "설계 스튜디오" }).click();
  await page.getByRole("button", { name: "실행 취소" }).click();
  await ready(page);
  await page.getByRole("button", { name: "광학 분석" }).click();
  await expect(page.locator(".sp-spot")).toHaveCount(2);
  await page.getByLabel("파장", { exact: true }).selectOption("0");
  await page.getByRole("button", { name: "Geometric MTF" }).click();
  await expect(page.locator(".sp-chart-paper svg")).toBeVisible();
  await page.getByRole("button", { name: "Wavefront", exact: true }).click();
  await expect(page.getByRole("img", { name: "Wavefront" })).toBeVisible();
});

test("inspect a thermal wavefront then export its real diffraction PSFs", async ({ page }) => {
  await page.goto(base + "/#analysis/diffraction");
  await ready(page);
  await expect(page.getByLabel("회절 동공 샘플링")).toHaveValue("auto");
  await page.getByLabel("회절 온도 처방").selectOption("60");
  await expect(page.getByText("온도 처방 계산 근거")).toBeVisible();
  await page.getByRole("button", { name: "내보내기", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByText("CameraE2E optics", { exact: true }).click();
  await dialog.getByLabel("PSF 계산 방식").selectOption("diffraction");
  await expect(dialog.getByLabel("동공 샘플링 범위")).toHaveValue("extended");
  await dialog.getByRole("checkbox").check();
  const pending = page.waitForEvent("download", { timeout: 70_000 });
  await dialog.getByRole("button", { name: "파일 다운로드" }).click();
  const file = await pending;
  expect(file.suggestedFilename()).toMatch(/\.diffraction\.optics\.json$/);
  const lut = JSON.parse(await readFile(await file.path(), "utf8"));
  expect(lut.raytrace.psf_kind).toBe("diffraction");
  expect(lut.raytrace.diffraction_sampling).toBe("extended");
  expect(lut.raytrace.diffraction_included).toBe(true);
  expect(lut.thermal.states.map((s) => s.temperature_c)).toEqual([-20, 60]);
  expect(lut.thermal.states[1].optics.raytrace.psf.sample_spacing_mm).toEqual(lut.raytrace.psf.sample_spacing_mm);
});

test("diffraction keeps aperture attribution and trace-only failures visible after a rejected calculation", async ({ page }) => {
  const pupilAccounting = {
    attempted: 197, valid: 10, apertureBlocked: 185, traceFailed: 2,
    incompleteRay: 0, opdFailed: 0, unresolved: 2, status: "partial",
    blockedBySurface: [
      { surfaceIndex: 2, surfaceLabel: null, count: 183 },
      { surfaceIndex: null, surfaceLabel: null, count: 2 },
    ],
    failures: [{
      category: "trace", kind: "TraceMissedSurfaceError", message: "The ray missed the next surface.",
      surfaceIndex: 3, surfaceLabel: null, count: 2,
    }],
  };
  await page.route("**/analysis/diffraction", (route) =>
    route.fulfill({ status: 422, json: { detail: "Only 10/197 pupil rays returned finite OPD.", pupilAccounting } }),
  );
  await page.goto(base + "/#analysis/diffraction");
  const report = page.getByRole("region", { name: "동공 샘플 진단" });
  await expect(report).toContainText("개구 차단 93.9%");
  await expect(report).toContainText("S2 183개");
  await expect(report).toContainText("차단면 미상 2개");
  await expect(report).toContainText("유효 OPD 샘플 10 / 197");
  await expect(report).toContainText("광선 추적 실패 2개");
  await expect(report).toContainText("OPD 계산 실패 0개");
  await report.getByText("오류 원인 보기").click();
  await expect(report.getByText(/S3 · TraceMissedSurfaceError/)).toBeVisible();
  await expect(page.locator(".sd-heat")).toHaveCount(0);
});

test("mobile selection brings the correct surface into view and reload restores the draft", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await openStudio(page);
  await page.getByRole("button", { name: "Surface 03 선택" }).click();
  await expect(page.getByLabel("선택한 면")).toHaveValue("3");
  await expect(
    page.getByRole("heading", { name: "Inspector" }),
  ).toBeInViewport();
  await page
    .getByRole("spinbutton", { name: "곡률 반경", exact: true })
    .fill("-24.2");
  await page.getByRole("button", { name: "변경 적용" }).click();
  await ready(page);
  await page.reload();
  await ready(page);
  await expect(page.locator(".st-prescription tbody tr").nth(2)).toContainText(
    "-24.200",
  );
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
});

test("a second tab opens the latest draft as a separate editing session", async ({
  page,
  context,
}) => {
  await openStudio(page);
  const second = await context.newPage();
  await openStudio(second);
  const id = (p) =>
    p.evaluate(
      () =>
        JSON.parse(sessionStorage.getItem("rayoptics.studio.last-model.v1")).id,
    );
  expect(await id(second)).not.toBe(await id(page));
  await second
    .getByRole("spinbutton", { name: "곡률 반경", exact: true })
    .fill("25");
  await second.getByRole("button", { name: "변경 적용" }).click();
  await ready(second);
  await page.reload();
  await ready(page);
  await expect(
    page.getByRole("spinbutton", { name: "곡률 반경", exact: true }),
  ).toHaveValue("23.713");
});

test("catalog selection changes a real glass, and diffraction and tolerancing use the traced model", async ({
  page,
}) => {
  await openStudio(page);
  await page.getByRole("button", { name: "카탈로그 찾기" }).click();
  await page.getByRole("textbox", { name: "유리 이름 검색" }).fill("N-BK7");
  await page
    .getByRole("button", { name: "Schott N-BK7 선택", exact: true })
    .click();
  await page.getByRole("button", { name: "변경 적용" }).click();
  await ready(page);
  await expect(page.locator(".st-prescription tr.selected")).toContainText(
    "N-BK7",
  );
  await page.getByRole("button", { name: "실행 취소", exact: true }).click();
  await ready(page);
  await expect(page.locator(".st-prescription tr.selected")).toContainText(
    "N-LAK9",
  );
  await page.getByRole("button", { name: "광학 분석" }).click();
  await page.getByRole("button", { name: "Diffraction PSF / MTF" }).click();
  await expect(page.getByText("Valid pupil rays", { exact: true })).toBeVisible(
    { timeout: 20_000 },
  );
  await expect(page.getByText("Nominal cutoff", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Tolerance sweep" }).click();
  await page.getByRole("button", { name: "공차 분석 실행" }).click();
  await expect(page.locator(".st-tol-table tbody tr")).toHaveCount(12);
});

test("Studio starts without datasets and detects installing a separate patent DB", async ({ page }) => {
  const home = await mkdtemp(join(tmpdir(), "studio-optional-install-"));
  const data = join(home, "separate-data");
  const local = await startStudio(home, data);
  try {
    await page.goto(local.base);
    await ready(page);
    await page.getByRole("button", {name: "특허 렌즈", exact:true}).click();
    const prompt = page.getByRole("alert").filter({has:page.getByRole("button", {name:"다시 시도"})}).first();
    await expect(prompt).toContainText("DB ZIP");
    await expect(prompt).toContainText(data);
    await expect(page.getByRole("button", {name:"전체 결과 ZIP"})).toHaveCount(0);
    // A code-only checkout exercises the installer prompt. With the optional DB
    // available also exercise real hot installation and a native prescription.
    if (existsSync(join(patentData, "patents.sqlite3"))) {
      await mkdir(data);
      await copyFile(join(patentData, "patents.sqlite3"), join(data, "patents.sqlite3"));
      await prompt.getByRole("button", {name:"다시 시도"}).click();
      await expect(prompt).toContainText("Results ZIP");
      await page.getByRole("searchbox", {name:"특허 검색",exact:true}).fill("p0248");
      await expect(page.locator(".pt-total")).toHaveText("1건");
      const config = page.getByLabel("특허 설계 구성");
      await config.selectOption("p0248:wide-angle");
      await page.getByRole("button", {name:"설계에서 열기"}).click();
      await expect(page.getByRole("heading",{name:/p0248 · wide-angle/})).toBeVisible();
    }
  } finally {
    await stopStudio(local.server);
    await rm(home, {recursive:true,force:true});
  }
});

test.describe("installed patent analysis library", () => {
  test.skip(!hasResults, "Install the optional Results ZIP and set RAYOPTICS_STUDIO_DATA_DIR to run full patent evidence checks.");
test("open an exact patent configuration, review its original surface table, and restore the catalog selection", async ({ page }) => {
  await openStudio(page);
  await page.getByRole("button", {name: "특허 렌즈", exact: true}).click();
  await page.getByLabel("특허 기록 유형").selectOption("measured");
  await page.getByLabel("특허 검색", {exact:true}).fill("p0014");
  await expect(page.locator(".pt-total")).toHaveText("1건");
  const configurations = page.getByLabel("특허 설계 구성");
  await configurations.selectOption("p0014:intermediate");
  const study = page.getByRole("region", {name:"Studio 추적 결과"});
  await expect(study).toContainText("587.6 nm");
  await expect(study.locator("tbody tr")).toHaveCount(3);
  await page.getByText("구성별 처방면 표", {exact:true}).click();
  await expect(page.locator(".pt-surface-scroll tbody tr")).toHaveCount(28);
  await page.getByText("수록값 출처와 기존 분석", {exact:true}).click();
  await page.getByText("보관된 기하 추적 데이터", {exact:true}).click();
  await page.getByLabel("기존 추적 파장").selectOption({label:"650 nm"});
  await expect(page.locator(".pt-archive tbody tr")).toHaveCount(5);
  const opening = page.waitForResponse(r => r.url().endsWith("/p0014/open"));
  await page.getByRole("button", {name:"설계에서 열기"}).click();
  const result = await opening;
  expect(result.ok()).toBe(true);
  expect((await result.json()).workbench.lensPatent.simulationId).toBe("p0014:intermediate");
  await expect(page.getByRole("heading", {name:/Canon .*p0014 · intermediate/})).toBeVisible();
  await page.goBack();
  await expect(configurations).toHaveValue("p0014:intermediate");
  await page.goto(base + "/#patents?q=CH314381");
  const detail = page.getByRole("region", {name:"특허 처방 상세"});
  await expect(detail.getByRole("link", {name:"Optical Bench 색인", exact:true})).toHaveAttribute("href", /photonstophotos\.net/);
  await expect(detail.getByRole("button", {name:"설계에서 열기"})).toHaveCount(0);
});

test("full patent analysis downloads the coverage archive", async ({ page }) => {
  await page.goto(base + "/#patents?id=p0014&cfg=p0014%3Aintermediate");
  const coverage = page.getByRole("region", { name: "특허 전체 분석 현황" });
  const summary = await (await page.request.get(base + "/api/studio/patents/analysis/summary")).json();
  await expect(coverage).toContainText(`근축 계산 ${summary.paraxialComputed}개`);
  await expect(coverage).toContainText(`회절 계산 ${summary.diffractionComputedFields} / ${summary.diffractionFields}시야`);
  await expect(coverage.getByRole("link", { name: "이전 수집 DB 대조 · 추가 공보" })).toHaveAttribute("href", "/api/studio/patents/analysis/archives");
  await expect(coverage.getByRole("link", { name: "해석 보고서", exact: true })).toHaveAttribute("href", "/api/studio/patents/analysis/report");
  const downloading = page.waitForEvent("download");
  await coverage.getByRole("button", { name: "전체 결과 ZIP" }).click();
  const archive = await downloading;
  expect(archive.suggestedFilename()).toBe("Patent-Lens-Full-Analysis.zip");
  expect((await readFile(await archive.path())).subarray(0, 2).toString()).toBe("PK");

});

test("native patent results expose wave sampling limits and corrected source EFL", async ({ page }) => {
  await page.goto(base + "/#patents?id=p0014&cfg=p0014%3Aintermediate");
  const details = page.getByRole("region", { name: "특허 처방 상세" });
  await details.getByRole("button", { name: "회절", exact: true }).click();
  const wave = details.getByRole("region", { name: "선택 구성 회절 결과" });
  await expect(wave).toContainText("91.74");
  await expect(wave).toContainText("6.65");
  await wave.getByText("표본과 주파수 해상도", { exact: true }).click();
  await expect(wave).toContainText("14.72 lp/mm");

  await page.goto(base + "/#patents?id=p0015&cfg=p0015%3Aintermediate");
  await details.getByRole("button", { name: "회절", exact: true }).click();
  await expect(wave).toContainText("Pupil OPD changes");
  await expect(wave.locator(".pt-unresolved")).toHaveCount(1);

  await page.goto(base + "/#patents?id=p0352&cfg=p0352%3Aintermediate");
  await expect(details.getByLabel("구성 사양과 출처")).toContainText("공시 초점거리37.96");
  const firstOrder = details.getByRole("region", { name: "선택 구성 근축 결과" });
  await expect(firstOrder).toContainText("37.964");
  await details.getByText("수록값 출처와 기존 분석", {exact: true}).click();
  await expect(details.locator(".pt-source-list")).toContainText("초기 DB 초점거리1 mm");
});

test("publication-only models and official table evidence remain selectable on a narrow display", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(base + "/#patents?id=pub-CN104101985");
  const related = page.getByRole("region", { name: "공개번호로 연결된 자료 분석" });
  const choose = related.getByLabel("연결 자료 선택");
  await choose.selectOption({ label: "CN104101985_Example01P.txt" });
  await expect(related.getByRole("heading", { name: "CN104101985_Example01P.txt", exact: true })).toBeVisible();
  await expect(related).toContainText("35.19");
  const response = await page.request.get(base + "/api/studio/patents/pub-CN104101985");
  const original = (await response.json()).sources.find(s => s.opticalAnalysis?.fileName === "CN104101985_Example01P.txt");
  const field = original.opticalAnalysis.configurations[0].raytrace.fields[0];
  const primary = related.getByRole("table", { name: /기본 동공 격자/ }).locator("tbody");
  await expect(primary).toContainText(field.rmsUm.toLocaleString("en-US", { maximumFractionDigits: 3 }));
  await expect(primary).toContainText(`${field.admitted} / ${field.attempted}`);
  await choose.selectOption({ label: "CN104101985_Example01P.zmx" });
  await expect(related.locator(".pt-analysis-issues")).toBeVisible();
  await expect(related.locator("tbody")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "설계에서 열기" })).toHaveCount(0);

  await page.goto(base + "/#patents?id=pub-EP1357414A1");
  await choose.selectOption({ label: "EP1357414A1 · EPO 원문 표" });
  await expect(related.locator("tbody tr")).toHaveCount(7);
  await expect(related.locator("tbody tr").first()).toContainText("3.33");
  await expect(related.locator("tbody tr").first()).toContainText("2.88");
  await expect(related.getByRole("link", { name: "출처" })).toHaveAttribute("href", /data\.epo\.org/);
  const panel = await related.boundingBox();
  expect(panel.width).toBeLessThanOrEqual(390);
});

test("patent triage filters select the affected configuration and analysis", async ({ page }) => {
  await page.goto(base + "/#patents?id=p0015&status=unresolved");
  const filter = page.getByLabel("특허 기록 유형");
  const details = page.getByRole("region", { name: "특허 처방 상세" });
  await expect(filter).toHaveValue("unresolved");
  await expect(details.getByRole("region", { name: "선택 구성 회절 결과" })).toContainText("수치 검증 기준 미충족");
  await filter.selectOption("mismatch");
  await expect(details.getByRole("region", { name: "선택 구성 근축 결과" })).toContainText("공시 EFL과 1% 초과 차이");
  await filter.selectOption("blocked");
  await expect(page.locator(".pt-results-list button").first()).toBeVisible();
  await expect(page.locator(".pt-total")).not.toHaveText("0건");
});

test("normal patent search discovers a supplemental publication independently of the current catalog", async ({ page }) => {
  await page.goto(base + "/#patents");
  const coverage = page.getByRole("region", { name: "특허 전체 분석 현황" });
  await expect(coverage).toBeVisible();
  const inventory = await coverage.innerText();
  const search = page.getByRole("searchbox", { name: "특허 검색", exact: true });
  await search.fill("CN101923208B");
  const extra = page.getByRole("region", { name: "이전 수집 문헌" });
  await expect(extra).toContainText("CN101923208B");
  await expect(extra.getByRole("link", { name: "공보 원문" })).toHaveAttribute("href", /patents\.google\.com\/patent\/CN101923208B/);
  await extra.getByText(/실시예별 근축 결과/).click();
  await expect(extra.locator("tbody tr")).toHaveCount(14);
  await expect(extra.locator("tbody tr").first()).toContainText("광각");
  await expect(extra.getByRole("button", { name: "설계에서 열기" })).toHaveCount(0);
  expect(await coverage.innerText()).toBe(inventory);
  await search.fill("p0014");
  await expect(extra).toHaveCount(0);
  await expect(page.locator(".pt-total")).toHaveText("1건");
});

test("mixed-field source keeps its 17-grid baseline and shows only refined 33-grid fields", async ({ page }) => {
  const detailUrl = "/api/studio/patents/pub-CH346706";
  const detail = await (await page.request.get(base + detailUrl)).json();
  const file = detail.sources.find(s => s.opticalAnalysis?.fileName === "CH346706_Example01P.txt");
  const raytrace = file.opticalAnalysis.configurations[0].raytrace;
  const [center, edge] = raytrace.fields;
  expect(center.refinement33).toBeUndefined();
  expect(edge.refinement33.sampling).toBe(33);
  await page.goto(base + "/#patents?id=pub-CH346706");
  const related = page.getByRole("region", { name: "공개번호로 연결된 자료 분석" });
  await related.getByLabel("연결 자료 선택").selectOption({ label: "CH346706_Example01P.txt" });
  const primary = related.getByRole("table", { name: /17 × 17 기본/ });
  const fine = related.getByRole("table", { name: /33 × 33 재계산/ });
  const txt = (v, digits) => v.toLocaleString("en-US", { maximumFractionDigits: digits });
  await expect(primary.locator("tbody tr")).toHaveCount(2);
  await expect(primary.locator("tbody tr").last()).toContainText(txt(edge.rmsUm, 3));
  await expect(fine.locator("tbody tr")).toHaveCount(1);
  await expect(fine.locator("tbody th")).toHaveText(txt(edge.angleDeg, 2));
  await expect(fine.locator("tbody")).toContainText(txt(edge.refinement33.rmsUm, 3));
  await expect(fine.locator("tbody")).toContainText(txt(edge.refinement33.changeVs17Pct, 2) + "%");
  await expect(fine.locator("tbody")).toContainText(`${edge.refinement33.admitted} / ${edge.refinement33.attempted}`);
  await related.getByText("기본 격자와 9 × 9 RMS 대조").click();
  await expect(related.locator(".pt-method")).toContainText(txt(edge.rmsUmAt9, 3));
});

});
