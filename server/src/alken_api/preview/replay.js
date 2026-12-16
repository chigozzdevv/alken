"use strict";

const byId = id => document.getElementById(id);
const form = byId("load");
const run = byId("run");
const chart = byId("chart");
const time = byId("time");
const number = value => Number(value).toLocaleString("en-US");
const money = value => Number(value).toLocaleString("en-US", {style: "currency", currency: "USD"});
const clock = index => [Math.floor(index / 12), (index % 12) * 5]
  .map(part => String(part).padStart(2, "0")).join(":");

let day, result;

function showError(message) {
  byId("error").textContent = message;
  byId("error").hidden = !message;
}

async function request(body) {
  const response = await fetch("/v1/replay", body ? {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body)
  } : {});
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Replay unavailable.");
  return data;
}

async function setup() {
  try {
    const config = await request();
    day = config.day;
    byId("day").textContent = new Date(day + "T00:00:00Z").toLocaleDateString("en-US", {
      timeZone: "UTC", weekday: "long", month: "long", day: "numeric", year: "numeric"
    });
    for (const name of config.locations) byId("hub").add(new Option(name, name));
    run.disabled = false;
  } catch {
    byId("day").textContent = "Date unavailable";
    showError("Couldn’t reach the replay service. Reload to reconnect.");
  }
}

function readLoad() {
  if (form.elements.mode.value === "steady") return [byId("usual").valueAsNumber];
  const parts = byId("readings").value.trim().split(/,|\r?\n|\t/).map(x => x.trim());
  if (![24, 288].includes(parts.length) || parts.some(x => !/^\d+$/.test(x))) {
    throw new Error("Paste 24 hourly or 288 five-minute readings in whole kW. Leave out headers, timestamps and blank cells.");
  }
  return parts.map(Number);
}

form.addEventListener("change", () => {
  const steady = form.elements.mode.value === "steady";
  byId("profile").hidden = byId("readings").disabled = steady;
  byId("steady").hidden = byId("usual").disabled = !steady;
  showError("");
});

form.addEventListener("submit", async event => {
  event.preventDefault();
  showError("");
  run.disabled = true;
  run.textContent = "Checking market data…";
  try {
    const payload = {
      day, location: byId("hub").value, usual_kw: readLoad(),
      min_kw: byId("low").valueAsNumber, max_kw: byId("high").valueAsNumber,
      step_kw: byId("step").valueAsNumber
    };
    form.inert = true;
    result = await request(payload);
    render();
  } catch (error) {
    showError(error instanceof TypeError ? "Connection lost. Check the replay service and try again." : error.message);
  } finally {
    form.inert = false;
    run.disabled = false;
    run.textContent = "Run replay";
  }
});

function render() {
  const savings = Number(result.savings_usd);
  byId("place").textContent = "MISO  /  " + result.location + "  /  " + result.day + " EST";
  byId("before").textContent = money(result.usual_cost_usd);
  byId("after").textContent = money(result.planned_cost_usd);
  byId("deltaLabel").textContent = savings < 0 ? "Extra cost" : savings > 0 ? "Estimated savings" : "Cost change";
  byId("difference").textContent = money(Math.abs(savings));
  byId("difference").classList.toggle("loss", savings < 0);
  byId("energy").textContent = "Both schedules use " + number(result.energy_kwh) + " kWh. " +
    (Number(result.shifted_kwh) === 0 ? "The schedule stayed the same."
      : "Alken shifted " + number(result.shifted_kwh) + " kWh to other times.");
  byId("setup").hidden = true;
  byId("results").hidden = false;
  time.value = "0";
  drawChart();
  byId("resultTitle").focus({preventScroll: true});
  window.scrollTo(0, 0);
}

function svg(tag, attrs, label) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  if (label) node.textContent = label;
  chart.append(node);
  return node;
}

function drawChart() {
  if (byId("results").hidden) return;
  chart.replaceChildren();
  const width = chart.clientWidth, height = chart.clientHeight;
  const peak = Math.max(1, ...result.usual_kw, ...result.planned_kw);
  const top = Math.ceil(peak / 2) * 2;
  const left = number(top).length * 7.5 + 28;
  const right = width - 16;
  const x = index => left + (right - left) * index / 288;
  const y = value => 12 + (1 - value / top) * (height - 46);
  const label = {fill: "currentColor", "font-size": 12};
  for (const level of [0, top / 2, top]) {
    svg("line", {x1: left, x2: right, y1: y(level), y2: y(level), stroke: "#d7e0da"});
    svg("text", {...label, x: 0, y: y(level) + 4}, number(level) + (level === top ? " kW" : ""));
  }
  for (let i = 0; i <= 24; i += width < 390 ? 12 : width < 600 ? 6 : 3) {
    svg("text", {...label, "text-anchor": "middle", x: x(12 * i), y: height - 6}, clock(i * 12));
  }
  for (const [values, color, dash] of [
    [result.planned_kw, "#008450", "none"], [result.usual_kw, "#68737e", "5 4"]
  ]) {
    const d = values.map((kw, i) => (i ? "V" : "M" + left + " ") + y(kw) + "H" + x(i + 1)).join("");
    svg("path", {d, fill: "none", stroke: color, "stroke-width": 2.5, "stroke-dasharray": dash});
  }
  const cursor = svg("line", {y1: 4, y2: height - 27, stroke: "#243b30"});
  time.oninput = () => {
    const i = Number(time.value);
    cursor.setAttribute("x1", x(i + .5));
    cursor.setAttribute("x2", x(i + .5));
    const text = clock(i) + " EST · Usual " + number(result.usual_kw[i]) +
      " kW · Alken " + number(result.planned_kw[i]) + " kW";
    byId("reading").textContent = text;
    time.setAttribute("aria-valuetext", text);
  };
  chart.onpointerdown = chart.onpointermove = event => {
    if (event.pointerType === "touch" && event.type === "pointermove") return;
    time.value = Math.floor((event.clientX - chart.getBoundingClientRect().left - left) * 288 / (right - left));
    time.oninput();
  };
  time.oninput();
}
new ResizeObserver(drawChart).observe(chart);

byId("edit").onclick = () => {
  byId("results").hidden = true;
  byId("setup").hidden = false;
  byId("heading").focus({preventScroll: true});
  window.scrollTo(0, 0);
};

byId("download").onclick = () => {
  const rows = result.planned_kw.map((kw, i) =>
    [result.day + "T" + clock(i) + ":00-05:00", result.location, result.usual_kw[i], kw].join(","));
  rows.unshift("interval_start,hub,usual_kw,alken_kw");
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([rows.join("\r\n") + "\r\n"], {type: "text/csv"}));
  link.download = "alken-" + result.location + "-" + result.day + ".csv";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
};

setup();
