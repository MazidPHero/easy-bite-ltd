
(() => {
  const sheet = document.querySelector("[data-costing]");
  if (!sheet) return;

  const { data, revision, default: defaults, catalogue = [], limit, labels, result } =
    JSON.parse(document.querySelector("#costing-state").textContent);
  const editable = sheet.dataset.editable === "true";
  const rows = sheet.querySelector("[data-costing-rows]");
  const template = document.querySelector("#costing-row");
  const status = document.querySelector("#costing-status");
  const productStatus = sheet.querySelector("[data-costing-product-status]");
  const warning = document.querySelector("#costing-warning");
  const savedLinks = [...document.querySelectorAll("[data-costing-report], [data-costing-receive]")];
  const shipmentDetails = [...sheet.querySelectorAll("[data-shipment-meta]")];
  const stockProducts = new Map(catalogue.map(product => [product.id, product]));
  const productDialog = sheet.querySelector("[data-product-dialog]");
  const productForm = sheet.querySelector("[data-product-form]");
  const add = sheet.querySelector("[data-costing-add]");
  const retry = sheet.querySelector("[data-costing-retry]");
  const refresh = sheet.querySelector("[data-costing-refresh]");
  const profitHint = sheet.querySelector("[data-costing-profit-hint]");
  const profitComparison = sheet.querySelector("[data-profit-comparison]");
  const amountBars = [...sheet.querySelectorAll("[data-profit-bar]")];
  let currentRevision = revision;
  let edits = 0;
  let savedEdits = 0;
  let busy = false;
  let conflict = false;
  let timer;
  let focusError = false;
  let cardSaveButton;
  let productRow;

  function setStatus(message) {
    status.textContent = message;
    if (productStatus) productStatus.textContent = message;
    if (cardSaveButton && message === labels.saved) cardSaveButton.textContent = labels.saved;
  }

  function clearCardSaveStatus() {
    if (cardSaveButton) cardSaveButton.textContent = labels.save;
    cardSaveButton = null;
  }

  function filterProducts(row, selected, search = "") {
    const select = row.querySelector('[data-field="product_id"]');
    select.replaceChildren(new Option(labels.select_product, ""));
    const query = search.trim().toLocaleLowerCase();
    for (const product of stockProducts.values()) {
      if (product.id === selected || product.label.toLocaleLowerCase().includes(query)) {
        select.add(new Option(product.label, product.id));
      }
    }
    if (selected && !stockProducts.has(selected)) select.add(new Option(labels.unknown_product, selected));
    select.value = selected;
  }

  function showProduct(row, product) {
    const preview = row.querySelector("[data-product-preview]");
    if (!preview) return;
    preview.hidden = !product;
    const img = preview.querySelector("[data-product-image]");
    img.hidden = !product?.photo;
    if (product?.photo) img.src = product.photo;
    else img.removeAttribute("src");
    preview.querySelector("[data-product-code]").textContent = product
      ? [product.sku, product.size].filter(Boolean).join(" · ") : "";
  }

  function appendRow(product) {
    const fragment = template.content.cloneNode(true);
    const row = fragment.querySelector("tr");
    const stockSelect = row.querySelector('[data-field="product_id"]');
    if (stockSelect) {
      const selected = String(product.product_id ?? "");
      filterProducts(row, selected);
      stockSelect.dataset.selected = selected;
    }
    row.querySelectorAll("[data-field]").forEach(input => {
      input.value = product[input.dataset.field] ?? "";
    });
    showProduct(row, stockProducts.get(String(product.product_id)));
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

  function setSavedLinks(enabled) {
    savedLinks.forEach(link => {
      link.setAttribute("aria-disabled", String(!enabled));
      link.tabIndex = enabled ? 0 : -1;
    });
  }

  function fillStockProduct(select) {
    const row = select.closest("tr");
    const product = stockProducts.get(select.value);
    const previous = stockProducts.get(select.dataset.selected);
    select.dataset.selected = select.value;
    showProduct(row, product);
    if (!product) return;
    const name = row.querySelector('[data-field="name"]');
    const sell = row.querySelector('[data-field="sell"]');
    const weight = row.querySelector('[data-field="weight"]');
    if (!name.value || name.value === previous?.name) name.value = product.name;
    if (!sell.value || sell.value === previous?.sell) sell.value = product.sell;
    if (!weight.value || weight.value === previous?.weight) weight.value = product.weight;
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
      : field ? [...sheet.querySelectorAll("[data-shipment], [data-shipment-meta]")]
        .find(el => (el.dataset.shipment || el.dataset.shipmentMeta) === field) : null;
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

  function drawProfitChart(values) {
    const amounts = amountBars.map(bar => values?.[bar.dataset.profitBar]);
    const largest = Math.max(...amounts);
    const comparable = amounts.every(Number.isFinite) && largest > 0;
    amountBars.forEach((bar, index) => {
      bar.hidden = !comparable;
      bar.style.setProperty("--chart-width", comparable ? (amounts[index] / largest) * 100 + "%" : "0%");
    });
    sheet.dispatchEvent(new Event("costing:profit-chart"));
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
    profitComparison.toggleAttribute("data-updating", pending);
    if (!pending) drawProfitChart(calculated?.profit_chart);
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
      const details = shipmentDetails.length
        ? Object.fromEntries(shipmentDetails.map(input => [input.dataset.shipmentMeta, input.value]))
        : undefined;
      const response = await fetch(sheet.dataset.saveUrl, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": sheet.querySelector("[name=csrfmiddlewaretoken]").value,
        },
        body: JSON.stringify({ revision: currentRevision, data: snapshot(), details }),
        credentials: "same-origin",
      });
      const payload = await response.json();
      if (response.status === 409) {
        conflict = true;
        refresh.hidden = false;
        showResult(null);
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
      setSavedLinks(response.ok && !payload.result.warning);
    } catch {
      if (pendingEdits === edits) {
        retry.hidden = false;
        showResult(null);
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
    setSavedLinks(false);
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
  setSavedLinks(!result.warning);
  savedLinks.forEach(link => link.addEventListener("click", event => {
    if (link.getAttribute("aria-disabled") === "true") event.preventDefault();
  }));
  if (!editable) return;
  sheet.addEventListener("input", event => {
    if (event.target.matches("[data-product-search]")) {
      const row = event.target.closest("tr");
      filterProducts(row, row.querySelector('[data-field="product_id"]').value, event.target.value);
    }
    if (event.target.matches("[data-field], [data-shipment], [data-shipment-meta]")) changed();
  });
  sheet.addEventListener("change", event => {
    if (event.target.matches('[data-field="product_id"]')) {
      fillStockProduct(event.target);
      changed();
    }
    if (event.target.matches("[data-field], [data-shipment], [data-shipment-meta]")) void save();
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
    if (event.target.closest("[data-product-new]")) {
      productRow = event.target.closest("tr");
      productForm.reset();
      productForm.querySelector("[data-product-errors]").hidden = true;
      const field = key => productRow.querySelector(`[data-field="${key}"]`).value;
      productForm.elements.namedItem("name").value = field("name");
      productForm.elements.namedItem("pack_size").value = field("weight") ? field("weight") + " g" : "";
      productForm.elements.namedItem("selling_price").value = field("sell");
      productDialog.showModal();
      return;
    }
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
    if (stockProducts.size) focusInput(row.querySelector("[data-product-search]"));
    else editRow(row);
  });
  if (productForm) {
    const close = productForm.querySelector("[data-product-close]");
    const submit = productForm.querySelector('[type="submit"]');
    close.addEventListener("click", () => productDialog.close());
    productDialog.addEventListener("cancel", event => {
      if (submit.disabled) event.preventDefault();
    });
    productForm.addEventListener("submit", async event => {
      event.preventDefault();
      if (submit.disabled) return;
      submit.disabled = close.disabled = true;
      const errors = productForm.querySelector("[data-product-errors]");
      errors.hidden = true;
      try {
        const response = await fetch(productForm.action, { method: "POST", body: new FormData(productForm) });
        const payload = await response.json();
        if (!response.ok) {
          errors.replaceChildren(...(payload.errors?.length ? payload.errors : [labels.product_setup_failed]).map(message => {
            const line = document.createElement("p");
            line.textContent = message;
            return line;
          }));
          errors.hidden = false;
          return;
        }
        const product = payload.product;
        stockProducts.set(product.id, product);
        for (const row of rows.children) {
          const select = row.querySelector('[data-field="product_id"]');
          const search = row.querySelector("[data-product-search]");
          if (row === productRow) search.value = "";
          filterProducts(row, row === productRow ? product.id : select.value, search.value);
        }
        const select = productRow.querySelector('[data-field="product_id"]');
        fillStockProduct(select);
        productDialog.close();
        focusInput(select);
        changed();
        void save();
      } catch {
        errors.textContent = labels.product_setup_failed;
        errors.hidden = false;
      } finally {
        submit.disabled = close.disabled = false;
      }
    });
  }
  sheet.querySelector("[data-costing-reset]")?.addEventListener("click", () => {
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
