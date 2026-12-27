const form = document.querySelector("#analysis-form");
const status = document.querySelector("#status");
const result = document.querySelector("#result");
const accessDialog = document.querySelector("#access-dialog");
let inviteCode = "";

document.querySelector("#quote-date").value = new Date().toISOString().slice(0, 10);

function addText(parent, tag, text, className) {
  const element = document.createElement(tag);
  element.textContent = text;
  if (className) element.className = className;
  parent.append(element);
  return element;
}

function renderReport(report) {
  result.replaceChildren();
  result.hidden = false;
  const decisionClass = {
    BUY: "decision-buy",
    NEGOTIATE: "decision-negotiate",
    NO_BUY: "decision-no-buy",
  }[report.decision] || "";

  addText(result, "h2", report.decision, `decision ${decisionClass}`);
  addText(result, "p", report.decision_reason, "result-copy");
  addText(
    result,
    "p",
    `Quote: INR ${report.quoted_price.toLocaleString()} per quintal landed in ${report.destination_market}. ` +
      `Model: ${report.llm.provider} / ${report.llm.model}. Confidence: ${report.confidence}.`,
    "result-meta",
  );
  addText(
    result,
    "p",
    `Current model estimates: ${report.origin_market} INR ${report.source_price_estimate.toLocaleString()} ` +
      `and ${report.destination_market} INR ${report.destination_price_estimate.toLocaleString()} per quintal.`,
    "result-copy",
  );
  if (report.grounding_sources?.length) {
    addText(result, "h3", "Google Search grounding sources");
    const sources = document.createElement("ul");
    sources.className = "weather-list";
    report.grounding_sources.forEach((source) => {
      const item = document.createElement("li");
      const link = document.createElement("a");
      link.href = source.url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = source.title;
      item.append(link);
      sources.append(item);
    });
    result.append(sources);
  }

  addText(result, "h3", "AI-estimated same-date price context");
  const table = document.createElement("table");
  table.className = "result-table";
  const head = table.createTHead().insertRow();
  ["Year", "Source estimate", "Kanpur estimate"].forEach((label) => addText(head, "th", label));
  const body = table.createTBody();
  report.historical_comparables.forEach((row) => {
    const tr = body.insertRow();
    addText(tr, "td", String(row.year));
    addText(tr, "td", row.source_price_estimate == null ? "Unavailable" : `INR ${row.source_price_estimate.toLocaleString()}`);
    addText(tr, "td", row.destination_price_estimate == null ? "Unavailable" : `INR ${row.destination_price_estimate.toLocaleString()}`);
  });
  result.append(table);

  addText(result, "h3", "Source-market weather");
  addText(result, "p", report.weather.assessment.summary, "result-copy");
  addText(result, "p", `Effect on recommendation: ${report.weather.assessment.decision_impact}`, "result-copy");
  if (report.weather.forecast) {
    const list = document.createElement("ul");
    list.className = "weather-list";
    report.weather.forecast.forecast.forEach((day) => {
      addText(
        list,
        "li",
        `${day.date}: ${day.minimum_temperature_c}–${day.maximum_temperature_c}°C, ` +
          `${day.precipitation_mm} mm precipitation`,
      );
    });
    result.append(list);
  } else {
    addText(result, "p", `Forecast unavailable: ${report.weather.error || "No weather feed returned data."}`, "result-meta");
  }

  addText(result, "p", report.disclaimer, "disclaimer");
  report.limitations.forEach((limitation) => addText(result, "p", limitation, "result-meta"));
}

function requestInviteCode() {
  return new Promise((resolve) => {
    const accessForm = document.querySelector("#access-form");
    const input = document.querySelector("#access-code");
    let submittedCode = null;
    const onSubmit = (event) => {
      event.preventDefault();
      submittedCode = input.value.trim() || null;
      accessDialog.close();
    };
    const onClose = () => {
      accessForm.removeEventListener("submit", onSubmit);
      resolve(submittedCode);
    };
    accessForm.addEventListener("submit", onSubmit);
    accessDialog.addEventListener("close", onClose, { once: true });
    document.querySelector("#cancel-access").onclick = () => accessDialog.close();
    input.value = "";
    accessDialog.showModal();
    input.focus();
  });
}

async function sendAnalysis(payload) {
  const headers = { "Content-Type": "application/json" };
  if (inviteCode) headers.Authorization = `Bearer ${inviteCode}`;
  return fetch("/api/v1/purchase-analyses/llm", {
    method: "POST",
    headers,
    body: JSON.stringify(payload),
  });
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  status.textContent = "Checking weather and asking the configured model…";
  result.hidden = true;
  const button = form.querySelector("button");
  button.disabled = true;
  const values = new FormData(form);
  const payload = {
    origin_market_id: values.get("origin_market_id"),
    destination_market_id: "KANPUR",
    commodity_id: "TURMERIC",
    quote_date: values.get("quote_date"),
    quoted_price: Number(values.get("quoted_price")),
  };

  try {
    let response = await sendAnalysis(payload);
    if (response.status === 401) {
      inviteCode = await requestInviteCode();
      if (!inviteCode) throw new Error("An invite code is required to analyze a deal.");
      response = await sendAnalysis(payload);
    }
    const body = await response.json();
    if (response.status === 401) inviteCode = "";
    if (!response.ok) throw new Error(body.error || "Analysis could not be completed.");
    renderReport(body);
    status.textContent = "";
  } catch (error) {
    status.textContent = error.message;
  } finally {
    button.disabled = false;
  }
});
