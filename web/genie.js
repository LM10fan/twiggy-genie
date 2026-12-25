"use strict";
const $ = id => document.getElementById(id);
const rupees = new Intl.NumberFormat("en-IN", {style: "currency", currency: "INR"});
let token = sessionStorage.getItem("twiggy-token");
let receipt = null;
let tracking;
let sending = false;

function error(message) {
  $("error").textContent = message;
  $("error").hidden = !message;
}

async function request(path, options = {}) {
  const headers = new Headers(options.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (options.body) headers.set("Content-Type", "application/json");
  const result = await fetch(path, {...options, headers});
  if (!result.ok) {
    const data = await result.json();
    throw new Error(typeof data.detail === "string" ? data.detail : "Check the submitted fields and try again.");
  }
  return result;
}

async function events(response, handle) {
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let remaining = "";
  try {
    while (true) {
      const {value, done} = await reader.read();
      if (done) break;
      remaining += value;
      let boundary;
      while ((boundary = remaining.indexOf("\n\n")) !== -1) {
        const [type, data] = remaining.slice(0, boundary).split("\n");
        remaining = remaining.slice(boundary + 2);
        if (type.startsWith("event: ") && data?.startsWith("data: ")) {
          handle(type.slice(7), JSON.parse(data.slice(6)));
        }
      }
    }
  } finally {
    await reader.cancel();
  }
}

function message(text, type = "") {
  const node = document.createElement("p");
  node.className = `message ${type}`;
  node.textContent = text;
  $("messages").append(node);
  $("messages").scrollTop = $("messages").scrollHeight;
  return node;
}

function renderCart(cart) {
  $("cart").replaceChildren();
  for (const item of cart.items) {
    const line = document.createElement("li");
    line.textContent = `${item.quantity} × ${item.name || item.id} · ${rupees.format(item.price_paise * item.quantity / 100)}`;
    $("cart").append(line);
  }
  $("total").textContent = cart.items.length ? `Total ${rupees.format(cart.total_paise / 100)}` : "Your cart is empty.";
}

function approval(data) {
  receipt = data?.receipt || null;
  $("approval").hidden = !receipt;
  $("yes").textContent = data?.stage === 2 ? "Yes, approve extra spend" : "Yes, place order";
}

async function track(orderId) {
  tracking?.abort();
  const controller = new AbortController();
  tracking = controller;
  sessionStorage.setItem("twiggy-order", orderId);
  let previous;
  let failures = 0;
  let retryDelay = 750;
  while (!controller.signal.aborted) {
    let terminal = false;
    try {
      const response = await request(`/api/genie/orders/${orderId}/events`, {signal: controller.signal});
      await events(response, (type, data) => {
        if (type === "expired") {
          error("Sign in to continue tracking.");
          terminal = true;
        }
        if (type !== "order_status") return;
        if (previous !== data.status) {
          const update = `Order update · ${data.status.replaceAll("_", " ")}`;
          message(update);
          if ($("party-order")?.textContent) $("party-order").textContent = `${update} · ${orderId}`;
        }
        previous = data.status;
        terminal = ["DELIVERED", "CANCELLED"].includes(data.status);
      });
      failures = 0;
      retryDelay = 750;
    } catch (failure) {
      if (controller.signal.aborted) return;
      failures += 1;
      if (failures >= 5) {
        error("Order tracking paused. Reload to reconnect.");
        return;
      }
      retryDelay = Math.min(8000, retryDelay * 2);
    }
    if (terminal) {
      sessionStorage.removeItem("twiggy-order");
      return;
    }
    await new Promise(resolve => setTimeout(resolve, retryDelay));
  }
}

async function send(text) {
  if (!text.trim() || sending) return;
  sending = true;
  $("send").disabled = $("logout").disabled = $("yes").disabled = $("no").disabled = true;
  error("");
  const activeReceipt = receipt;
  approval(null);
  message(text, "user");
  let reply;
  let trace;
  try {
    const response = await request("/api/genie/chat", {
      method: "POST", body: JSON.stringify({message: text, receipt: activeReceipt}),
    });
    await events(response, (type, data) => {
      if (type === "approval") approval(data);
      if (type === "cart") renderCart(data);
      if (type === "text") {
        if (!reply) reply = message(data.text);
        else reply.textContent += `\n\n${data.text}`;
        $("messages").scrollTop = $("messages").scrollHeight;
      }
      if (type === "tool") {
        trace = document.createElement("li");
        trace.textContent = `${data.name} · running`;
        trace.title = JSON.stringify(data.arguments);
        $("trace").prepend(trace);
      }
      if (type === "tool_result" && trace) trace.textContent = `${data.name} · ${data.ok ? "done" : "rejected"}`;
      if (type === "order") void track(data.order_id);
    });
  } catch (failure) {
    error(failure.message);
  } finally {
    sending = false;
    $("send").disabled = $("logout").disabled = $("yes").disabled = $("no").disabled = false;
    $("message").focus();
  }
}

function profileFields() {
  const form = new FormData($("demo"));
  return {
    city: form.get("city"), diet: form.get("diet"), budget: form.get("budget"),
    allergens: form.get("allergens").split(",").map(value => value.trim()).filter(Boolean),
  };
}

async function openWorkspace() {
  const profile = await (await request("/api/profile")).json();
  const cart = await (await request("/api/cart")).json();
  $("profile").textContent = `${profile.city} · ${profile.diet} · budget ${rupees.format(profile.budget_paise / 100)}`;
  renderCart(cart);
  $("welcome").hidden = true;
  $("workspace").hidden = $("logout").hidden = $("ordering-modes").hidden = false;
  $("message").focus();
}

async function start(path, body) {
  error("");
  try {
    const auth = await (await request(path, {method: "POST", body: JSON.stringify(body)})).json();
    token = auth.token;
    sessionStorage.setItem("twiggy-token", token);
    await openWorkspace();
  } catch (failure) {
    error(failure.message);
  }
}

$("solo-suggestions").addEventListener("click", event => {
  const button = event.target.closest("button[data-prompt]");
  if (button) void send(button.dataset.prompt);
});
$("demo").addEventListener("submit", event => {
  event.preventDefault();
  void start("/api/eval/token", profileFields());
});
$("account").addEventListener("submit", event => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  const credentials = {email: form.get("email"), password: form.get("password")};
  const mode = event.submitter?.value || "login";
  const body = mode === "signup" ? {...profileFields(), ...credentials, address: form.get("address")} : credentials;
  void start(`/api/auth/${mode}`, body);
});
$("chat").addEventListener("submit", event => {
  event.preventDefault();
  const input = $("message");
  const value = input.value;
  input.value = "";
  void send(value);
});
$("yes").addEventListener("click", () => void send("yes"));
$("no").addEventListener("click", () => void send("no"));
$("logout").addEventListener("click", () => {
  sessionStorage.removeItem("twiggy-token");
  sessionStorage.removeItem("twiggy-order");
  location.reload();
});
if (token) {
  openWorkspace().then(() => {
    const orderId = sessionStorage.getItem("twiggy-order");
    if (orderId) void track(orderId);
  }).catch(failure => error(failure.message));
}
