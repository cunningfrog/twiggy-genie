/* Twiggy Genie web app: streaming chat with visible tool calls, live cart, live order tracking, voice. */
(() => {
  const $ = (s) => document.querySelector(s);
  const state = { token: localStorage.getItem("tg_token"), sessionId: localStorage.getItem("tg_session"),
                  me: null, busy: false, events: null, orderCards: {} };
  const STEPS = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];

  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const md = (s) => esc(s).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>");
  const rupee = (n) => "₹" + Number(n || 0).toLocaleString("en-IN");

  async function api(path, opts = {}) {
    const headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
    if (state.token) headers.Authorization = "Bearer " + state.token;
    const res = await fetch(path, { ...opts, headers });
    const body = await res.json().catch(() => ({}));
    if (res.status === 401) { logout(); throw new Error("Please log in again."); }
    if (!res.ok) throw new Error(body.message || body.detail?.message || "Request failed");
    return body;
  }

  // ---------------- auth ----------------
  document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((x) => x.classList.toggle("active", x === t));
    $("#loginForm").classList.toggle("hidden", t.dataset.tab !== "login");
    $("#signupForm").classList.toggle("hidden", t.dataset.tab !== "signup");
    $("#authError").textContent = "";
  }));

  const checked = (form) => [...form.querySelectorAll(".allergens input:checked")].map((i) => i.value);

  $("#loginForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(e.target);
    try {
      const r = await api("/api/auth/login", { method: "POST", body: JSON.stringify(Object.fromEntries(f)) });
      onAuthed(r.token);
    } catch (err) { $("#authError").textContent = err.message; }
  });

  $("#signupForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = Object.fromEntries(new FormData(e.target));
    f.allergens = checked(e.target);
    f.default_budget = Number(f.default_budget || 500);
    try {
      const r = await api("/api/auth/signup", { method: "POST", body: JSON.stringify(f) });
      onAuthed(r.token);
    } catch (err) { $("#authError").textContent = err.message; }
  });

  function onAuthed(token) {
    state.token = token;
    localStorage.setItem("tg_token", token);
    boot();
  }

  function logout() {
    if (state.token) fetch("/api/auth/logout", { method: "POST", headers: { Authorization: "Bearer " + state.token } }).catch(() => {});
    localStorage.removeItem("tg_token"); localStorage.removeItem("tg_session");
    state.token = null; state.sessionId = null;
    if (state.events) state.events.abort();
    $("#appView").classList.add("hidden"); $("#authView").classList.remove("hidden");
    $("#logoutBtn").classList.add("hidden"); $("#whoami").textContent = "";
  }
  $("#logoutBtn").addEventListener("click", logout);

  // ---------------- profile ----------------
  function renderProfile(me) {
    const a = me.allergens.length ? me.allergens.map((x) => x.replace("_", " ")).join(", ") : "none";
    const diet = { veg: "Vegetarian", jain: "Jain", eggetarian: "Eggetarian", nonveg: "Non-veg" }[me.diet];
    $("#profileView").innerHTML = `<div><b>${esc(me.name || me.email)}</b></div>
      <div>${esc(me.address.line)}, ${esc(me.address.city)}</div>
      <div>Diet: ${esc(diet)} · Allergens: ${esc(a)}</div><div>Default budget: ${rupee(me.default_budget)}</div>`;
    $("#whoami").textContent = me.name || me.email;
    const f = $("#profileForm"); const el = (n) => f.elements.namedItem(n);
    el("address_line").value = me.address.line; el("city").value = me.address.city; el("diet").value = me.diet;
    el("default_budget").value = me.default_budget;
    f.querySelectorAll(".allergens input").forEach((i) => (i.checked = me.allergens.includes(i.value)));
  }
  $("#editProfileBtn").addEventListener("click", () => $("#profileForm").classList.toggle("hidden"));
  $("#profileForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = Object.fromEntries(new FormData(e.target));
    f.allergens = checked(e.target); f.default_budget = Number(f.default_budget);
    try {
      state.me = await api("/api/me", { method: "PUT", body: JSON.stringify(f) });
      renderProfile(state.me); e.target.classList.add("hidden"); refreshCart();
      sys("Profile saved. New diet and allergen rules apply to every dish from now on.");
    } catch (err) { alert(err.message); }
  });

  // ---------------- cart ----------------
  function renderCart(c) {
    const box = $("#cartItems");
    if (!c || !c.items || !c.items.length) {
      box.innerHTML = '<p class="muted">Your cart is empty.</p>'; $("#cartTotals").innerHTML = ""; $("#cartRestaurant").textContent = "";
      return;
    }
    $("#cartRestaurant").textContent = c.restaurant ? c.restaurant.name : "";
    box.innerHTML = "";
    for (const i of c.items) {
      const el = document.createElement("div"); el.className = "cart-line";
      el.innerHTML = `<div>${esc(i.name)}<span class="flag ${esc(i.veg_type)}">${esc(i.veg_type)}</span></div>
        <div class="qty"><button data-d="${esc(i.dish_id)}" data-q="${i.quantity - 1}">−</button>${i.quantity}
        <button data-d="${esc(i.dish_id)}" data-q="${i.quantity + 1}">+</button></div>
        <div class="meta">${rupee(i.unit_price)} each · spice ${i.spice_level}/5${i.allergens?.length ? " · contains " + esc(i.allergens.join(", ")) : ""}</div>`;
      box.appendChild(el);
    }
    box.querySelectorAll("button[data-d]").forEach((b) => b.addEventListener("click", async () => {
      try {
        const r = await api("/api/cart/items", { method: "POST", body: JSON.stringify({ dish_id: b.dataset.d, quantity: Number(b.dataset.q), mode: "set" }) });
        renderCart(r.cart);
        sys("Cart changed. Ask Genie for a fresh preview before ordering.");
      } catch (err) { alert(err.message); }
    }));
    const warn = [];
    if (c.over_budget) warn.push(`Above your ${rupee(c.budget)} budget`);
    if (c.high_value) warn.push("Above ₹2,000: needs two confirmations");
    $("#cartTotals").innerHTML = `<div class="row"><span>Items</span><span>${rupee(c.subtotal)}</span></div>
      <div class="row"><span>Delivery</span><span>${c.delivery_fee ? rupee(c.delivery_fee) : "Free"}</span></div>
      <div class="row grand"><span>Total</span><span>${rupee(c.total)}</span></div>
      ${c.eta_minutes ? `<div class="muted">Arrives in about ${c.eta_minutes} min</div>` : ""}
      ${warn.map((w) => `<div class="muted" style="color:var(--warn)">⚠️ ${esc(w)}</div>`).join("")}`;
  }
  async function refreshCart() { try { renderCart(await api("/api/cart")); } catch {} }

  // ---------------- orders + live tracking ----------------
  function renderOrders(list) {
    const box = $("#orders");
    if (!list.length) { box.innerHTML = '<p class="muted">No orders yet.</p>'; return; }
    box.innerHTML = list.slice(0, 6).map((o) => `<div class="order-row"><div><b>${esc(o.order_id)}</b> · ${esc(o.restaurant.name)}<br>
      <span class="muted">${rupee(o.total)} · ${new Date(o.placed_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</span></div>
      <div><span class="status-pill ${esc(o.status)}">${esc(o.status.replaceAll("_", " "))}</span>
      ${o.can_cancel ? `<br><button class="link" data-cancel="${esc(o.order_id)}">Cancel</button>` : ""}</div></div>`).join("");
    box.querySelectorAll("[data-cancel]").forEach((b) => b.addEventListener("click", async () => {
      if (!confirm("Cancel order " + b.dataset.cancel + "?")) return;
      try { await api(`/api/orders/${b.dataset.cancel}/cancel`, { method: "POST", body: "{}" }); refreshOrders(); }
      catch (err) { alert(err.message); }
    }));
  }
  async function refreshOrders() { try { renderOrders((await api("/api/orders")).orders); } catch {} }

  function orderCard(o) {
    let el = state.orderCards[o.order_id];
    if (!el) {
      el = document.createElement("div"); el.className = "order-card";
      state.orderCards[o.order_id] = el; addNode(el);
    }
    const idx = STEPS.indexOf(o.status);
    el.innerHTML = `<b>Order ${esc(o.order_id)}</b> · ${esc(o.restaurant?.name || "")}<div class="steps">
      ${STEPS.map((s, i) => `<span class="${idx >= i ? "on" : ""}"></span>`).join("")}</div>
      <div class="steps-label">${o.status === "CANCELLED" ? "Cancelled" : esc(o.status.replaceAll("_", " ").toLowerCase())}
      ${o.minutes_remaining && !["DELIVERED", "CANCELLED"].includes(o.status) ? ` · about ${o.minutes_remaining} min to go` : ""}</div>`;
  }

  async function listenEvents() {
    if (state.events) state.events.abort();
    const ctrl = new AbortController(); state.events = ctrl;
    try {
      const res = await fetch("/api/events", { headers: { Authorization: "Bearer " + state.token }, signal: ctrl.signal });
      const reader = res.body.getReader(); const dec = new TextDecoder(); let buf = "";
      while (true) {
        const { value, done } = await reader.read(); if (done) break;
        buf += dec.decode(value, { stream: true });
        let i;
        while ((i = buf.indexOf("\n\n")) >= 0) {
          const block = buf.slice(0, i); buf = buf.slice(i + 2);
          const data = block.split("\n").find((l) => l.startsWith("data:"));
          if (!data) continue;
          const ev = JSON.parse(data.slice(5));
          if (ev.type === "order_status") {
            const card = state.orderCards[ev.order_id];
            if (card) {
              const o = await api(`/api/orders/${ev.order_id}`).catch(() => null);
              if (o) orderCard(o);
            }
            if (ev.status === "DELIVERED") sys(`Order ${ev.order_id} delivered. Enjoy your meal! 🎉`);
            else if (ev.status === "OUT_FOR_DELIVERY") sys(`Order ${ev.order_id} is out for delivery.`);
            refreshOrders();
          }
        }
      }
    } catch (e) { if (e.name !== "AbortError") setTimeout(listenEvents, 3000); }
  }

  // ---------------- chat ----------------
  const messages = $("#messages");
  function addNode(el) { messages.appendChild(el); messages.scrollTop = messages.scrollHeight; return el; }
  function bubble(role, text) {
    const el = document.createElement("div"); el.className = "msg " + role;
    el.innerHTML = md(text); return addNode(el);
  }
  const sys = (t) => bubble("system", t);

  function traceBox() { const el = document.createElement("div"); el.className = "trace"; return addNode(el); }
  function toolNode(box, ev) {
    const d = document.createElement("details"); d.className = "tool" + (ev.blocked ? " blocked" : "");
    d.dataset.id = ev.id;
    d.innerHTML = `<summary>🔧 <span class="name">${esc(ev.name)}</span> <span class="status">…</span></summary>
      <pre>args ${esc(JSON.stringify(ev.args, null, 1))}</pre>`;
    box.appendChild(d); messages.scrollTop = messages.scrollHeight;
  }
  function toolResult(box, ev) {
    const d = box.querySelector(`[data-id="${ev.id}"]`); if (!d) return;
    d.classList.add(ev.ok ? "ok" : "err");
    d.querySelector(".status").textContent = (ev.ok ? "✓ " : "✗ ") + (ev.summary || "") + (ev.ms ? ` · ${ev.ms} ms` : "");
    if (ev.error) d.insertAdjacentHTML("beforeend", `<pre>${esc(JSON.stringify(ev.error, null, 1))}</pre>`);
  }

  function previewCard(p) {
    const el = document.createElement("div"); el.className = "preview";
    el.innerHTML = `<h4>Confirm your order · ${esc(p.restaurant.name)}</h4>
      <ul>${p.items.map((i) => `<li>${i.quantity} × ${esc(i.name)} · ${rupee(i.line_total)}</li>`).join("")}</ul>
      <div class="total">Total ${rupee(p.total)}</div>
      <div class="muted">Arrives in about ${p.eta_minutes} min · ${esc(p.deliver_to.line)}</div>
      ${(p.warnings || []).map((w) => `<div class="warn">⚠️ ${esc(w)}</div>`).join("")}
      <div class="muted">Confirmation expires in ${Math.round(p.expires_in_seconds / 60)} min.</div>
      <div class="actions"><button class="primary" data-a="yes">Yes, place order</button><button data-a="no">Not now</button></div>`;
    el.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
      el.classList.add("done"); el.querySelectorAll("button").forEach((x) => (x.disabled = true));
      send(b.dataset.a === "yes" ? "yes" : "no");
    }));
    return addNode(el);
  }

  function speak(text) {
    if (!$("#speakToggle").checked || !("speechSynthesis" in window)) return;
    const u = new SpeechSynthesisUtterance(text.replace(/\*\*/g, "").replace(/₹/g, "rupees ").slice(0, 400));
    u.lang = "en-IN"; speechSynthesis.cancel(); speechSynthesis.speak(u);
  }

  async function send(text) {
    if (!text.trim() || state.busy) return;
    state.busy = true; $("#chatForm button[type=submit]").disabled = true;
    bubble("user", text);
    const trace = traceBox();
    let asst = null, full = "";
    try {
      const res = await fetch("/api/chat", { method: "POST",
        headers: { "Content-Type": "application/json", Authorization: "Bearer " + state.token },
        body: JSON.stringify({ message: text, session_id: state.sessionId }) });
      if (res.status === 401) { logout(); return; }
      const reader = res.body.getReader(); const dec = new TextDecoder(); let buf = "";
      while (true) {
        const { value, done } = await reader.read(); if (done) break;
        buf += dec.decode(value, { stream: true });
        let i;
        while ((i = buf.indexOf("\n\n")) >= 0) {
          const block = buf.slice(0, i); buf = buf.slice(i + 2);
          const line = block.split("\n").find((l) => l.startsWith("data:")); if (!line) continue;
          const ev = JSON.parse(line.slice(5));
          switch (ev.type) {
            case "session": state.sessionId = ev.session_id; localStorage.setItem("tg_session", ev.session_id); break;
            case "token":
              if (!asst) { asst = bubble("assistant", ""); asst.classList.add("typing"); }
              full += ev.text; asst.innerHTML = md(full); messages.scrollTop = messages.scrollHeight; break;
            case "tool_call": toolNode(trace, ev); break;
            case "tool_result": toolResult(trace, ev); break;
            case "cart": renderCart(ev.cart); break;
            case "preview": previewCard(ev.preview); break;
            case "order": orderCard(ev.order); refreshOrders(); break;
            case "status": sys(ev.text); break;
            case "error": console.warn(ev.text); break;
            case "done":
              if (asst) asst.classList.remove("typing");
              if (ev.metrics) trace.insertAdjacentHTML("beforeend", `<div class="muted" style="font-size:.75rem">${ev.metrics.tool_calls} tool calls · ${ev.metrics.latency_ms} ms${ev.metrics.cost_usd ? " · $" + ev.metrics.cost_usd : ""}</div>`);
              speak(full); setChips(ev.awaiting); break;
          }
        }
      }
      if (!trace.children.length) trace.remove();
    } catch (err) { sys("Connection problem: " + err.message); }
    finally { state.busy = false; $("#chatForm button[type=submit]").disabled = false; $("#chatInput").focus(); }
  }

  $("#chatForm").addEventListener("submit", (e) => {
    e.preventDefault(); const v = $("#chatInput").value; $("#chatInput").value = ""; send(v);
  });
  $("#traceToggle").addEventListener("change", (e) => messages.classList.toggle("hide-trace", !e.target.checked));
  $("#newChatBtn").addEventListener("click", async () => {
    const r = await api("/api/chat/new", { method: "POST", body: "{}" });
    state.sessionId = r.session_id; localStorage.setItem("tg_session", r.session_id);
    messages.innerHTML = ""; state.orderCards = {}; greet();
  });

  function timeChips() {
    const h = new Date().getHours();
    const meal = h < 11 ? "breakfast" : h < 16 ? "lunch" : h < 19 ? "evening snack" : h < 23 ? "dinner" : "late-night snack";
    const veg = state.me && ["veg", "jain", "eggetarian"].includes(state.me.diet);
    return [`A light ${meal} under ₹300`, veg ? "Something spicy, paneer maybe" : "Chicken biryani for two",
      "A dessert under ₹150", "My usual", "Where is my order?"];
  }
  function setChips(awaiting) {
    const box = $("#chips"); box.innerHTML = "";
    const list = awaiting === "confirm" || awaiting === "high_value" ? ["yes", "Make it two", "Something less spicy", "no"]
      : awaiting === "choose_offer" ? ["1", "2", "3", "Something else"] : timeChips();
    for (const c of list) {
      const b = document.createElement("button"); b.className = "chip"; b.type = "button"; b.textContent = c;
      b.addEventListener("click", () => send(c)); box.appendChild(b);
    }
  }

  // ---------------- voice (bonus) ----------------
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) $("#micBtn").title = "Voice input needs Chrome or Edge";
  $("#micBtn").addEventListener("click", () => {
    if (!SR) { alert("Voice input needs Chrome or Edge."); return; }
    const rec = new SR(); rec.lang = "en-IN"; rec.interimResults = true;
    $("#micBtn").classList.add("listening");
    rec.onresult = (e) => {
      const t = [...e.results].map((r) => r[0].transcript).join(" ");
      $("#chatInput").value = t;
      if (e.results[e.results.length - 1].isFinal) { $("#chatInput").value = ""; send(t); }
    };
    rec.onend = () => $("#micBtn").classList.remove("listening");
    rec.onerror = () => $("#micBtn").classList.remove("listening");
    rec.start();
  });

  // ---------------- boot ----------------
  function greet() {
    const name = state.me?.name ? ", " + state.me.name.split(" ")[0] : "";
    bubble("assistant", `Hi${name}! Tell me what you feel like eating. I'll find it, show you a preview, and order only when you say **yes**.`);
    setChips(null);
  }

  async function loadHistory() {
    const h = await api("/api/chat/history" + (state.sessionId ? `?session_id=${state.sessionId}` : "")).catch(() => null);
    if (h && h.session_id && h.messages.length) {
      state.sessionId = h.session_id; localStorage.setItem("tg_session", h.session_id);
      for (const m of h.messages.slice(-16)) bubble(m.role, m.content);
      setChips(h.awaiting);
    } else greet();
  }

  async function boot() {
    try {
      const info = await fetch("/api/info").then((r) => r.json());
      $("#agentBadge").textContent = "Genie: " + info.agent;
      $("#mcpUrl").textContent = location.origin + "/mcp";
      if (!state.token) { $("#authView").classList.remove("hidden"); return; }
      state.me = await api("/api/me");
      renderProfile(state.me);
      $("#authView").classList.add("hidden"); $("#appView").classList.remove("hidden"); $("#logoutBtn").classList.remove("hidden");
      messages.innerHTML = "";
      await loadHistory(); refreshCart(); refreshOrders(); listenEvents();
    } catch (err) { console.warn(err); $("#authView").classList.remove("hidden"); }
  }
  $("#copyTokenBtn").addEventListener("click", async () => {
    await navigator.clipboard.writeText(state.token); $("#copyTokenBtn").textContent = "Copied";
    setTimeout(() => ($("#copyTokenBtn").textContent = "Copy my token"), 1500);
  });

  boot();
})();
