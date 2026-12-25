"use strict";

const byId = id => document.getElementById(id);
const invite = window.location.hash.slice(1);
const money = new Intl.NumberFormat("en-IN", {style:"currency", currency:"INR"});
const cash = paise => money.format(paise / 100);
let pending = false;

if (invite) history.replaceState(null, "", window.location.pathname);

function element(tag, text) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  return node;
}

async function api(suffix = "", quantity) {
  const options = {headers: {"X-Twiggy-Invite": invite}, credentials: "same-origin", cache:"no-store"};
  if (quantity !== undefined) {
    options.method = "PUT";
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify({quantity});
  }
  const response = await fetch(`/api/party-guest${suffix}`, options);
  const data = await response.json();
  if (!response.ok) {
    if (response.status === 401) byId("guest-workspace").hidden = true;
    throw new Error(typeof data.detail === "string" ? data.detail : "Could not update your cart.");
  }
  return data;
}

async function action(fn) {
  if (pending) return;
  pending = true;
  byId("guest-error").textContent = "";
  byId("guest-workspace").setAttribute("aria-busy", "true");
  try {
    await fn();
  } catch (error) {
    byId("guest-error").textContent = error.message;
  } finally {
    pending = false;
    byId("guest-workspace").setAttribute("aria-busy", "false");
  }
}

function change(dish, quantity) {
  void action(async () => {
    render(await api(`/items/${dish.id}`, quantity));
    await recommendations();
  });
}

function button(label, dish, quantity) {
  const control = element("button", label);
  control.type = "button";
  control.addEventListener("click", () => change(dish, quantity));
  return control;
}

function render(person) {
  byId("guest-heading").textContent = `${person.name}’s cart`;
  const allergens = person.allergens.join(", ") || "none listed";
  byId("guest-rules").textContent = `${person.diet} · Allergens excluded: ${allergens} · Budget ${cash(person.budget_paise)}`;
  byId("guest-items").replaceChildren(...person.items.map(item => {
    const row = element("div");
    row.className = "cart-line";
    const buttons = element("div");
    buttons.className = "quantity-actions";
    const decrease = button("−", item, item.quantity - 1);
    decrease.setAttribute("aria-label", `Remove one ${item.name}`);
    const increase = button("+", item, item.quantity + 1);
    increase.setAttribute("aria-label", `Add one ${item.name}`);
    buttons.append(decrease, increase);
    row.append(element("span", `${item.quantity} × ${item.name}`), buttons);
    return row;
  }));
  byId("guest-total").textContent = `Total ${cash(person.total_paise)} · ${cash(person.budget_paise - person.total_paise)} left`;
  byId("guest-workspace").hidden = false;
}

async function recommendations() {
  const preference = byId("guest-preference").value;
  const dishes = await api(`/recommendations?preference=${preference}`);
  byId("recommend-note").textContent = dishes.length ? "" : "No eligible dishes for the current restaurant and budget.";
  byId("recommendations").replaceChildren(...dishes.map(dish => {
    const card = element("article");
    card.className = "dish-card";
    const add = button(`Add · ${cash(dish.price_paise)}`, dish, 1);
    add.className = "primary";
    card.append(element("h3", dish.name), element("p", dish.restaurant_name), element("p", dish.reason), add);
    return card;
  }));
}

byId("guest-preference").addEventListener("change", () => void action(recommendations));
if (invite) void action(async () => {
  render(await api());
  await recommendations();
});
else byId("guest-error").textContent = "Open the complete invitation link from your host.";
