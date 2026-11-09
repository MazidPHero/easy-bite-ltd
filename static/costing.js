
(() => {
  const sheet = document.querySelector("[data-costing]");
  if (!sheet) return;

  const { data, revision, default: defaults, limit, labels, result } =
    JSON.parse(document.querySelector("#costing-state").textContent);
  const editable = sheet.dataset.editable === "true";
  const rows = sheet.querySelector("[data-costing-rows]");
  const template = document.querySelector("#costing-row");
  const status = document.querySelector("#costing-status");
  const productStatus = sheet.querySelector("[data-costing-product-status]");
  const warning = document.querySelector("#costing-warning");
  const reports = [...document.querySelectorAll("[data-costing-report]")];
  const add = sheet.querySelector("[data-costing-add]");
  const retry = sheet.querySelector("[data-costing-retry]");
  const refresh = sheet.querySelector("[data-costing-refresh]");
  const profitHint = sheet.querySelector("[data-costing-profit-hint]");
  const marginBar = sheet.querySelector('[data-profit-bar="margin"]');
  const amountBars = [...sheet.querySelectorAll("[data-profit-bar]")].filter(bar => bar !== marginBar);
  let currentRevision = revision;
  let edits = 0;
  let savedEdits = 0;
  let busy = false;
  let conflict = false;
  let timer;
  let focusError = false;
  let cardSaveButton;

  function setStatus(message) {
    status.textContent = message;
    if (productStatus) productStatus.textContent = message;
    if (cardSaveButton && message === labels.saved) cardSaveButton.textContent = labels.saved;
  }

  function clearCardSaveStatus() {
    if (cardSaveButton) cardSaveButton.textContent = labels.save;
    cardSaveButton = null;
  }

  function appendRow(product) {
    const fragment = template.content.cloneNode(true);
    const row = fragment.querySelector("tr");
    row.querySelectorAll("[data-field]").forEach(input => {
      input.value = product[input.dataset.field] ?? "";
    });
    rows.append(fragment);
    return row;
  }

  function updateControls() {
    sheet.querySelector("[data-costing-empty]").hidden = rows.children.length > 0;
    if (add) add.disabled = rows.children.length >= limit;
  }

  function loadInputs(values) {
    sheet.querySelectorAll("[data-shipment]").forEach(input => {
      input.value = values[input.dataset.shipment];
    });
    rows.replaceChildren();
    values.products.forEach(appendRow);
    updateControls();
  }

  function snapshot() {
    const values = Object.fromEntries(
      [...sheet.querySelectorAll("[data-shipment]")].map(input => [input.dataset.shipment, input.value])
    );
    values.products = [...rows.children].map(row => Object.fromEntries(
      [...row.querySelectorAll("[data-field]")].map(input => [input.dataset.field, input.value])
    ));
    return values;
  }

  function setReports(enabled) {
    reports.forEach(link => {
      link.setAttribute("aria-disabled", String(!enabled));
      link.tabIndex = enabled ? 0 : -1;
    });
  }

  function showWarning(message = "", field = "") {
    warning.textContent = message;
    warning.hidden = !message;
    sheet.querySelectorAll("[data-row-warning]").forEach(note => {
      note.hidden = true;
      note.textContent = "";
    });
    sheet.querySelectorAll("[aria-invalid]").forEach(input => {
      input.removeAttribute("aria-invalid");
      input.removeAttribute("aria-describedby");
    });
    const match = /^products\.(\d+)\.(\w+)$/.exec(field);
    const input = match
      ? rows.children[Number(match[1])]?.querySelector('[data-field="' + match[2] + '"]')
      : field ? [...sheet.querySelectorAll("[data-shipment]")].find(el => el.dataset.shipment === field) : null;
    if (input) {
      input.setAttribute("aria-invalid", "true");
      input.setAttribute("aria-describedby", warning.id);
      const note = input.closest("tr")?.querySelector("[data-row-warning]");
      if (note) {
        note.textContent = message;
        note.hidden = false;
      }
    }
    return input;
  }

  function focusInput(input) {
    input.scrollIntoView({ block: "center" });
    input.focus({ preventScroll: true });
  }

  function editRow(row) {
    const input = row.querySelector('[data-field="name"]');
    focusInput(input);
    input.select();
  }

  function drawBar(bar, value, lower, upper) {
    bar.hidden = !Number.isFinite(value);
    if (bar.hidden) return;
    const scale = upper - lower || 1;
    bar.style.setProperty("--chart-zero", (-lower / scale) * 100 + "%");
    bar.style.setProperty("--chart-start", ((Math.min(0, value) - lower) / scale) * 100 + "%");
    bar.style.setProperty("--chart-width", (Math.abs(value) / scale) * 100 + "%");
    bar.classList.toggle("is-loss", value < 0);
  }

  function drawProfitChart(values, pending) {
    const amounts = amountBars.map(bar => values?.[bar.dataset.profitBar]).filter(Number.isFinite);
    const lower = Math.min(0, ...amounts);
    const upper = Math.max(0, ...amounts);
    amountBars.forEach(bar => {
      const value = values?.[bar.dataset.profitBar];
      drawBar(bar, value, lower, upper);
      bar.closest("[data-profit-item]").classList.toggle("is-loss", value < 0);
    });

    const margin = values?.margin;
    const limit = Math.max(1, Math.abs(margin ?? 0));
    drawBar(marginBar, margin, -limit, limit);
    sheet.dispatchEvent(new CustomEvent("costing:profit-chart", { detail: { values, pending } }));
  }

  function showResult(calculated, pending = false) {
    sheet.querySelectorAll("[data-costing-value]").forEach(output => {
      output.textContent = calculated?.summary[output.dataset.costingValue] ?? "—";
      output.classList.toggle("negative", output.textContent.startsWith("−"));
    });
    [...rows.children].forEach((row, index) => {
      row.querySelectorAll("[data-row-value]").forEach(output => {
        output.textContent = calculated?.rows[index]?.[output.dataset.rowValue] ?? "—";
        output.classList.toggle("negative", output.textContent.startsWith("−"));
      });
    });
    drawProfitChart(calculated?.profit_chart, pending);
    profitHint.hidden = !calculated || calculated.prices_complete || !rows.children.length;
  }

  async function save() {
    clearTimeout(timer);
    if (busy || conflict || edits === savedEdits) return;
    const pendingEdits = edits;
    busy = true;
    retry.hidden = true;
    setStatus(labels.saving);
    try {
      const response = await fetch(sheet.dataset.saveUrl, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": sheet.querySelector("[name=csrfmiddlewaretoken]").value,
        },
        body: JSON.stringify({ revision: currentRevision, data: snapshot() }),
        credentials: "same-origin",
      });
      const payload = await response.json();
      if (response.status === 409) {
        conflict = true;
        refresh.hidden = false;
        showWarning(labels.conflict);
        setStatus(labels.invalid);
        focusError = false;
        return;
      }
      if (response.ok) {
        currentRevision = payload.revision;
        savedEdits = pendingEdits;
      } else if (response.status !== 400) {
        throw new Error("Save failed");
      }
      if (pendingEdits !== edits) return;
      showResult(payload.result);
      const invalidInput = showWarning(payload.message || labels[payload.result?.warning], payload.field);
      if (focusError && invalidInput) focusInput(invalidInput);
      focusError = false;
      setStatus(response.ok ? labels.saved : labels.invalid);
      setReports(response.ok && !payload.result.warning);
    } catch {
      if (pendingEdits === edits) {
        retry.hidden = false;
        setStatus(labels.failed);
      }
    } finally {
      busy = false;
      if (pendingEdits !== edits && !conflict) void save();
    }
  }

  function changed() {
    clearCardSaveStatus();
    edits += 1;
    updateControls();
    showResult(null, true);
    setReports(false);
    if (conflict) return;
    retry.hidden = true;
    showWarning();
    setStatus(labels.saving);
    clearTimeout(timer);
    timer = setTimeout(save, 240);
  }

  loadInputs(data);
  showResult(result);
  showWarning(labels[result.warning]);
  setReports(!result.warning);
  reports.forEach(link => link.addEventListener("click", event => {
    if (link.getAttribute("aria-disabled") === "true") event.preventDefault();
  }));
  if (!editable) return;
  sheet.addEventListener("input", event => {
    if (event.target.matches("[data-field], [data-shipment]")) changed();
  });
  sheet.addEventListener("change", event => {
    if (event.target.matches("[data-field], [data-shipment]")) void save();
  });
  sheet.addEventListener("click", event => {
    const button = event.target.closest("[data-costing-save]");
    if (!button) return;
    if (conflict) {
      focusInput(refresh);
      return;
    }
    clearCardSaveStatus();
    if (button.closest("tr")) cardSaveButton = button;
    if (edits === savedEdits) {
      setStatus(labels.saved);
      return;
    }
    focusError = true;
    void save();
  });
  rows.addEventListener("click", event => {
    const editButton = event.target.closest("[data-costing-edit]");
    if (editButton) {
      editRow(editButton.closest("tr"));
      return;
    }
    const deleteButton = event.target.closest("[data-costing-remove]");
    if (!deleteButton || !window.confirm(labels.delete_prompt)) return;
    const row = deleteButton.closest("tr");
    const focusTarget = row.nextElementSibling || row.previousElementSibling;
    row.remove();
    changed();
    (focusTarget?.querySelector("[data-costing-edit]") || add).focus();
    void save();
  });
  add.addEventListener("click", () => {
    const row = appendRow({ quantity: 1 });
    changed();
    editRow(row);
  });
  sheet.querySelector("[data-costing-reset]").addEventListener("click", () => {
    if (!window.confirm(labels.reset_prompt)) return;
    loadInputs(defaults);
    changed();
    void save();
  });
  retry.addEventListener("click", save);
  refresh.addEventListener("click", () => {
    savedEdits = edits;
    window.location.reload();
  });
  window.addEventListener("beforeunload", event => {
    if (savedEdits === edits) return;
    event.preventDefault();
    event.returnValue = "";
  });
})();
