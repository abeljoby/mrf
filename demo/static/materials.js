function initMaterialPicker() {
  const materials = document.querySelector(".materials");
  const picker = materials.querySelector("#material-picker");
  const addButton = materials.querySelector("#add-material");
  const empty = materials.querySelector("#materials-empty");
  const pickQty = materials.querySelector("#pick-qty");
  const unit = materials.querySelector("#pick-unit");
  const options = Array.from(materials.querySelector("#catalogue-items").options);
  const rows = new Map(
    Array.from(materials.querySelectorAll("[data-material]"), row => [row.dataset.material, row])
  );

  function selectedItem() {
    const query = picker.value.trim().toLowerCase();
    return options.find(option => !option.disabled &&
      [option.value, option.dataset.code, option.dataset.name].some(value => value.toLowerCase() === query));
  }

  function refreshPicker() {
    for (const option of options) option.disabled = !rows.get(option.dataset.id).hidden;
    const selected = selectedItem();
    addButton.disabled = !selected;
    unit.value = selected?.dataset.unit || "";
    empty.hidden = Array.from(rows.values()).some(row => !row.hidden);
  }

  for (const row of rows.values()) {
    const quantity = row.querySelector("input");
    row.hidden = quantity.value === "0";
    row.querySelector("[data-remove]").addEventListener("click", () => {
      quantity.value = "0";
      row.hidden = true;
      refreshPicker();
      picker.focus();
    });
  }

  picker.addEventListener("input", refreshPicker);
  addButton.addEventListener("click", () => {
    const selected = selectedItem();
    if (!selected) return;
    if (!pickQty.value || !pickQty.reportValidity()) {
      pickQty.focus();
      return;
    }
    const row = rows.get(selected.dataset.id);
    row.querySelector("input").value = pickQty.value;
    row.hidden = false;
    pickQty.value = "1";
    picker.value = "";
    refreshPicker();
    picker.focus();
  });

  materials.querySelector(".material-picker").addEventListener("keydown", event => {
    if (event.key === "Enter" && event.target !== addButton) {
      event.preventDefault();
      addButton.click();
    }
  });
  materials.classList.add("enhanced");
  materials.querySelector(".material-picker").hidden = false;
  refreshPicker();
}

if (document.querySelector(".materials")) initMaterialPicker();
