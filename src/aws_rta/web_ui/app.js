const byId = (id) => document.getElementById(id);
const configuration = byId("config");
const modelChoices = byId("models");
const start = byId("start");
const resume = byId("resume");
const reset = byId("reset");

const labels = {
    waiting: "準備中",
    running: "実行中",
    restoring: "正常化中",
    paused: "中断",
    complete: "完了",
};

let currentJob = null;
let modelConfig = "";
let dashboardAvailable = false;
let sending = false;
let refreshId = 0;

function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
}

function showMessage(id, message) {
    const node = byId(id);
    node.textContent = message || "";
    node.hidden = !message;
}

function selectedModels() {
    return Array.from(modelChoices.querySelectorAll("input:checked"), (input) => input.value);
}

function updateButtons() {
    start.disabled = !dashboardAvailable || sending || selectedModels().length < 2;
    resume.disabled = !dashboardAvailable || sending;
    reset.disabled = !dashboardAvailable || sending || currentJob?.status === "running";
}

function renderConfiguration(models, runs) {
    const serialized = JSON.stringify(models);
    if (serialized !== modelConfig) {
        modelConfig = serialized;
        modelChoices.replaceChildren(...models.map(({key, name, stack}) => {
            const label = element("label", "choice");
            const input = element("input");
            input.type = "checkbox";
            input.value = key;
            input.checked = true;
            input.dataset.testid = "benchmark-model-checkbox";
            const description = element("span");
            description.append(element("strong", "", name), element("small", "", stack));
            label.append(input, description);
            return label;
        }));
    }
    byId("run-count").textContent = `各モデル ${runs} 試行`;
}

function metric(label, value) {
    const row = element("div", "metric");
    row.append(element("dt", "", label), element("dd", "", value));
    return row;
}

function resultsFor(lane) {
    const metrics = lane.metrics || {};
    const stats = element("dl", "metrics");
    stats.append(
        metric("成功率", metrics.success_rate == null ? "—" : `${(metrics.success_rate * 100).toFixed(0)}%`),
        metric("復旧時間（中央値）", metrics.recovery_median == null ? "—" : `${metrics.recovery_median.toFixed(2)} 秒`),
        metric("推定推論料金（平均）", metrics.mean_cost == null ? "—" : `$${metrics.mean_cost.toFixed(6)}`),
    );
    return stats;
}

function laneCard(lane, job) {
    const card = element("article", "lane");
    card.dataset.testid = "benchmark-model-lane";
    const header = element("header");
    const label = element("span", "lane-state", labels[lane.status]);
    label.dataset.state = lane.status;
    header.append(element("h3", "", lane.name), label);
    card.append(header);
    if (job.status === "complete") {
        card.append(resultsFor(lane));
    } else {
        const progress = element("progress");
        progress.max = job.runs;
        progress.value = lane.completed;
        progress.setAttribute("aria-label", `${lane.name} の進捗`);
        card.append(progress);
    }
    card.append(element("p", "trial-count", `${lane.completed} / ${job.runs} 試行`));
    if (job.status === "running" && lane.status === "running" && lane.event) {
        card.append(element("p", "lane-event", lane.event));
    }
    if (lane.error) card.append(element("p", "lane-error", lane.error));
    return card;
}

function renderJob(job) {
    const previousStatus = currentJob?.status;
    currentJob = job;
    const status = job ? labels[job.status] : "開始待ち";
    if (byId("job-status").textContent !== status) byId("job-status").textContent = status;
    byId("job-status").dataset.state = job?.status || "waiting";
    configuration.hidden = Boolean(job && job.status !== "complete");
    byId("execution").hidden = !job;
    resume.hidden = job?.status !== "paused";
    reset.hidden = !job;
    if (!job) {
        byId("counts").textContent = "";
        return;
    }

    const complete = job.status === "complete";
    const completed = job.lanes.reduce((total, lane) => total + lane.completed, 0);
    byId("counts").textContent = `${job.lanes.length} モデル · ${completed} / ${job.lanes.length * job.runs} 試行`;
    byId("run-title").textContent = complete ? "ベンチマーク結果" : "実行状況";
    byId("results-caption").hidden = !complete;
    showMessage("job-error", job.error);
    byId("lanes").replaceChildren(...job.lanes.map((lane) => laneCard(lane, job)));
    if (complete && previousStatus === "running") byId("run-title").focus({preventScroll: true});
}

async function refresh() {
    const requestId = ++refreshId;
    try {
        const response = await fetch("/api/status", {cache: "no-store"});
        if (!response.ok) throw new Error();
        const {models, runs, job} = await response.json();
        if (requestId !== refreshId) return;
        dashboardAvailable = true;
        showMessage("connection-error", "");
        renderConfiguration(models, runs);
        renderJob(job);
    } catch {
        if (requestId !== refreshId) return;
        dashboardAvailable = false;
        showMessage("connection-error", "ローカルサーバーに接続できません。再接続を試みています。");
    } finally {
        updateButtons();
    }
}

async function poll() {
    await refresh();
    window.setTimeout(poll, 1000);
}

async function action(path, payload) {
    sending = true;
    updateButtons();
    showMessage("action-error", "");
    try {
        const response = await fetch(path, {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify(payload),
        });
        if (!response.ok) {
            const problem = await response.json();
            throw new Error(problem.error);
        }
        await refresh();
    } catch (error) {
        const message = error instanceof TypeError ? "操作を送信できません。接続を確認してください。" : error.message;
        showMessage("action-error", message);
    } finally {
        sending = false;
        updateButtons();
    }
}

modelChoices.addEventListener("change", updateButtons);
start.addEventListener("click", () => action("/api/start", {models: selectedModels()}));
resume.addEventListener("click", () => action("/api/resume", {}));
reset.addEventListener("click", () => {
    if (window.confirm("保存された結果と再開情報を削除します。AWS の検証環境は変更されません。よろしいですか？")) {
        action("/api/reset", {});
    }
});
poll();
