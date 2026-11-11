document.addEventListener('DOMContentLoaded', () => {
  const form = document.querySelector('#sales-order-form');
  if (!form) return;

  const combos = JSON.parse(document.querySelector('#combo-catalogue').textContent);
  const products = JSON.parse(document.querySelector('#product-catalogue').textContent);
  const bn = document.documentElement.lang === 'bn';
  const locale = bn ? 'bn-BD' : 'en-BD';
  const integer = new Intl.NumberFormat(locale);
  const fraction = new Intl.NumberFormat(locale, { minimumIntegerDigits: 2, useGrouping: false });
  const quantityFormat = new Intl.NumberFormat(locale, { maximumFractionDigits: 3 });
  const currency = cents => cents === null ? '—' :
    `${bn ? '৳' : 'Tk'} ${integer.format(cents / 100n)}.${fraction.format(cents % 100n)}`;
  const delivery = form.elements.namedItem('delivery_charge');
  const override = form.elements.namedItem('delivery_override');
  const deliveryNote = form.querySelector('#sales-free-delivery');
  const extraButton = form.querySelector('[data-add-extra]');
  const totals = form.querySelector('.sales-totals');
  const productSection = form.querySelector('[data-formset="items"]');
  const comboSection = form.querySelector('[data-formset="combos"]');
  const rowInput = (row, name) => row.querySelector(`[name$="-${name}"]`);
  const rows = section => section.querySelectorAll('[data-rows] > .item-row');
  const rowRemoved = row => rowInput(row, 'DELETE').checked;
  const write = (element, value) => { if (element.textContent !== value) element.textContent = value; };
  let previousDelivery;

  // Integer cents and thousandths keep the preview aligned with server-side Decimal rounding.
  function fixed(value, places, round = false) {
    const text = String(value).trim();
    const parts = /^(\d*)(?:\.(\d*))?$/.exec(text);
    if (!parts || !/\d/.test(text) || text.length > 30) return null;
    const decimals = parts[2] || '';
    if (!round && /[1-9]/.test(decimals.slice(places))) return null;
    const units = BigInt((parts[1] || '0') + decimals.slice(0, places).padEnd(places, '0'));
    return units + (round && Number(decimals[places]) >= 5 ? 1n : 0n);
  }

  const giftMenus = new WeakMap();
  const itemLists = new WeakMap();
  const itemName = item => [item.name, item.pack_size].filter(Boolean).join(' · ');

  function showCombo(row, id, combo, count) {
    const giftField = row.querySelector('[data-combo-gift]');
    const giftSelect = rowInput(row, 'gift');
    const options = (combo?.items || []).filter(item => item.choice && item.active);
    if (giftMenus.get(row) !== id) {
      const previous = giftMenus.has(row) ? '' : giftSelect.value;
      giftSelect.replaceChildren(new Option(giftField.dataset.giftPlaceholder, ''),
        ...options.map(item => new Option(itemName(item), item.id)));
      if (options.some(item => item.id === previous)) giftSelect.value = previous;
      giftMenus.set(row, id);
    }
    giftField.hidden = !options.length && !giftField.querySelector('.errorlist');
    giftSelect.disabled = giftField.hidden;

    const preview = row.querySelector('[data-combo-preview]');
    preview.hidden = !combo;
    if (!combo) return;
    const price = fixed(combo.price, 2);
    write(row.querySelector('[data-combo-unit-price]'), currency(price));
    write(row.querySelector('[data-combo-subtotal]'), currency(count > 0n && price !== null ? price * count : null));
    const badge = row.querySelector('[data-combo-delivery]');
    write(badge, combo.free_delivery ? badge.dataset.free : badge.dataset.paid);
    badge.classList.toggle('delivered', combo.free_delivery);
    row.querySelector('[data-combo-warning]').hidden = combo.ready;

    const list = row.querySelector('[data-combo-items]');
    const listKey = `${id}:${count}:${giftSelect.value}`;
    if (itemLists.get(row) !== listKey) {
      const included = combo.items.filter(item => !item.choice || item.id === giftSelect.value);
      list.replaceChildren(...included.map(item => {
        const li = document.createElement('li');
        const amount = quantityFormat.format(Number(item.quantity) * Number(count > 0n ? count : 1n));
        li.textContent = `${itemName(item)} × ${amount} ${item.unit}${item.gift ? ` · ${list.dataset.giftLabel}` : ''}`;
        return li;
      }));
      row.querySelector('[data-combo-contents]').hidden = !included.length;
      itemLists.set(row, listKey);
    }
  }

  function refresh() {
    let comboTotal = 0n, productTotal = 0n, comboSelected = false, productSelected = false;
    let comboComplete = true, productComplete = true, free = false;
    for (const row of rows(comboSection)) {
      const id = rowInput(row, 'combo').value;
      const removed = rowRemoved(row);
      const combo = combos[id];
      const count = fixed(rowInput(row, 'quantity').value, 0);
      showCombo(row, id, combo, count);
      if (!combo || removed) continue;
      comboSelected = true;
      if (combo.ready) free ||= combo.free_delivery;
      const price = fixed(combo.price, 2);
      if (price === null || !(count > 0n) || !combo.ready) comboComplete = false;
      else comboTotal += price * count;
    }
    if (extraButton) extraButton.hidden = !comboSelected;

    for (const row of rows(productSection)) {
      const product = products[rowInput(row, 'product').value];
      if (!product || rowRemoved(row)) continue;
      productSelected = true;
      const count = fixed(rowInput(row, 'quantity').value, 3);
      if (!(count > 0n) || (product.unit_code === 'pack' && count % 1000n !== 0n)) {
        productComplete = false;
        continue;
      }
      if (rowInput(row, 'gift').checked) continue;
      const price = fixed(rowInput(row, 'price').value.trim() || product.price, 2);
      const discount = fixed(rowInput(row, 'discount').value, 2, true);
      if (price === null || discount === null || discount > (price * count + 500n) / 1000n) productComplete = false;
      else productTotal += (price * count + 500n) / 1000n - discount;
    }

    const lockDelivery = free && !override.checked;
    if (lockDelivery && previousDelivery === undefined) previousDelivery = delivery.value;
    if (lockDelivery) delivery.value = '0';
    else if (previousDelivery !== undefined) {
      delivery.value = previousDelivery;
      previousDelivery = undefined;
    }
    delivery.readOnly = lockDelivery;
    deliveryNote.hidden = !lockDelivery;

    const charge = fixed(delivery.value, 2, true);
    const discount = fixed(form.elements.namedItem('discount').value, 2, true);
    const itemsTotal = comboTotal + productTotal;
    const complete = comboComplete && productComplete && charge !== null && discount !== null && discount <= itemsTotal;
    totals.hidden = !comboSelected && !productSelected;
    totals.querySelector('[data-combo-total-line]').hidden = !comboSelected;
    totals.querySelector('[data-product-total-line]').hidden = !productSelected;
    totals.querySelector('[data-discount-line]').hidden = !(discount > 0n);
    const values = { combo: comboComplete ? comboTotal : null, products: productComplete ? productTotal : null,
      delivery: charge, discount, total: complete ? itemsTotal + charge - discount : null };
    Object.entries(values).forEach(([key, value]) => {
      write(totals.querySelector(`[data-order-total="${key}"]`), currency(value));
    });
  }

  extraButton?.addEventListener('click', () => {
    const blank = [...rows(productSection)].find(row => !rowRemoved(row) && !rowInput(row, 'product').value);
    if (blank) rowInput(blank, 'product').focus();
    else productSection.querySelector('[data-add-row]').click();
  });
  form.addEventListener('input', refresh);
  form.addEventListener('change', refresh);
  refresh();
});
