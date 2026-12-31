// The shop works without this file. It shows the price of the chosen variant, changes the picture and closes the menu on a phone.
"use strict";

const phone = matchMedia("(max-width: 800px)");
function fold() {
  document.querySelectorAll(".menu, .filters").forEach(one => { if (!one.dataset.folded) { one.dataset.folded = "1"; one.open = !phone.matches; } });
}

function variants() {
  const data = document.getElementById("variants");
  const form = document.querySelector(".buy");
  if (!data || !form) return;
  const all = JSON.parse(data.textContent);
  const groups = [...form.querySelectorAll("fieldset")];
  const chosenIn = group => group.querySelector("input:checked")?.value;
  const price = document.getElementById("price");
  const sku = document.getElementById("sku");
  const before = { price: price.innerHTML, sku: sku.textContent };

  function show() {
    for (const group of groups) {
      const others = groups.filter(one => one !== group).map(chosenIn).filter(Boolean);
      for (const input of group.querySelectorAll("input")) {
        input.disabled = !all.some(one => one.in_stock && one.options.includes(input.value) && others.every(uid => one.options.includes(uid)));
        if (input.disabled) input.checked = false;
      }
    }
    const chosen = groups.map(chosenIn);
    const variant = chosen.every(Boolean) && all.find(one => chosen.every(uid => one.options.includes(uid)));
    sku.textContent = variant ? variant.sku : before.sku;
    if (!variant) { price.innerHTML = before.price; return; }
    const now = document.createElement("strong");
    now.textContent = variant.price;
    price.replaceChildren(now);
    if (variant.was) {
      const was = document.createElement("s");
      was.textContent = variant.was;
      price.append(" ", was);
    }
    if (variant.image) document.getElementById("picture")?.setAttribute("src", variant.image);
  }
  form.addEventListener("change", show);
  show();
}

document.addEventListener("click", event => {
  const picture = event.target.closest("[data-picture]");
  if (picture) {
    event.preventDefault();
    document.getElementById("picture").src = picture.href;
  }
});
document.addEventListener("submit", event => {
  event.target.querySelectorAll("[data-once]").forEach(button => { button.disabled = true; });
});
window.addEventListener("pageshow", () => document.querySelectorAll("[data-once]").forEach(button => { button.disabled = false; }));
document.addEventListener("htmx:afterSwap", fold);
fold();
variants();
