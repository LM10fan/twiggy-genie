"use strict";

let partyMode = "solo";
let partyDraft;
let partyReceipt;
let partyPending = false;
let partyDirty = false;

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function partyPath(suffix = "") {
  return `/api/party/${partyMode}${suffix}`;
}

function cash(paise) {
  return rupees.format(paise / 100);
}

function clearPartyApproval() {
  partyReceipt = null;
  $("party-approval").hidden = true;
}

async function partyAction(action) {
  if (partyPending) return;
  partyPending = true;
  $("party-workspace").setAttribute("aria-busy", "true");
  error("");
  try {
    await action();
  } catch (failure) {
    error(failure.message);
  } finally {
    partyPending = false;
    $("party-workspace").setAttribute("aria-busy", "false");
  }
}

function participantForm(person, index, removable) {
  const fieldset = el("fieldset", undefined, "participant-fields");
  fieldset.append(el("legend", index === 0 ? "Account owner" : `Guest ${index}`));
  const input = (name, type, value, labelText) => {
    const label = el("label", labelText);
    const control = el("input");
    control.name = name;
    control.type = type;
    control.value = value;
    label.append(control);
    return [label, control];
  };
  const [name, nameInput] = input("name", "text", person.name, "Name");
  nameInput.required = true;
  nameInput.maxLength = 40;
  const diet = el("label", "Diet");
  const select = el("select");
  select.name = "diet";
  for (const [key, value] of Object.entries({veg:"Vegetarian", jain:"Jain", eggetarian:"Eggetarian", nonveg:"Non-vegetarian"})) {
    select.add(new Option(value, key, false, key === person.diet));
  }
  diet.append(select);
  const [allergens] = input("allergens", "text", person.allergens.join(", "), "Allergens");
  const [budget, budgetInput] = input("budget", "number", person.budget_paise / 100, "Budget (₹)");
  budgetInput.min = "0";
  budgetInput.step = ".01";
  budgetInput.required = true;
  const fields = el("div", undefined, "fields");
  fields.append(name, diet, allergens, budget);
  fieldset.append(fields);
  if (index === 0) fieldset.append(el("small", "Your account’s saved diet and allergens still apply."));
  if (removable) {
    const button = el("button", "Remove last participant", "quiet");
    button.type = "button";
    button.addEventListener("click", () => {
      if (partyDraft.participants[index]?.items.length) {
        return error("Remove this participant’s dishes before removing the participant.");
      }
      fieldset.remove();
      markPartyDirty();
    });
    fieldset.append(button);
  }
  return fieldset;
}

function markPartyDirty() {
  partyDirty = true;
  clearPartyApproval();
  $("recommendations").replaceChildren();
  $("recommend-note").textContent = "Save preferences to update recommendations.";
}

function renderParty(draft, refreshFields = false) {
  partyDraft = draft;
  if (refreshFields) {
    $("participants").replaceChildren(...draft.participants.map((person, index) =>
      participantForm(person, index, partyMode === "group" && index > 2 && index === draft.participants.length - 1)));
    $("recommend-person").replaceChildren(...draft.participants.map((person, index) => new Option(person.name, index)));
    partyDirty = !draft.revision;
  }
  $("party-cart").replaceChildren();
  for (const [index, person] of draft.participants.entries()) {
    const panel = el("div", undefined, "participant-total");
    const title = el("strong", `${person.name} · ${cash(person.total_paise)}`);
    const limit = el("small", `${cash(person.budget_paise - person.total_paise)} left · ${person.effective_diet}`);
    panel.append(title, limit);
    if (index > 0 && draft.revision) {
      const actions = el("div", undefined, "quantity-actions share-actions");
      const share = el("button", "Share link");
      share.type = "button";
      share.setAttribute("aria-label", `Share link for ${person.name}`);
      share.addEventListener("click", () => void partyAction(async () => {
        if (partyDirty) return error("Save preferences before sharing.");
        const route = partyPath(`/participants/${index}/invite`);
        const invite = await (await request(route, {method:"POST"})).json();
        $("guest-link").value = new URL(invite.path, location.origin).href;
        $("guest-link-status").textContent = "Expires in one hour. Creating a new link replaces this one.";
        $("share-panel").hidden = false;
        $("guest-link").select();
      }));
      const revoke = el("button", "Revoke");
      revoke.type = "button";
      revoke.setAttribute("aria-label", `Revoke link for ${person.name}`);
      revoke.addEventListener("click", () => void partyAction(async () => {
        await request(partyPath(`/participants/${index}/invite`), {method:"DELETE"});
        $("share-panel").hidden = false;
        $("guest-link").value = "";
        $("guest-link-status").textContent = "The guest link was revoked.";
      }));
      actions.append(share, revoke);
      panel.append(actions);
    }
    if (!person.items.length) panel.append(el("p", "No dishes yet.", "muted"));
    for (const item of person.items) {
      const line = el("div", undefined, "cart-line");
      line.append(el("span", `${item.quantity} × ${item.name}`));
      const controls = el("div", undefined, "quantity-actions");
      const button = (label, count) => {
        const control = el("button", label);
        control.type = "button";
        control.setAttribute("aria-label", `${label === "+" ? "Add" : "Remove"} one ${item.name} for ${person.name}`);
        control.addEventListener("click", () => void updatePartyItem(index, item.id, count));
        return control;
      };
      controls.append(button("−", item.quantity - 1), button("+", item.quantity + 1));
      line.append(controls);
      panel.append(line);
    }
    $("party-cart").append(panel);
  }
  $("party-total").textContent = `Total ${cash(draft.total_paise)}`;
  $("party-preview").disabled = draft.participants.some(person => !person.items.length);
}

async function updatePartyItem(index, id, quantity) {
  if (partyDirty) return error("Save preferences before changing the cart.");
  return partyAction(async () => {
    clearPartyApproval();
    const result = await request(partyPath(`/participants/${index}/items/${id}`), {
      method: "PUT", body: JSON.stringify({quantity}),
    });
    renderParty(await result.json());
    $("recommendations").replaceChildren();
    $("recommend-note").textContent = "Cart updated. Get new recommendations for the remaining budget.";
  });
}

async function switchOrderMode(mode) {
  if (partyPending || sending) return;
  partyMode = mode;
  for (const button of $("ordering-modes").querySelectorAll("button")) {
    button.setAttribute("aria-pressed", String(button.dataset.mode === mode));
  }
  $("workspace").hidden = mode !== "solo";
  $("party-workspace").hidden = mode === "solo";
  clearPartyApproval();
  $("party-order").textContent = "";
  $("share-panel").hidden = true;
  $("guest-link").value = "";
  if (mode === "solo") return;
  $("party-title").textContent = mode === "duo" ? "A meal for two" : "Bring everyone to the table";
  $("add-person").hidden = mode !== "group";
  $("participants").replaceChildren();
  $("recommendations").replaceChildren();
  $("recommend-note").textContent = "";
  await partyAction(async () => {
    const draft = await (await request(partyPath())).json();
    renderParty(draft, true);
    if (partyDirty) $("recommend-note").textContent = "Save preferences before choosing dishes.";
  });
}

$("ordering-modes").addEventListener("click", event => {
  const button = event.target.closest("button[data-mode]");
  if (button) void switchOrderMode(button.dataset.mode);
});
$("party-config").addEventListener("input", markPartyDirty);
$("add-person").addEventListener("click", () => {
  if (!partyDraft || partyPending) return;
  const index = $("participants").children.length;
  if (index >= 8) return error("Group orders support up to eight participants.");
  $("participants").append(participantForm({name:`Guest ${index}`, diet:"veg", allergens:[], budget_paise:50000}, index, true));
  markPartyDirty();
});
$("party-config").addEventListener("submit", event => {
  event.preventDefault();
  void partyAction(async () => {
    const participants = [...$("participants").children].map(field => {
      const values = (name) => field.querySelector(`[name="${name}"]`).value;
      return {name: values("name"), diet: values("diet"), budget: values("budget"),
        allergens: values("allergens").split(",").map(a => a.trim()).filter(Boolean)};
    });
    const response = await request(partyPath("/participants"), {method:"PUT", body:JSON.stringify({participants})});
    clearPartyApproval();
    $("share-panel").hidden = true;
    $("guest-link").value = "";
    renderParty(await response.json(), true);
    $("recommend-note").textContent = "Preferences saved.";
  });
});
$("recommend").addEventListener("submit", event => {
  event.preventDefault();
  if (partyDirty) return error("Save the participant’s preferences first.");
  void partyAction(async () => {
    const person = $("recommend-person").value;
    const response = await request(partyPath(`/participants/${person}/recommendations?preference=${$("preference").value}`));
    const options = await response.json();
    $("recommendations").replaceChildren(...options.map(dish => {
      const card = el("article", undefined, "dish-card");
      const button = el("button", `Add · ${cash(dish.price_paise)}`, "primary");
      button.type = "button";
      button.addEventListener("click", () => void updatePartyItem(person, dish.id, 1));
      card.append(el("h3", dish.name), el("p", dish.restaurant_name, "muted"), el("p", dish.reason),
        el("small", dish.eta_minutes === null ? `Prep: ${dish.prep_minutes} min` : `City-centre ETA: ${dish.eta_minutes} min`), button);
      return card;
    }));
    $("recommend-note").textContent = options.length ? "" :
      "No eligible match for this participant. Try another priority or review the restaurant and budget.";
  });
});

function showPartyApproval(response) {
  partyReceipt = response.receipt;
  $("party-approval").hidden = false;
  $("party-approval-title").textContent = response.stage === 2 ? "Approve extra spend" : "Confirm this preview";
  $("party-approval-copy").textContent = response.stage === 2
    ? `Total ${cash(response.cart.total_paise)} exceeds the account budget or ₹2,000. Approve the extra spend to proceed.`
    : response.cart.participants.map(person => `${person.name}: ${cash(person.total_paise)}`).join(" · ")
      + ` · Total ${cash(response.cart.total_paise)}. Fees ${cash(response.cart.fees_paise)}.`;
  $("party-yes").textContent = response.stage === 2 ? "Approve extra spend and place order" : "Yes, approve preview";
  $("party-yes").focus();
}

$("party-preview").addEventListener("click", () => {
  if (partyDirty) return error("Save preferences before reviewing the order.");
  void partyAction(async () => showPartyApproval(await (await request(partyPath("/preview"), {method:"POST"})).json()));
});
$("refresh-party").addEventListener("click", () => void partyAction(async () => {
  clearPartyApproval();
  renderParty(await (await request(partyPath())).json());
}));
$("copy-guest-link").addEventListener("click", async () => {
  if (!$("guest-link").value) return;
  try {
    await navigator.clipboard.writeText($("guest-link").value);
    $("guest-link-status").textContent = "Link copied.";
  } catch {
    $("guest-link").select();
    $("guest-link-status").textContent = "Copy the selected link.";
  }
});
$("party-no").addEventListener("click", clearPartyApproval);
$("party-yes").addEventListener("click", () => {
  if (!partyReceipt || partyDirty) return;
  void partyAction(async () => {
    const result = await (await request(partyPath("/confirm"), {
      method:"POST", body:JSON.stringify({receipt:partyReceipt, confirmed:true}),
    })).json();
    if (result.receipt) return showPartyApproval(result);
    clearPartyApproval();
    $("share-panel").hidden = true;
    $("guest-link").value = "";
    $("party-order").textContent = `Simulated order placed · ${result.order_id}`;
    renderParty(await (await request(partyPath())).json());
    void track(result.order_id);
  });
});
