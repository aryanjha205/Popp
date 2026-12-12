const TOKEN_KEY = "popp_auth_token";

const state = {
  user: null,
  token: localStorage.getItem(TOKEN_KEY) || "",
  activeTab: null,
  catalog: { packages: [], addons: [] },
  categoryFilter: "All",
  tierFilter: "All",
  searchQuery: "",
  selectedPackage: null,
  selectedAddonIds: new Set(),
  clientBookings: [],
  decoratorTasks: [],
  decoratorPayouts: null,
  adminOverview: null,
  adminBookings: [],
  adminDecoratorsByCity: {},
  adminAllDecorators: [],
  adminPayouts: [],
  adminCatalog: { packages: [], addons: [] },
  adminLogs: [],
  deferredInstallPrompt: null,
  posterTimers: {},
};

const CATEGORIES = [
  "All",
  "Birthday",
  "Anniversary",
  "Proposal",
  "Baby Shower",
  "Housewarming",
  "Festive",
  "Corporate",
];

const POSTERS = [
  {
    badge: "LUXE PROPOSAL ARCHES",
    title: "Turn any rooftop into a 'Yes' in 120 mins.",
    desc: "Floral ring arches, marquee lights & rose-lined walkways styled by Popp ★4.9 pros.",
    category: "Proposal",
    cta: "Explore Proposals",
    image: "https://images.unsplash.com/photo-1511285560929-80b456fea0bc?auto=format&fit=crop&w=1200&q=80",
  },
  {
    badge: "BIRTHDAY LOUNGES",
    title: "Velvet rose arches & midnight confetti.",
    desc: "Express apartment setups starting at ₹2,499 with instant email & WhatsApp tracking.",
    category: "Birthday",
    cta: "Explore Birthdays",
    image: "https://images.unsplash.com/photo-1530103862676-de8c9debad1d?auto=format&fit=crop&w=1200&q=80",
  },
  {
    badge: "CANDLELIGHT ANNIVERSARIES",
    title: "Sheer canopies, 60+ candles & memories.",
    desc: "Romantic living room & dining transformations with optional mini photo shoot.",
    category: "Anniversary",
    cta: "Explore Anniversaries",
    image: "https://images.unsplash.com/photo-1519741497674-611481863552?auto=format&fit=crop&w=1200&q=80",
  },
  {
    badge: "FESTIVE & POP-UP STYLING",
    title: "Marigold torans, lanterns & brand garlands.",
    desc: "Curated decor for Baby Showers, Housewarmings, Festivals, and Shop Pop-Ups.",
    category: "Corporate",
    cta: "Explore Pop-Ups",
    image: "https://images.unsplash.com/photo-1540575467063-178a50c2df87?auto=format&fit=crop&w=1200&q=80",
  },
];

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function formatInr(amount) {
  return `₹${Number(amount || 0).toLocaleString("en-IN", {
    minimumFractionDigits: 0,
    maximumFractionDigits: 2,
  })}`;
}

function showToast(msg, durationMs = 3800) {
  const toast = document.getElementById("toast");
  toast.textContent = msg;
  toast.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => toast.classList.add("hidden"), durationMs);
}

function launchConfetti() {
  const wrap = document.createElement("div");
  wrap.className = "confetti-burst";
  const colors = ["#FF4D6D", "#FFB703", "#2EC4B6", "#FFFFFF"];
  for (let i = 0; i < 28; i += 1) {
    const piece = document.createElement("span");
    piece.className = "confetti-piece";
    piece.style.left = `${Math.random() * 100}%`;
    piece.style.top = `${15 + Math.random() * 25}%`;
    piece.style.background = colors[i % colors.length];
    piece.style.animationDelay = `${Math.random() * 0.25}s`;
    wrap.appendChild(piece);
  }
  document.body.appendChild(wrap);
  setTimeout(() => wrap.remove(), 1800);
}

function renderSkeletons(containerId, count = 3) {
  const el = document.getElementById(containerId);
  if (!el) return;
  el.innerHTML = Array.from({ length: count })
    .map(() => `<div class="skeleton-card"></div>`)
    .join("");
}

function renderErrorCard(containerId, message, retryFn) {
  const el = document.getElementById(containerId);
  if (!el) return;
  el.innerHTML = `
    <div class="glass item-card" style="border-color:rgba(255,77,109,0.5);">
      <h3 style="margin-top:0;color:#ff8ca1;">Could not load this view</h3>
      <p style="color:var(--text-muted);">${escapeHtml(message)}</p>
      <button class="btn btn-primary btn-sm" id="retry-${containerId}">Retry</button>
    </div>
  `;
  const btn = document.getElementById(`retry-${containerId}`);
  if (btn && retryFn) btn.addEventListener("click", retryFn);
}

function setToken(token) {
  state.token = token || "";
  if (state.token) localStorage.setItem(TOKEN_KEY, state.token);
  else localStorage.removeItem(TOKEN_KEY);
}

async function api(path, options = {}) {
  const headers = { "Content-Type": "application/json", ...(options.headers || {}) };
  if (state.token) {
    headers.Authorization = `Bearer ${state.token}`;
  }
  const opts = {
    credentials: "same-origin",
    ...options,
    headers,
  };
  const res = await fetch(path, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    if (res.status === 401 && path !== "/api/auth/login") {
      setToken("");
    }
    throw new Error(data.error || `Request failed (${res.status})`);
  }
  return data;
}

// ---------------------------------------------------------------------------
// Animated Poster Carousel
// ---------------------------------------------------------------------------

function mountPosterCarousel(containerId, isClientLoggedIn = false) {
  const container = document.getElementById(containerId);
  if (!container) return;

  clearInterval(state.posterTimers[containerId]);
  let activeIdx = 0;

  container.innerHTML = `
    <div class="poster-track" id="${containerId}-track">
      ${POSTERS.map(
        (p, idx) => `
        <div class="poster-slide ${idx === 0 ? "active" : ""}">
          <img class="poster-bg" src="${escapeHtml(p.image)}" alt="${escapeHtml(p.title)}" />
          <div class="poster-overlay"></div>
          <span class="poster-sparkle" style="top:20px;right:26px;">✦</span>
          <span class="poster-sparkle" style="top:54px;right:78px;animation-delay:1.1s;color:#FFB703;">✨</span>
          <div class="poster-content">
            <span class="badge badge-gold"><span class="live-dot"></span> ${escapeHtml(p.badge)}</span>
            <h2>${escapeHtml(p.title)}</h2>
            <p>${escapeHtml(p.desc)}</p>
            <button type="button" class="btn btn-primary btn-sm" data-poster-cat="${escapeHtml(p.category)}">
              ${isClientLoggedIn ? `${escapeHtml(p.cta)} →` : "Explore Themes & Book →"}
            </button>
          </div>
        </div>
      `
      ).join("")}
    </div>
    <div class="poster-controls">
      <button type="button" class="poster-arrow" data-poster-prev="${containerId}" aria-label="Previous">&#8249;</button>
      ${POSTERS.map((_, i) => `<button type="button" class="poster-dot ${i === 0 ? "active" : ""}" data-poster-dot="${i}" aria-label="Slide ${i + 1}"></button>`).join("")}
      <button type="button" class="poster-arrow" data-poster-next="${containerId}" aria-label="Next">&#8250;</button>
    </div>
  `;

  const track = document.getElementById(`${containerId}-track`);
  const slides = Array.from(container.querySelectorAll(".poster-slide"));
  const dots = Array.from(container.querySelectorAll("[data-poster-dot]"));

  function goTo(idx) {
    activeIdx = (idx + POSTERS.length) % POSTERS.length;
    track.style.transform = `translateX(-${activeIdx * 100}%)`;
    slides.forEach((s, i) => s.classList.toggle("active", i === activeIdx));
    dots.forEach((d, i) => d.classList.toggle("active", i === activeIdx));
  }

  container.querySelector(`[data-poster-prev="${containerId}"]`).addEventListener("click", () => goTo(activeIdx - 1));
  container.querySelector(`[data-poster-next="${containerId}"]`).addEventListener("click", () => goTo(activeIdx + 1));
  dots.forEach((d) => d.addEventListener("click", () => goTo(Number(d.dataset.posterDot))));

  container.querySelectorAll("[data-poster-cat]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const cat = btn.dataset.posterCat;
      if (state.user && state.user.role === "client") {
        state.categoryFilter = cat;
        state.activeTab = "explore";
        renderCategoryChips();
        loadCatalog();
        document.getElementById("catalogGrid").scrollIntoView({ behavior: "smooth" });
      } else {
        document.getElementById("loginEmail").focus();
        showToast("Sign in or tap 'Client App' demo below to book this theme!");
      }
    });
  });

  state.posterTimers[containerId] = setInterval(() => goTo(activeIdx + 1), 4600);
}

// ---------------------------------------------------------------------------
// PWA Service Worker & Install Prompt
// ---------------------------------------------------------------------------

if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/service-worker.js").catch(() => {});
  });
}

window.addEventListener("beforeinstallprompt", (e) => {
  e.preventDefault();
  state.deferredInstallPrompt = e;
  document.getElementById("installAppBtn").classList.remove("hidden");
});

document.getElementById("installAppBtn").addEventListener("click", async () => {
  if (!state.deferredInstallPrompt) return;
  state.deferredInstallPrompt.prompt();
  await state.deferredInstallPrompt.userChoice;
  state.deferredInstallPrompt = null;
  document.getElementById("installAppBtn").classList.add("hidden");
});

// ---------------------------------------------------------------------------
// Auth & Portal Routing
// ---------------------------------------------------------------------------

function setAuthError(msg) {
  const box = document.getElementById("authErrorBox");
  if (!msg) {
    box.classList.add("hidden");
    box.textContent = "";
    return;
  }
  box.textContent = msg;
  box.classList.remove("hidden");
}

document.querySelectorAll("[data-auth-tab]").forEach((btn) => {
  btn.addEventListener("click", () => {
    setAuthError("");
    document.querySelectorAll("[data-auth-tab]").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    const mode = btn.dataset.authTab;
    document.getElementById("loginForm").classList.toggle("hidden", mode !== "login");
    document.getElementById("registerForm").classList.toggle("hidden", mode !== "register");
  });
});

document.querySelectorAll("[data-toggle-pw]").forEach((btn) => {
  btn.addEventListener("click", () => {
    const input = document.getElementById(btn.dataset.togglePw);
    const showing = input.type === "text";
    input.type = showing ? "password" : "text";
    btn.textContent = showing ? "Show" : "Hide";
  });
});

document.querySelectorAll("[data-demo-role]").forEach((btn) => {
  btn.addEventListener("click", async () => {
    setAuthError("");
    try {
      const data = await api("/api/auth/demo-login", {
        method: "POST",
        body: JSON.stringify({
          role: btn.dataset.demoRole,
          email: btn.dataset.demoEmail || undefined,
        }),
      });
      setToken(data.token);
      onAuthenticated(data.user);
      showToast(`Signed in as ${data.user.name} (${data.user.role})`);
    } catch (err) {
      setAuthError(err.message);
      showToast(err.message);
    }
  });
});

document.getElementById("loginForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  setAuthError("");
  const submitBtn = document.getElementById("loginSubmitBtn");
  submitBtn.disabled = true;
  submitBtn.textContent = "Signing in...";
  try {
    const data = await api("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({
        email: document.getElementById("loginEmail").value,
        password: document.getElementById("loginPassword").value,
      }),
    });
    setToken(data.token);
    onAuthenticated(data.user);
    showToast(`Welcome back, ${data.user.name}!`);
  } catch (err) {
    setAuthError(err.message);
  } finally {
    submitBtn.disabled = false;
    submitBtn.textContent = "Sign In to Popp";
  }
});

document.getElementById("registerForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  setAuthError("");
  const submitBtn = document.getElementById("registerSubmitBtn");
  submitBtn.disabled = true;
  submitBtn.textContent = "Creating account...";
  try {
    const data = await api("/api/auth/register", {
      method: "POST",
      body: JSON.stringify({
        name: document.getElementById("regName").value,
        email: document.getElementById("regEmail").value,
        phone: document.getElementById("regPhone").value,
        city: document.getElementById("regCity").value,
        role: document.getElementById("regRole").value,
        password: document.getElementById("regPassword").value,
      }),
    });
    setToken(data.token);
    onAuthenticated(data.user);
    launchConfetti();
    showToast("Account created! Welcome to Popp.");
  } catch (err) {
    setAuthError(err.message);
  } finally {
    submitBtn.disabled = false;
    submitBtn.textContent = "Create Account & Enter";
  }
});

document.getElementById("logoutBtn").addEventListener("click", async () => {
  try {
    await api("/api/auth/logout", { method: "POST" });
  } catch {
    // ignore logout error
  }
  setToken("");
  state.user = null;
  renderShell();
  showToast("Signed out.");
});

function onAuthenticated(user) {
  state.user = user;
  if (user.role === "client") state.activeTab = "explore";
  else if (user.role === "decorator") state.activeTab = "tasks";
  else if (user.role === "admin") state.activeTab = "dispatch";
  window.scrollTo({ top: 0, behavior: "smooth" });
  renderShell();
}

function renderShell() {
  const authView = document.getElementById("authView");
  const clientPortal = document.getElementById("clientPortal");
  const decoratorPortal = document.getElementById("decoratorPortal");
  const adminPortal = document.getElementById("adminPortal");
  const bottomNav = document.getElementById("bottomNav");
  const rolePill = document.getElementById("currentRolePill");
  const logoutBtn = document.getElementById("logoutBtn");

  [authView, clientPortal, decoratorPortal, adminPortal].forEach((el) => el.classList.add("hidden"));
  bottomNav.classList.add("hidden");
  rolePill.classList.add("hidden");
  logoutBtn.classList.add("hidden");

  if (!state.user) {
    authView.classList.remove("hidden");
    mountPosterCarousel("authPosterCarousel", false);
    return;
  }

  rolePill.textContent = `${state.user.role} • ${state.user.name.split(" ")[0]}`;
  rolePill.classList.remove("hidden");
  logoutBtn.classList.remove("hidden");
  bottomNav.classList.remove("hidden");

  if (state.user.role === "client") {
    clientPortal.classList.remove("hidden");
    renderBottomNav([
      { id: "explore", icon: "✨", label: "Explore" },
      { id: "bookings", icon: "📦", label: "My Bookings" },
      { id: "account", icon: "👤", label: "Account" },
    ]);
    switchClientTab(state.activeTab || "explore");
  } else if (state.user.role === "decorator") {
    decoratorPortal.classList.remove("hidden");
    document.getElementById("decoratorWelcomeTitle").textContent = `Hi ${state.user.name.split(" ")[0]} • ★${Number(state.user.avg_rating || 5).toFixed(1)}`;
    renderBottomNav([
      { id: "tasks", icon: "🎨", label: "My Tasks" },
      { id: "payouts", icon: "💸", label: "Payouts" },
      { id: "profile", icon: "⭐", label: "Profile" },
    ]);
    switchDecoratorTab(state.activeTab || "tasks");
  } else if (state.user.role === "admin") {
    adminPortal.classList.remove("hidden");
    renderBottomNav([
      { id: "dispatch", icon: "🧭", label: "Dispatch" },
      { id: "payouts", icon: "💳", label: "Payouts" },
      { id: "catalog", icon: "📦", label: "Catalog & Team" },
      { id: "logs", icon: "✉️", label: "Email Logs" },
    ]);
    switchAdminTab(state.activeTab || "dispatch");
  }
}

function renderBottomNav(items) {
  const nav = document.getElementById("bottomNav");
  nav.innerHTML = items
    .map(
      (item) => `
      <button class="nav-btn ${state.activeTab === item.id ? "active" : ""}" data-nav-tab="${item.id}">
        <span class="nav-icon">${item.icon}</span>
        <span>${item.label}</span>
      </button>
    `
    )
    .join("");

  nav.querySelectorAll("[data-nav-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.activeTab = btn.dataset.navTab;
      window.scrollTo({ top: 0, behavior: "smooth" });
      renderShell();
    });
  });
}

// ---------------------------------------------------------------------------
// CLIENT PORTAL
// ---------------------------------------------------------------------------

async function switchClientTab(tab) {
  document.getElementById("clientExploreTab").classList.toggle("hidden", tab !== "explore");
  document.getElementById("clientBookingsTab").classList.toggle("hidden", tab !== "bookings");
  document.getElementById("clientAccountTab").classList.toggle("hidden", tab !== "account");

  if (tab === "explore") {
    mountPosterCarousel("clientPosterCarousel", true);
    await loadCatalog();
  }
  if (tab === "bookings") await loadClientBookings();
  if (tab === "account") renderClientProfile();
}

function renderCategoryChips() {
  const wrap = document.getElementById("categoryChips");
  wrap.innerHTML = CATEGORIES.map(
    (cat) => `
    <button class="chip ${state.categoryFilter === cat ? "active" : ""}" data-cat="${escapeHtml(cat)}">
      ${escapeHtml(cat)}
    </button>
  `
  ).join("");

  wrap.querySelectorAll("[data-cat]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.categoryFilter = btn.dataset.cat;
      renderCategoryChips();
      loadCatalog();
    });
  });
}

document.getElementById("tierFilter").addEventListener("change", (e) => {
  state.tierFilter = e.target.value;
  loadCatalog();
});

document.getElementById("catalogSearch").addEventListener("input", (e) => {
  state.searchQuery = e.target.value;
  loadCatalog();
});

async function loadCatalog() {
  renderCategoryChips();
  renderSkeletons("catalogGrid", 3);
  const params = new URLSearchParams();
  if (state.categoryFilter !== "All") params.set("category", state.categoryFilter);
  if (state.tierFilter !== "All") params.set("tier", state.tierFilter);
  if (state.searchQuery.trim()) params.set("q", state.searchQuery.trim());

  try {
    const data = await api(`/api/catalog?${params.toString()}`);
    state.catalog = data;
    renderCatalogGrid();
  } catch (err) {
    renderErrorCard("catalogGrid", err.message, loadCatalog);
  }
}

function renderCatalogGrid() {
  const grid = document.getElementById("catalogGrid");
  if (!state.catalog.packages.length) {
    grid.innerHTML = `<div class="glass item-card">No packages match your current filters. Try clearing your search or choosing "All".</div>`;
    return;
  }

  grid.innerHTML = state.catalog.packages
    .map(
      (pkg, idx) => `
      <article class="glass pkg-card animate-in" style="animation-delay:${Math.min(idx * 45, 250)}ms;">
        <div class="pkg-img-wrap">
          <img class="pkg-img" src="${escapeHtml(pkg.image_url)}" alt="${escapeHtml(pkg.title)}" loading="lazy" />
        </div>
        <div class="pkg-body">
          <div class="pkg-meta">
            <span class="badge badge-coral">${escapeHtml(pkg.category)}</span>
            <span class="badge badge-gold">${escapeHtml(pkg.budget_tier)} &bull; ${pkg.setup_duration_mins}m</span>
          </div>
          <h3 class="pkg-title">${escapeHtml(pkg.title)}</h3>
          <p class="pkg-desc">${escapeHtml(pkg.description)}</p>
          <div class="pkg-footer">
            <div>
              <div style="font-size:11px;color:var(--text-muted);">Starting at</div>
              <div class="price-tag">${formatInr(pkg.price_inr)}</div>
            </div>
            <button class="btn btn-primary btn-sm" data-book-pkg="${pkg.id}">Customize &amp; Book</button>
          </div>
        </div>
      </article>
    `
    )
    .join("");

  grid.querySelectorAll("[data-book-pkg]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const pkg = state.catalog.packages.find((p) => Number(p.id) === Number(btn.dataset.bookPkg));
      if (pkg) openBookingModal(pkg);
    });
  });
}

function openBookingModal(pkg) {
  state.selectedPackage = pkg;
  state.selectedAddonIds = new Set();

  document.getElementById("modalPkgTitle").textContent = pkg.title;
  document.getElementById("modalPkgMeta").textContent = `${pkg.category} • ${pkg.budget_tier} Tier • ${formatInr(pkg.price_inr)}`;

  const tomorrow = new Date(Date.now() + 86400000).toISOString().slice(0, 10);
  document.getElementById("bookDate").value = tomorrow;
  document.getElementById("bookCity").value = state.user?.city || "Mumbai";
  document.getElementById("bookPhone").value = state.user?.phone || "";
  document.getElementById("bookEmail").value = state.user?.email || "";

  const addonsWrap = document.getElementById("modalAddonsList");
  addonsWrap.innerHTML = state.catalog.addons
    .map(
      (addon) => `
      <label class="addon-option">
        <div>
          <input type="checkbox" data-addon-id="${addon.id}" style="margin-right:8px;" />
          <strong>${escapeHtml(addon.name)}</strong>
          <div style="font-size:12px;color:var(--text-muted);margin-left:22px;">${escapeHtml(addon.description)}</div>
        </div>
        <span style="color:var(--gold);font-weight:700;">+${formatInr(addon.price_inr)}</span>
      </label>
    `
    )
    .join("");

  addonsWrap.querySelectorAll("[data-addon-id]").forEach((cb) => {
    cb.addEventListener("change", () => {
      const id = Number(cb.dataset.addonId);
      if (cb.checked) state.selectedAddonIds.add(id);
      else state.selectedAddonIds.delete(id);
      updateModalPricing();
    });
  });

  updateModalPricing();
  document.getElementById("bookingModal").classList.remove("hidden");
}

function updateModalPricing() {
  const pkg = state.selectedPackage;
  if (!pkg) return;
  let addonsSum = 0;
  state.catalog.addons.forEach((a) => {
    if (state.selectedAddonIds.has(Number(a.id))) addonsSum += Number(a.price_inr);
  });
  const subtotal = Number(pkg.price_inr) + addonsSum;
  const tax = Math.round(subtotal * 0.18 * 100) / 100;
  const total = Math.round((subtotal + tax) * 100) / 100;

  document.getElementById("modalPriceBreakdown").innerHTML = `
    <div class="price-row"><span>${escapeHtml(pkg.title)}</span><span>${formatInr(pkg.price_inr)}</span></div>
    <div class="price-row"><span>Selected Add-Ons (${state.selectedAddonIds.size})</span><span>${formatInr(addonsSum)}</span></div>
    <div class="price-row"><span>GST (18%)</span><span>${formatInr(tax)}</span></div>
    <div class="price-row grand"><span>Total Payable</span><span>${formatInr(total)}</span></div>
  `;
}

document.getElementById("closeBookingModal").addEventListener("click", () => {
  document.getElementById("bookingModal").classList.add("hidden");
});

document.getElementById("createBookingForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!state.selectedPackage) return;
  try {
    const res = await api("/api/client/bookings", {
      method: "POST",
      body: JSON.stringify({
        package_id: state.selectedPackage.id,
        addon_ids: Array.from(state.selectedAddonIds),
        event_date: document.getElementById("bookDate").value,
        time_slot: document.getElementById("bookSlot").value,
        city: document.getElementById("bookCity").value,
        contact_phone: document.getElementById("bookPhone").value,
        contact_email: document.getElementById("bookEmail").value,
        address: document.getElementById("bookAddress").value,
      }),
    });
    document.getElementById("bookingModal").classList.add("hidden");
    launchConfetti();
    showToast(`Booking #POPP-${res.booking.id} confirmed! Confirmation email ${res.email_log.delivery_status}.`);
    state.activeTab = "bookings";
    renderShell();
  } catch (err) {
    showToast(err.message);
  }
});

document.getElementById("refreshClientBookings").addEventListener("click", loadClientBookings);

async function loadClientBookings() {
  renderSkeletons("clientBookingsList", 2);
  try {
    const data = await api("/api/client/bookings");
    state.clientBookings = data.bookings;
    renderClientBookings();
  } catch (err) {
    renderErrorCard("clientBookingsList", err.message, loadClientBookings);
  }
}

function renderTimeline(status) {
  const steps = [
    { key: "Pending", label: "Pending" },
    { key: "Assigned", label: "Decorator Assigned" },
    { key: "En Route", label: "En Route" },
    { key: "In Progress", label: "Setup In Progress" },
    { key: "Completed", label: "Completed" },
  ];
  const idx = steps.findIndex((s) => s.key === status);
  return `
    <div class="timeline">
      ${steps
        .map((s, i) => {
          const cls = i < idx ? "done" : i === idx ? (status === "Completed" ? "done" : "current") : "";
          return `<div class="step-pill ${cls}">${s.label}</div>`;
        })
        .join("")}
    </div>
  `;
}

function renderClientBookings() {
  const list = document.getElementById("clientBookingsList");
  if (!state.clientBookings.length) {
    list.innerHTML = `<div class="glass item-card">You haven't booked a celebration setup yet. Explore packages to get started!</div>`;
    return;
  }

  list.innerHTML = state.clientBookings
    .map((b, idx) => {
      const addonsText = b.addons.length ? b.addons.map((a) => a.name).join(", ") : "None";
      const decHtml = b.decorator
        ? `<div class="badge badge-gold">&#9733; ${b.decorator.avg_rating.toFixed(1)} &bull; ${escapeHtml(b.decorator.name)} assigned</div>`
        : `<div class="badge badge-muted">Awaiting Admin Top-Rated Dispatch</div>`;

      const ratingSection =
        b.status === "Completed"
          ? b.client_rating
            ? `<div class="badge badge-emerald" style="margin-top:10px;">Your Rating: ${"★".repeat(b.client_rating)} (${b.client_rating}/5) ${b.client_review ? `— "${escapeHtml(b.client_review)}"` : ""}</div>`
            : `
            <div style="margin-top:14px;padding-top:12px;border-top:1px solid rgba(255,255,255,0.1);" data-review-box="${b.id}">
              <div style="font-size:13px;font-weight:700;margin-bottom:8px;color:var(--gold);">Rate your decorator (${escapeHtml(b.decorator?.name || "Popp Partner")}):</div>
              <div class="stars-row" data-stars="${b.id}">
                ${[1, 2, 3, 4, 5].map((n) => `<button type="button" class="star-btn" data-star-val="${n}">★</button>`).join("")}
              </div>
              <div class="actions-row">
                <input class="input" style="max-width:320px;" placeholder="Share a quick review..." data-review-input="${b.id}" />
                <button class="btn btn-gold btn-sm" data-submit-review="${b.id}">Submit Rating</button>
              </div>
            </div>
          `
          : "";

      return `
        <div class="glass item-card animate-in" style="animation-delay:${Math.min(idx * 50, 200)}ms;" id="booking-${b.id}">
          <div class="item-top">
            <div>
              <span class="badge badge-coral">#POPP-${b.id}</span>
              <h3 style="margin:8px 0 4px;">${escapeHtml(b.package_title)}</h3>
              ${decHtml}
            </div>
            <div style="text-align:right;">
              <div class="price-tag">${formatInr(b.total_price_inr)}</div>
              <span style="font-size:11px;color:var(--text-muted);">incl. GST</span>
            </div>
          </div>

          ${renderTimeline(b.status)}

          <div class="meta-grid">
            <div><span class="lbl">Arrival Window</span>${escapeHtml(b.event_date)} &bull; ${escapeHtml(b.time_slot)}</div>
            <div><span class="lbl">Location</span>${escapeHtml(b.address)}, ${escapeHtml(b.city)}</div>
            <div><span class="lbl">Add-Ons</span>${escapeHtml(addonsText)}</div>
          </div>

          <div class="actions-row">
            <a class="btn btn-ghost btn-sm" href="/api/client/bookings/${b.id}/invoice" target="_blank">View Invoice</a>
            <a class="btn btn-ghost btn-sm" href="/api/client/bookings/${b.id}/invoice?download=1">Download HTML Invoice</a>
            <a class="btn btn-whatsapp btn-sm" href="${escapeHtml(b.whatsapp_links.client_share)}" target="_blank" rel="noopener">Share on WhatsApp</a>
          </div>
          ${ratingSection}
        </div>
      `;
    })
    .join("");

  const selectedRatings = {};
  list.querySelectorAll("[data-stars]").forEach((row) => {
    const bid = row.dataset.stars;
    selectedRatings[bid] = 5;
    row.querySelectorAll("[data-star-val]").forEach((star) => {
      if (Number(star.dataset.starVal) <= 5) star.classList.add("active");
      star.addEventListener("click", () => {
        const val = Number(star.dataset.starVal);
        selectedRatings[bid] = val;
        row.querySelectorAll("[data-star-val]").forEach((s) => {
          s.classList.toggle("active", Number(s.dataset.starVal) <= val);
        });
      });
    });
  });

  list.querySelectorAll("[data-submit-review]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const bid = btn.dataset.submitReview;
      const review = list.querySelector(`[data-review-input="${bid}"]`).value;
      try {
        const res = await api(`/api/client/bookings/${bid}/review`, {
          method: "POST",
          body: JSON.stringify({ rating: selectedRatings[bid] || 5, review }),
        });
        launchConfetti();
        showToast(`Thanks! Decorator rating updated to ★${res.decorator_new_avg_rating.toFixed(2)}`);
        loadClientBookings();
      } catch (err) {
        showToast(err.message);
      }
    });
  });
}

function renderClientProfile() {
  const u = state.user;
  document.getElementById("clientProfileDetails").innerHTML = `
    <p><strong>Name:</strong> ${escapeHtml(u.name)}</p>
    <p><strong>Email:</strong> ${escapeHtml(u.email)}</p>
    <p><strong>WhatsApp Phone:</strong> ${escapeHtml(u.phone)}</p>
    <p><strong>Default City:</strong> ${escapeHtml(u.city)}</p>
  `;
}

// ---------------------------------------------------------------------------
// EVENT DECORATOR PORTAL
// ---------------------------------------------------------------------------

async function switchDecoratorTab(tab) {
  document.getElementById("decoratorTasksTab").classList.toggle("hidden", tab !== "tasks");
  document.getElementById("decoratorPayoutsTab").classList.toggle("hidden", tab !== "payouts");
  document.getElementById("decoratorProfileTab").classList.toggle("hidden", tab !== "profile");

  if (tab === "tasks") await loadDecoratorTasks();
  if (tab === "payouts") await loadDecoratorPayouts();
  if (tab === "profile") renderDecoratorProfile();
}

document.getElementById("refreshDecoratorTasks").addEventListener("click", loadDecoratorTasks);

async function loadDecoratorTasks() {
  renderSkeletons("decoratorTasksList", 2);
  try {
    const data = await api("/api/decorator/tasks");
    state.decoratorTasks = data.tasks;
    if (data.decorator) state.user = data.decorator;

    const banner = document.getElementById("decoratorVerifyBanner");
    if (!state.user.is_verified) {
      banner.textContent = "Account status: Pending Verification / Suspended. Admin must verify your account before dispatching new tasks.";
      banner.classList.remove("hidden");
    } else {
      banner.classList.add("hidden");
    }

    renderDecoratorTasks();
  } catch (err) {
    renderErrorCard("decoratorTasksList", err.message, loadDecoratorTasks);
  }
}

function nextDecoratorAction(status) {
  if (status === "Assigned") return { next: "En Route", label: "Mark En Route" };
  if (status === "En Route") return { next: "In Progress", label: "Start Setup (In Progress)" };
  if (status === "In Progress") return { next: "Completed", label: "Complete Setup" };
  return null;
}

function renderDecoratorTasks() {
  const list = document.getElementById("decoratorTasksList");
  if (!state.decoratorTasks.length) {
    list.innerHTML = `
      <div class="glass item-card animate-in">
        <h3 style="margin-top:0;">No Dispatched Tasks Yet</h3>
        <p style="color:var(--text-muted);margin-bottom:0;">
          Your queue is currently empty. Pending and unassigned bookings remain hidden until the Popp Admin dispatches a job directly to you.
        </p>
      </div>
    `;
    return;
  }

  list.innerHTML = state.decoratorTasks
    .map((t, idx) => {
      const action = nextDecoratorAction(t.status);
      const addonsText = t.addons.length ? t.addons.map((a) => a.name).join(", ") : "None";
      const displayStatus = t.status === "In Progress" ? "Setup In Progress" : t.status;
      return `
        <div class="glass item-card animate-in" style="animation-delay:${Math.min(idx * 50, 200)}ms;">
          <div class="item-top">
            <div>
              <span class="badge badge-coral">#POPP-${t.id} &bull; ${escapeHtml(t.category)}</span>
              <h3 style="margin:8px 0 4px;">${escapeHtml(t.package_title)}</h3>
              <span class="badge ${t.status === "Completed" ? "badge-emerald" : "badge-gold"}">${escapeHtml(displayStatus)}</span>
            </div>
            <div style="text-align:right;">
              <div style="font-size:11px;color:var(--text-muted);">Guaranteed Payout</div>
              <div class="price-tag">${formatInr(t.decorator_payout_inr)}</div>
            </div>
          </div>

          <div class="meta-grid">
            <div><span class="lbl">Client</span>${escapeHtml(t.client_name)} (${escapeHtml(t.contact_phone)})</div>
            <div><span class="lbl">Schedule</span>${escapeHtml(t.event_date)} &bull; ${escapeHtml(t.time_slot)}</div>
            <div><span class="lbl">Address</span>${escapeHtml(t.address)}, ${escapeHtml(t.city)}</div>
            <div><span class="lbl">Add-Ons</span>${escapeHtml(addonsText)}</div>
          </div>

          <div style="font-size:13px;color:var(--text-muted);background:rgba(255,255,255,0.04);padding:10px 12px;border-radius:10px;">
            <strong style="color:#fff;">Setup Checklist:</strong> ${escapeHtml(t.package_description)}
          </div>

          <div class="actions-row">
            ${
              action
                ? `<button class="btn btn-primary btn-sm" data-task-id="${t.id}" data-next-status="${action.next}">${action.label}</button>`
                : `<span class="badge badge-emerald">Payout Status: ${escapeHtml(t.payout_status)}</span>`
            }
            <a class="btn btn-whatsapp btn-sm" href="${escapeHtml(t.whatsapp_links.decorator_status_update)}" target="_blank" rel="noopener">Send Update on WhatsApp</a>
          </div>
        </div>
      `;
    })
    .join("");

  list.querySelectorAll("[data-next-status]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        const res = await api(`/api/decorator/tasks/${btn.dataset.taskId}/status`, {
          method: "PATCH",
          body: JSON.stringify({ status: btn.dataset.nextStatus }),
        });
        if (res.task.status === "Completed") launchConfetti();
        showToast(`Status updated to ${res.task.status}. Live update email ${res.email_log.delivery_status}!`);
        await loadDecoratorTasks();
      } catch (err) {
        showToast(err.message);
      }
    });
  });
}

async function loadDecoratorPayouts() {
  renderSkeletons("decoratorPayoutList", 2);
  try {
    const data = await api("/api/decorator/payouts");
    state.decoratorPayouts = data;
    const s = data.summary;

    document.getElementById("decoratorPayoutKpis").innerHTML = `
      <div class="glass kpi-card"><div class="kpi-label">Total Earned</div><div class="kpi-value">${formatInr(s.total_earned_inr)}</div></div>
      <div class="glass kpi-card"><div class="kpi-label">Unpaid Pending</div><div class="kpi-value" style="color:var(--coral);">${formatInr(s.unpaid_inr)}</div></div>
      <div class="glass kpi-card"><div class="kpi-label">Paid Out</div><div class="kpi-value" style="color:var(--emerald);">${formatInr(s.paid_inr)}</div></div>
      <div class="glass kpi-card"><div class="kpi-label">Completed Jobs</div><div class="kpi-value">${s.completed_jobs_count}</div></div>
    `;

    const list = document.getElementById("decoratorPayoutList");
    if (!data.ledger.length) {
      list.innerHTML = `<div class="glass item-card">Completed tasks will appear here for payout tracking.</div>`;
      return;
    }

    list.innerHTML = data.ledger
      .map(
        (item) => `
        <div class="glass item-card animate-in">
          <div class="item-top">
            <div>
              <strong>#POPP-${item.id} &bull; ${escapeHtml(item.package_title)}</strong>
              <div style="font-size:12px;color:var(--text-muted);">${escapeHtml(item.event_date)} &bull; ${escapeHtml(item.city)}</div>
            </div>
            <div style="text-align:right;">
              <div class="price-tag">${formatInr(item.decorator_payout_inr)}</div>
              <span class="badge ${item.payout_status === "Paid" ? "badge-emerald" : "badge-gold"}">${escapeHtml(item.payout_status)}</span>
            </div>
          </div>
          ${
            item.payout_ref
              ? `<div style="font-size:12px;color:var(--text-muted);">Transaction Ref: <code>${escapeHtml(item.payout_ref)}</code> &bull; Paid at ${escapeHtml(item.paid_at)} UTC</div>`
              : `<div style="font-size:12px;color:var(--text-muted);">Awaiting Admin UPI/Bank settlement</div>`
          }
        </div>
      `
      )
      .join("");
  } catch (err) {
    renderErrorCard("decoratorPayoutList", err.message, loadDecoratorPayouts);
  }
}

function renderDecoratorProfile() {
  const u = state.user;
  document.getElementById("decoratorProfileDetails").innerHTML = `
    <p><strong>Partner Name:</strong> ${escapeHtml(u.name)}</p>
    <p><strong>Email:</strong> ${escapeHtml(u.email)}</p>
    <p><strong>Phone:</strong> ${escapeHtml(u.phone)}</p>
    <p><strong>City:</strong> ${escapeHtml(u.city)}</p>
    <p><strong>Rating:</strong> <span class="badge badge-gold">&#9733; ${Number(u.avg_rating).toFixed(2)}</span></p>
    <p><strong>Completed Setups:</strong> ${u.completed_jobs_count}</p>
    <p><strong>Verification:</strong> ${u.is_verified ? '<span class="badge badge-emerald">Verified Partner</span>' : '<span class="badge badge-coral">Unverified / Suspended</span>'}</p>
  `;
}

// ---------------------------------------------------------------------------
// ADMIN PORTAL
// ---------------------------------------------------------------------------

async function switchAdminTab(tab) {
  document.getElementById("adminDispatchTab").classList.toggle("hidden", tab !== "dispatch");
  document.getElementById("adminPayoutsTab").classList.toggle("hidden", tab !== "payouts");
  document.getElementById("adminCatalogTab").classList.toggle("hidden", tab !== "catalog");
  document.getElementById("adminLogsTab").classList.toggle("hidden", tab !== "logs");

  try {
    await loadAdminOverview();
  } catch (err) {
    showToast(err.message);
  }
  if (tab === "dispatch") await loadAdminDispatch();
  if (tab === "payouts") await loadAdminPayouts();
  if (tab === "catalog") await loadAdminCatalogAndTeam();
  if (tab === "logs") await loadAdminLogs();
}

async function loadAdminOverview() {
  const data = await api("/api/admin/overview");
  const k = data.kpis;
  document.getElementById("adminKpis").innerHTML = `
    <div class="glass kpi-card"><div class="kpi-label">Total Bookings</div><div class="kpi-value">${k.total_bookings}</div></div>
    <div class="glass kpi-card"><div class="kpi-label">Unassigned Queue</div><div class="kpi-value" style="color:var(--coral);">${k.unassigned_bookings}</div></div>
    <div class="glass kpi-card"><div class="kpi-label">Active Setups Today</div><div class="kpi-value">${k.active_setups_today}</div></div>
    <div class="glass kpi-card"><div class="kpi-label">Gross Revenue</div><div class="kpi-value" style="color:var(--emerald);">${formatInr(k.gross_revenue_inr)}</div></div>
    <div class="glass kpi-card"><div class="kpi-label">Pending Payouts (${k.pending_payouts_count})</div><div class="kpi-value">${formatInr(k.pending_payouts_inr)}</div></div>
  `;
}

document.getElementById("adminStatusFilter").addEventListener("change", loadAdminDispatch);
document.getElementById("refreshAdminBtn").addEventListener("click", () => switchAdminTab(state.activeTab || "dispatch"));

async function loadAdminDispatch() {
  renderSkeletons("adminBookingsList", 2);
  try {
    const status = document.getElementById("adminStatusFilter").value;
    const params = status !== "All" ? `?status=${encodeURIComponent(status)}` : "";
    const [bookingsRes, decRes] = await Promise.all([
      api(`/api/admin/bookings${params}`),
      api("/api/admin/decorators?verified_only=1"),
    ]);
    state.adminBookings = bookingsRes.bookings;
    state.adminDecoratorsByCity = { default: decRes.decorators };

    const cities = [...new Set(state.adminBookings.filter((b) => !b.is_dispatched).map((b) => b.city))];
    await Promise.all(
      cities.map(async (city) => {
        const res = await api(`/api/admin/decorators?verified_only=1&city=${encodeURIComponent(city)}`);
        state.adminDecoratorsByCity[city] = res.decorators;
      })
    );

    renderAdminBookings();
  } catch (err) {
    renderErrorCard("adminBookingsList", err.message, loadAdminDispatch);
  }
}

function renderAdminBookings() {
  const list = document.getElementById("adminBookingsList");
  if (!state.adminBookings.length) {
    list.innerHTML = `<div class="glass item-card">No bookings found for this filter.</div>`;
    return;
  }

  list.innerHTML = state.adminBookings
    .map((b, idx) => {
      const ranked = state.adminDecoratorsByCity[b.city] || state.adminDecoratorsByCity.default || [];
      const suggestedPayout = Math.round(Number(b.subtotal_inr) * 0.6);

      const dispatchForm =
        !b.is_dispatched && b.status === "Pending"
          ? `
          <div style="margin-top:12px;padding:14px;border-radius:14px;background:rgba(255,183,3,0.08);border:1px solid rgba(255,183,3,0.3);">
            <div style="font-size:12px;font-weight:700;color:var(--gold);margin-bottom:8px;">
              Assign Top-Rated Verified Decorator (${escapeHtml(b.city)})
            </div>
            <div class="grid-2">
              <div class="field" style="margin-bottom:0;">
                <label>Ranked Decorators (Highest Rating First)</label>
                <select data-assign-dec="${b.id}">
                  ${ranked
                    .map(
                      (d, i) => `
                    <option value="${d.id}">
                      ${i === 0 ? "★ Top Rated • " : ""}${escapeHtml(d.name)} (★${d.avg_rating.toFixed(1)} • ${d.completed_jobs_count} jobs • ${escapeHtml(d.city)})
                    </option>`
                    )
                    .join("")}
                </select>
              </div>
              <div class="field" style="margin-bottom:0;">
                <label>Decorator Payout Fee (INR)</label>
                <input type="number" class="input" data-assign-payout="${b.id}" value="${suggestedPayout}" min="100" />
              </div>
            </div>
            <div class="actions-row">
              <button class="btn btn-primary btn-sm" data-dispatch-btn="${b.id}">Assign &amp; Dispatch Task</button>
            </div>
          </div>
        `
          : `
          <div class="actions-row">
            ${
              b.decorator
                ? `<span class="badge badge-gold">Dispatched to ${escapeHtml(b.decorator.name)} (&#9733; ${b.decorator.avg_rating.toFixed(1)}) &bull; Payout ${formatInr(b.decorator_payout_inr)}</span>`
                : ""
            }
            <a class="btn btn-whatsapp btn-sm" href="${escapeHtml(b.whatsapp_links.admin_notify_client)}" target="_blank" rel="noopener">WhatsApp Client</a>
            ${
              b.decorator
                ? `<a class="btn btn-whatsapp btn-sm" href="${escapeHtml(b.whatsapp_links.admin_notify_decorator)}" target="_blank" rel="noopener">WhatsApp Decorator</a>`
                : ""
            }
          </div>
        `;

      return `
        <div class="glass item-card animate-in" style="animation-delay:${Math.min(idx * 45, 200)}ms;">
          <div class="item-top">
            <div>
              <span class="badge badge-coral">#POPP-${b.id}</span>
              <span class="badge ${b.status === "Pending" ? "badge-gold" : "badge-emerald"}">${escapeHtml(b.status)}</span>
              <h3 style="margin:8px 0 2px;">${escapeHtml(b.package_title)}</h3>
              <div style="font-size:13px;color:var(--text-muted);">Client: ${escapeHtml(b.client_name)} (${escapeHtml(b.contact_phone)})</div>
            </div>
            <div style="text-align:right;">
              <div class="price-tag">${formatInr(b.total_price_inr)}</div>
              <div style="font-size:12px;color:var(--text-muted);">${escapeHtml(b.event_date)} &bull; ${escapeHtml(b.time_slot)}</div>
            </div>
          </div>
          <div style="font-size:13px;color:var(--text-muted);">${escapeHtml(b.address)}, ${escapeHtml(b.city)}</div>
          ${dispatchForm}
        </div>
      `;
    })
    .join("");

  list.querySelectorAll("[data-dispatch-btn]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const bid = btn.dataset.dispatchBtn;
      const decoratorId = list.querySelector(`[data-assign-dec="${bid}"]`).value;
      const payoutInr = list.querySelector(`[data-assign-payout="${bid}"]`).value;
      try {
        await api(`/api/admin/bookings/${bid}/assign`, {
          method: "POST",
          body: JSON.stringify({
            decorator_id: Number(decoratorId),
            decorator_payout_inr: Number(payoutInr),
          }),
        });
        showToast(`Booking #POPP-${bid} dispatched! Client & Decorator emails triggered.`);
        await loadAdminOverview();
        await loadAdminDispatch();
      } catch (err) {
        showToast(err.message);
      }
    });
  });
}

async function loadAdminPayouts() {
  renderSkeletons("adminPayoutsList", 2);
  try {
    const data = await api("/api/admin/payouts");
    state.adminPayouts = data.payouts;
    const list = document.getElementById("adminPayoutsList");

    if (!state.adminPayouts.length) {
      list.innerHTML = `<div class="glass item-card">No completed setups awaiting payout yet.</div>`;
      return;
    }

    list.innerHTML = state.adminPayouts
      .map(
        (p) => `
        <div class="glass item-card animate-in">
          <div class="item-top">
            <div>
              <span class="badge badge-coral">#POPP-${p.id}</span>
              <span class="badge ${p.payout_status === "Paid" ? "badge-emerald" : "badge-gold"}">${escapeHtml(p.payout_status)}</span>
              <h3 style="margin:8px 0 4px;">${escapeHtml(p.decorator?.name || "Decorator")} — ${escapeHtml(p.package_title)}</h3>
              <div style="font-size:13px;color:var(--text-muted);">${escapeHtml(p.event_date)} &bull; ${escapeHtml(p.city)}</div>
            </div>
            <div class="price-tag">${formatInr(p.decorator_payout_inr)}</div>
          </div>

          ${
            p.payout_status === "Unpaid"
              ? `
              <div class="actions-row">
                <input class="input" style="max-width:280px;" placeholder="UPI / Bank Ref ID (e.g. UPI-99481234)" data-pay-ref="${p.id}" />
                <button class="btn btn-gold btn-sm" data-pay-btn="${p.id}">Pay Decorator</button>
              </div>
            `
              : `
              <div class="actions-row">
                <span style="font-size:13px;color:var(--text-muted);">Ref: <code>${escapeHtml(p.payout_ref)}</code> &bull; Paid ${escapeHtml(p.paid_at)} UTC</span>
                <a class="btn btn-whatsapp btn-sm" href="${escapeHtml(p.whatsapp_links.admin_payout_confirmation)}" target="_blank" rel="noopener">WhatsApp Payment Confirmation</a>
              </div>
            `
          }
        </div>
      `
      )
      .join("");

    list.querySelectorAll("[data-pay-btn]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const bid = btn.dataset.payBtn;
        const ref = list.querySelector(`[data-pay-ref="${bid}"]`).value.trim();
        if (!ref) {
          showToast("Please enter a UPI / Bank Transaction Reference ID.");
          return;
        }
        try {
          const res = await api(`/api/admin/payouts/${bid}/pay`, {
            method: "POST",
            body: JSON.stringify({ payout_ref: ref }),
          });
          showToast(`Payout marked Paid! Receipt email ${res.email_log.delivery_status}.`);
          await loadAdminOverview();
          await loadAdminPayouts();
        } catch (err) {
          showToast(err.message);
        }
      });
    });
  } catch (err) {
    renderErrorCard("adminPayoutsList", err.message, loadAdminPayouts);
  }
}

async function loadAdminCatalogAndTeam() {
  try {
    const [catRes, decRes] = await Promise.all([
      api("/api/admin/catalog"),
      api("/api/admin/decorators"),
    ]);
    state.adminCatalog = catRes;
    state.adminAllDecorators = decRes.decorators;

    document.getElementById("adminDecoratorsTable").innerHTML = `
      <table class="popp-table">
        <thead><tr><th>Decorator</th><th>City</th><th>Rating</th><th>Jobs</th><th>Status</th><th>Action</th></tr></thead>
        <tbody>
          ${state.adminAllDecorators
            .map(
              (d) => `
            <tr>
              <td><strong>${escapeHtml(d.name)}</strong><br><span style="color:var(--text-muted);font-size:11px;">${escapeHtml(d.email)}</span></td>
              <td>${escapeHtml(d.city)}</td>
              <td><span class="badge badge-gold">&#9733; ${d.avg_rating.toFixed(2)}</span></td>
              <td>${d.completed_jobs_count}</td>
              <td>${d.is_verified ? '<span class="badge badge-emerald">Verified</span>' : '<span class="badge badge-coral">Suspended</span>'}</td>
              <td><button class="btn btn-ghost btn-sm" data-toggle-dec="${d.id}">${d.is_verified ? "Suspend" : "Verify"}</button></td>
            </tr>
          `
            )
            .join("")}
        </tbody>
      </table>
    `;

    document.querySelectorAll("[data-toggle-dec]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await api(`/api/admin/decorators/${btn.dataset.toggleDec}/verify`, { method: "PATCH", body: "{}" });
        showToast("Decorator verification updated.");
        loadAdminCatalogAndTeam();
      });
    });

    document.getElementById("adminPackagesTable").innerHTML = `
      <table class="popp-table">
        <thead><tr><th>Package</th><th>Category / Tier</th><th>Price</th><th>Status</th><th>Action</th></tr></thead>
        <tbody>
          ${state.adminCatalog.packages
            .map(
              (p) => `
            <tr>
              <td><strong>${escapeHtml(p.title)}</strong></td>
              <td>${escapeHtml(p.category)} &bull; ${escapeHtml(p.budget_tier)}</td>
              <td>${formatInr(p.price_inr)}</td>
              <td>${p.is_available ? '<span class="badge badge-emerald">Active</span>' : '<span class="badge badge-muted">Hidden</span>'}</td>
              <td><button class="btn btn-ghost btn-sm" data-toggle-pkg="${p.id}" data-pkg-avail="${p.is_available ? 1 : 0}">${p.is_available ? "Disable" : "Enable"}</button></td>
            </tr>
          `
            )
            .join("")}
        </tbody>
      </table>
    `;

    document.querySelectorAll("[data-toggle-pkg]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const currentlyActive = btn.dataset.pkgAvail === "1";
        await api(`/api/admin/packages/${btn.dataset.togglePkg}`, {
          method: "PUT",
          body: JSON.stringify({ is_available: !currentlyActive }),
        });
        showToast("Package availability updated.");
        loadAdminCatalogAndTeam();
      });
    });

    document.getElementById("adminAddonsTable").innerHTML = `
      <table class="popp-table">
        <thead><tr><th>Add-On</th><th>Price</th><th>Status</th><th>Action</th></tr></thead>
        <tbody>
          ${state.adminCatalog.addons
            .map(
              (a) => `
            <tr>
              <td><strong>${escapeHtml(a.name)}</strong><br><span style="color:var(--text-muted);font-size:11px;">${escapeHtml(a.description)}</span></td>
              <td>${formatInr(a.price_inr)}</td>
              <td>${a.is_available ? '<span class="badge badge-emerald">Active</span>' : '<span class="badge badge-muted">Hidden</span>'}</td>
              <td><button class="btn btn-ghost btn-sm" data-toggle-addon="${a.id}" data-addon-avail="${a.is_available ? 1 : 0}">${a.is_available ? "Disable" : "Enable"}</button></td>
            </tr>
          `
            )
            .join("")}
        </tbody>
      </table>
    `;

    document.querySelectorAll("[data-toggle-addon]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const currentlyActive = btn.dataset.addonAvail === "1";
        await api(`/api/admin/addons/${btn.dataset.toggleAddon}`, {
          method: "PUT",
          body: JSON.stringify({ is_available: !currentlyActive }),
        });
        showToast("Add-on availability updated.");
        loadAdminCatalogAndTeam();
      });
    });
  } catch (err) {
    showToast(err.message);
  }
}

document.getElementById("adminAddPackageForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/api/admin/packages", {
      method: "POST",
      body: JSON.stringify({
        title: document.getElementById("newPkgTitle").value,
        category: document.getElementById("newPkgCategory").value,
        budget_tier: document.getElementById("newPkgTier").value,
        price_inr: Number(document.getElementById("newPkgPrice").value),
        setup_duration_mins: Number(document.getElementById("newPkgMins").value),
        image_url: document.getElementById("newPkgImg").value || undefined,
        description: document.getElementById("newPkgDesc").value,
      }),
    });
    e.target.reset();
    showToast("New package added to catalog!");
    loadAdminCatalogAndTeam();
  } catch (err) {
    showToast(err.message);
  }
});

document.getElementById("adminAddAddonForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/api/admin/addons", {
      method: "POST",
      body: JSON.stringify({
        name: document.getElementById("newAddonName").value,
        price_inr: Number(document.getElementById("newAddonPrice").value),
        description: document.getElementById("newAddonDesc").value,
      }),
    });
    e.target.reset();
    showToast("New add-on created!");
    loadAdminCatalogAndTeam();
  } catch (err) {
    showToast(err.message);
  }
});

document.getElementById("refreshLogsBtn").addEventListener("click", loadAdminLogs);

async function loadAdminLogs() {
  renderSkeletons("adminLogsList", 1);
  try {
    const data = await api("/api/admin/notifications");
    state.adminLogs = data.logs;
    const wrap = document.getElementById("adminLogsList");
    if (!state.adminLogs.length) {
      wrap.innerHTML = `<p style="color:var(--text-muted);margin:0;">No emails triggered yet. Create a booking, dispatch a decorator, or pay out a completed job to see logs here.</p>`;
      return;
    }

    wrap.innerHTML = `
      <table class="popp-table">
        <thead><tr><th>Sent At</th><th>Recipient</th><th>Type</th><th>Subject</th><th>Delivery</th><th>HTML</th></tr></thead>
        <tbody>
          ${state.adminLogs
            .map(
              (l) => `
            <tr>
              <td style="white-space:nowrap;">${escapeHtml(l.sent_at)}</td>
              <td>${escapeHtml(l.recipient_email)} <span class="badge badge-muted">${escapeHtml(l.recipient_role)}</span></td>
              <td><code>${escapeHtml(l.email_type)}</code></td>
              <td>${escapeHtml(l.subject)}</td>
              <td><span class="badge ${l.delivery_status === "sent" ? "badge-emerald" : "badge-gold"}">${escapeHtml(l.delivery_status)}</span></td>
              <td><button class="btn btn-ghost btn-sm" data-preview-log="${l.id}">Preview</button></td>
            </tr>
          `
            )
            .join("")}
        </tbody>
      </table>
    `;

    wrap.querySelectorAll("[data-preview-log]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const log = state.adminLogs.find((x) => Number(x.id) === Number(btn.dataset.previewLog));
        if (!log) return;
        document.getElementById("emailPreviewSubject").textContent = log.subject;
        document.getElementById("emailPreviewFrame").srcdoc = log.html_preview;
        document.getElementById("emailPreviewModal").classList.remove("hidden");
      });
    });
  } catch (err) {
    renderErrorCard("adminLogsList", err.message, loadAdminLogs);
  }
}

document.getElementById("closeEmailPreview").addEventListener("click", () => {
  document.getElementById("emailPreviewModal").classList.add("hidden");
});

// ---------------------------------------------------------------------------
// Bootstrap Session
// ---------------------------------------------------------------------------

(async function init() {
  try {
    const data = await api("/api/auth/me");
    if (data.user) {
      onAuthenticated(data.user);
    } else {
      renderShell();
    }
  } catch {
    renderShell();
  }
})();
