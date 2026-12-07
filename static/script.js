const authScreen = document.getElementById("authScreen");
const appShell = document.getElementById("appShell");
const authForm = document.getElementById("authForm");
const authError = document.getElementById("authError");
const toast = document.getElementById("toast");
let isRegisterMode = false;
let currentUser = null;
let toastTimer;

async function api(url, options = {}) {
    const response = await fetch(url, {
        credentials: "same-origin",
        ...options,
        headers: {
            "Content-Type": "application/json",
            ...(options.headers || {})
        }
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
        throw new Error(data.error || `Request failed (${response.status}).`);
    }
    return data;
}

function showToast(message, isError = false) {
    toast.textContent = message;
    toast.classList.toggle("error", isError);
    toast.classList.add("show");
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => toast.classList.remove("show"), 3600);
}

function setBusy(button, busy, busyText = "Working…") {
    if (busy) {
        button.dataset.originalText = button.innerHTML;
        button.innerHTML = `<span class="loading-spinner" aria-hidden="true"></span>${busyText}`;
        button.disabled = true;
    } else {
        button.innerHTML = button.dataset.originalText || button.innerHTML;
        button.disabled = false;
    }
}

function showAuth(message = "") {
    currentUser = null;
    appShell.hidden = true;
    authScreen.hidden = false;
    authError.textContent = message;
    document.getElementById("authEmail").value = "";
    document.getElementById("authPassword").value = "";
}

function showWorkspace(user) {
    currentUser = user;
    authScreen.hidden = true;
    appShell.hidden = false;
    const firstName = user.name.trim().split(/\s+/)[0] || "there";
    document.getElementById("userName").textContent = user.name;
    document.getElementById("userEmail").textContent = user.email;
    document.getElementById("welcomeName").textContent = firstName;
    document.getElementById("userAvatar").textContent = firstName[0].toUpperCase();
    document.getElementById("topbarAvatar").textContent = firstName[0].toUpperCase();
    const now = new Date();
    document.getElementById("todayLabel").textContent = new Intl.DateTimeFormat(undefined, {
        weekday: "short", month: "short", day: "numeric"
    }).format(now);
    document.getElementById("yearLabel").textContent = now.getFullYear();
    renderSection(location.hash.slice(1) || "dashboard");
    refreshWorkspace().catch(error => showToast(error.message, true));
}

function setAuthMode(register) {
    isRegisterMode = register;
    document.getElementById("authEyebrow").textContent = register ? "A GOOD PLACE TO START" : "WELCOME BACK";
    document.getElementById("authTitle").textContent = register ? "Let's grow together." : "Good to see you.";
    document.getElementById("authIntro").textContent = register
        ? "Create your private workspace and bring your next idea to life."
        : "Sign in to pick up where your business left off.";
    document.getElementById("authNameField").hidden = !register;
    document.getElementById("authName").required = register;
    document.getElementById("authPassword").autocomplete = register ? "new-password" : "current-password";
    document.getElementById("authSwitchText").textContent = register ? "Already have an account?" : "New to MarketMate?";
    document.getElementById("authSwitch").textContent = register ? "Sign in" : "Create an account";
    document.getElementById("authSubmit").innerHTML = register
        ? "Create account <span>→</span>"
        : "Sign in <span>→</span>";
    document.getElementById("authError").textContent = "";
}

async function refreshWorkspace() {
    const [analytics, activity] = await Promise.all([
        api("/api/analytics"),
        api("/api/activity")
    ]);
    document.getElementById("statCampaigns").textContent = analytics.campaigns_total;
    document.getElementById("statContent").textContent = analytics.content_total;
    const activityList = document.getElementById("activityList");
    if (activity.activities.length) {
        activityList.innerHTML = activity.activities.map(item => `
            <div class="activity-item">
                <span class="activity-mark">${item.type === "campaign" ? "↗" : "✳"}</span>
                <div><p title="${escapeHTML(item.label)}">${escapeHTML(item.label)}</p><time>${formatDateTime(item.created_at)}</time></div>
            </div>`).join("");
    } else {
        activityList.innerHTML = '<div class="empty-state">Your recent campaigns and AI content will show up here.</div>';
    }
    await Promise.all([loadBusiness(), loadCampaigns(), loadAnalytics()]);
}

function escapeHTML(value) {
    return String(value ?? "").replace(/[&<>"']/g, character => ({
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
    })[character]);
}

function formatDateTime(value) {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "Date unavailable";
    return new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(date);
}

function renderSection(sectionId) {
    const section = document.getElementById(sectionId) || document.getElementById("dashboard");
    document.querySelectorAll(".page-section").forEach(item => item.classList.toggle("active", item === section));
    document.querySelectorAll(".nav-link").forEach(link => {
        const selected = link.dataset.section === section.id;
        link.classList.toggle("active", selected);
        if (selected) link.setAttribute("aria-current", "page");
        else link.removeAttribute("aria-current");
    });
    const selectedLink = document.querySelector(`.nav-link[data-section="${section.id}"]`);
    document.getElementById("pageLabel").textContent = selectedLink
        ? selectedLink.querySelector("span").textContent
        : "Overview";
    document.getElementById("sidebar").classList.remove("open");
    document.getElementById("menuToggle").setAttribute("aria-expanded", "false");
    window.scrollTo({ top: 0, behavior: "smooth" });
}

async function loadBusiness() {
    const { business } = await api("/api/business");
    document.getElementById("businessName").value = business.name || "";
    document.getElementById("businessCategory").value = business.category || "";
    document.getElementById("businessProducts").value = business.products || "";
    document.getElementById("businessAudience").value = business.audience || "";
    document.getElementById("businessDescription").value = business.description || "";
    const filled = ["name", "category", "products", "audience", "description"]
        .filter(field => Boolean((business[field] || "").trim())).length;
    const percent = Math.round(filled / 5 * 100);
    document.getElementById("profilePercent").textContent = `${percent}%`;
    document.getElementById("profileProgress").style.width = `${percent}%`;
    document.getElementById("statProfile").textContent = business.name ? `${percent}%` : "Not set";
    document.getElementById("statProfileHint").textContent = business.name
        ? `${business.name} · profile completeness`
        : "Add details for tailored ideas";
}

async function loadCampaigns() {
    const { campaigns } = await api("/api/campaigns");
    const list = document.getElementById("campaignList");
    const counts = { planned: 0, active: 0, completed: 0 };
    campaigns.forEach(campaign => { counts[campaign.status] = (counts[campaign.status] || 0) + 1; });
    document.getElementById("campaignSummary").innerHTML = [
        ["planned", "Planned", "◷"],
        ["active", "In progress", "↗"],
        ["completed", "Completed", "✓"]
    ].map(([status, label, icon]) => `
        <div class="summary-chip"><span>${icon}</span><div><strong>${counts[status] || 0}</strong><small>${label}</small></div></div>
    `).join("");
    if (!campaigns.length) {
        list.innerHTML = '<div class="empty-state">Your campaigns will appear here once you create one.</div>';
        return;
    }
    list.innerHTML = campaigns.map(campaign => `
        <article class="campaign-row">
            <div class="campaign-name" title="${escapeHTML(campaign.name)}">${escapeHTML(campaign.name)}
                <small>${escapeHTML(campaign.description || campaign.target_audience || "No campaign details added")}</small>
            </div>
            <div class="campaign-dates">${escapeHTML(campaign.start_date)}<br>to ${escapeHTML(campaign.end_date)}</div>
            <span class="campaign-status status-${escapeHTML(campaign.status)}">${escapeHTML(campaign.status)}</span>
            <div class="campaign-controls">
                <select aria-label="Update status for ${escapeHTML(campaign.name)}" data-campaign-status="${escapeHTML(campaign.id)}">
                    ${["planned", "active", "completed"].map(status => `<option value="${status}" ${campaign.status === status ? "selected" : ""}>${status[0].toUpperCase()}${status.slice(1)}</option>`).join("")}
                </select>
                <button class="icon-button" type="button" aria-label="Delete ${escapeHTML(campaign.name)}" data-delete-campaign="${escapeHTML(campaign.id)}">×</button>
            </div>
        </article>`).join("");
}

async function loadAnalytics() {
    const data = await api("/api/analytics");
    const status = data.campaigns_by_status;
    document.getElementById("analyticsSummary").innerHTML = `
        <article class="analytics-card"><span>Campaigns created</span><strong>${data.campaigns_total}</strong><small>Across all statuses</small></article>
        <article class="analytics-card"><span>AI content created</span><strong>${data.content_total}</strong><small>Saved to your workspace</small></article>
        <article class="analytics-card"><span>Active campaigns</span><strong>${status.active}</strong><small>Marked in progress</small></article>`;

    const maxCount = Math.max(1, ...data.weekly_content.map(day => day.count));
    document.getElementById("weeklyChart").innerHTML = data.weekly_content.map(day => {
        const label = new Intl.DateTimeFormat(undefined, { weekday: "short" })
            .format(new Date(`${day.date}T12:00:00`));
        const height = Math.max(day.count ? 8 : 3, day.count / maxCount * 75);
        return `<div class="day-column" title="${day.count} item(s) on ${escapeHTML(day.date)}">
            <span class="day-count">${day.count || ""}</span><div class="day-bar-wrap"><span class="day-bar" style="height:${height}px"></span></div><span class="day-label">${escapeHTML(label)}</span>
        </div>`;
    }).join("");

    const statusLabels = [
        ["planned", "Planned", ""],
        ["active", "In progress", "bar-active"],
        ["completed", "Completed", "bar-completed"]
    ];
    document.getElementById("campaignChart").innerHTML = statusLabels.map(([key, label, barClass]) => {
        const count = status[key] || 0;
        const width = data.campaigns_total ? count / data.campaigns_total * 100 : 0;
        return `<div><div class="status-row-top"><span>${label}</span><strong>${count}</strong></div><div class="status-track"><span class="${barClass}" style="width:${width}%"></span></div></div>`;
    }).join("");

    document.getElementById("platformBreakdown").innerHTML = Object.entries(data.content_by_platform)
        .map(([platform, count]) => `<div class="platform-item"><span>${escapeHTML(platform)}</span><strong>${count}</strong></div>`)
        .join("");
}

authForm.addEventListener("submit", async event => {
    event.preventDefault();
    authError.textContent = "";
    const button = document.getElementById("authSubmit");
    const payload = {
        email: document.getElementById("authEmail").value.trim(),
        password: document.getElementById("authPassword").value
    };
    if (isRegisterMode) payload.name = document.getElementById("authName").value.trim();
    setBusy(button, true, isRegisterMode ? "Creating account…" : "Signing in…");
    try {
        const result = await api(isRegisterMode ? "/api/auth/register" : "/api/auth/login", {
            method: "POST",
            body: JSON.stringify(payload)
        });
        showWorkspace(result.user);
    } catch (error) {
        authError.textContent = error.message;
    } finally {
        setBusy(button, false);
    }
});

document.getElementById("authSwitch").addEventListener("click", () => setAuthMode(!isRegisterMode));
document.getElementById("logoutButton").addEventListener("click", async () => {
    try {
        await api("/api/auth/logout", { method: "POST", body: "{}" });
        showAuth();
        setAuthMode(false);
    } catch (error) {
        showToast(error.message, true);
    }
});

document.addEventListener("click", event => {
    const link = event.target.closest('a[href^="#"]');
    if (link && appShell.contains(link)) {
        event.preventDefault();
        const section = link.getAttribute("href").slice(1);
        if (location.hash !== `#${section}`) location.hash = section;
        else renderSection(section);
    }
});

window.addEventListener("hashchange", () => {
    if (!appShell.hidden) renderSection(location.hash.slice(1) || "dashboard");
});

document.getElementById("menuToggle").addEventListener("click", event => {
    const sidebar = document.getElementById("sidebar");
    const open = sidebar.classList.toggle("open");
    event.currentTarget.setAttribute("aria-expanded", String(open));
});

document.getElementById("businessForm").addEventListener("submit", async event => {
    event.preventDefault();
    const message = document.getElementById("businessMessage");
    message.textContent = "";
    const form = event.currentTarget;
    const button = form.querySelector('button[type="submit"]');
    const payload = Object.fromEntries(new FormData(form).entries());
    setBusy(button, true, "Saving…");
    try {
        await api("/api/business", { method: "PUT", body: JSON.stringify(payload) });
        message.textContent = "Your business profile has been saved.";
        await loadBusiness();
        showToast("Business profile saved.");
    } catch (error) {
        message.textContent = error.message;
        message.style.color = "#bc5264";
    } finally {
        setBusy(button, false);
    }
});

document.getElementById("generatorForm").addEventListener("submit", async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const button = document.getElementById("generateButton");
    const errorEl = document.getElementById("generatorError");
    errorEl.textContent = "";
    document.getElementById("resultActions").hidden = true;
    setBusy(button, true, "Asking Gemini…");
    try {
        const payload = Object.fromEntries(new FormData(form).entries());
        const result = await api("/api/ai/generate", { method: "POST", body: JSON.stringify(payload) });
        const output = document.getElementById("contentResult");
        output.innerHTML = "";
        const content = document.createElement("div");
        content.className = "generated-copy";
        content.textContent = result.content;
        output.append(content);
        document.getElementById("resultMeta").textContent = `${payload.platform} · ${payload.tone} tone`;
        document.getElementById("resultActions").hidden = false;
        await Promise.all([refreshWorkspace(), loadAnalytics()]);
    } catch (error) {
        errorEl.textContent = error.message;
    } finally {
        setBusy(button, false);
    }
});

document.getElementById("copyContent").addEventListener("click", async () => {
    const content = document.querySelector("#contentResult .generated-copy");
    if (!content) {
        showToast("There is no generated content to copy.", true);
        return;
    }
    try {
        await navigator.clipboard.writeText(content.textContent);
        showToast("Content copied to your clipboard.");
    } catch {
        showToast("Clipboard access was denied by your browser.", true);
    }
});

const campaignDialog = document.getElementById("campaignDialog");
function openCampaignDialog() {
    const form = document.getElementById("campaignForm");
    form.reset();
    document.getElementById("campaignError").textContent = "";
    const start = new Date();
    const end = new Date(start);
    end.setDate(end.getDate() + 7);
    form.elements.start_date.value = toLocalDateInput(start);
    form.elements.end_date.value = toLocalDateInput(end);
    if (typeof campaignDialog.showModal === "function") campaignDialog.showModal();
    else campaignDialog.setAttribute("open", "");
}
function toLocalDateInput(date) {
    const localDate = new Date(date.getTime() - date.getTimezoneOffset() * 60000);
    return localDate.toISOString().slice(0, 10);
}
document.getElementById("newCampaignButton").addEventListener("click", openCampaignDialog);
document.getElementById("closeCampaignDialog").addEventListener("click", () => campaignDialog.close());
document.getElementById("cancelCampaign").addEventListener("click", () => campaignDialog.close());
document.getElementById("campaignForm").addEventListener("submit", async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const button = form.querySelector('button[type="submit"]');
    const errorEl = document.getElementById("campaignError");
    errorEl.textContent = "";
    setBusy(button, true, "Creating…");
    try {
        const payload = Object.fromEntries(new FormData(form).entries());
        await api("/api/campaigns", { method: "POST", body: JSON.stringify(payload) });
        campaignDialog.close();
        await refreshWorkspace();
        showToast("Your campaign has been created.");
    } catch (error) {
        errorEl.textContent = error.message;
    } finally {
        setBusy(button, false);
    }
});

document.getElementById("campaignList").addEventListener("change", async event => {
    const select = event.target.closest("[data-campaign-status]");
    if (!select) return;
    try {
        await api(`/api/campaigns/${encodeURIComponent(select.dataset.campaignStatus)}`, {
            method: "PATCH",
            body: JSON.stringify({ status: select.value })
        });
        await refreshWorkspace();
        showToast("Campaign status updated.");
    } catch (error) {
        showToast(error.message, true);
        loadCampaigns().catch(loadError => showToast(loadError.message, true));
    }
});

document.getElementById("campaignList").addEventListener("click", async event => {
    const button = event.target.closest("[data-delete-campaign]");
    if (!button) return;
    const campaignName = button.closest(".campaign-row").querySelector(".campaign-name").childNodes[0].textContent.trim();
    if (!window.confirm(`Delete "${campaignName}"? This cannot be undone.`)) return;
    try {
        await api(`/api/campaigns/${encodeURIComponent(button.dataset.deleteCampaign)}`, { method: "DELETE" });
        await refreshWorkspace();
        showToast("Campaign deleted.");
    } catch (error) {
        showToast(error.message, true);
    }
});

async function runAiAction(button, endpoint, outputId, resultKey, busyText) {
    const output = document.getElementById(outputId);
    setBusy(button, true, busyText);
    try {
        const result = await api(endpoint, { method: "POST", body: "{}" });
        output.textContent = result[resultKey];
    } catch (error) {
        output.textContent = error.message;
        output.style.color = "#bc5264";
    } finally {
        setBusy(button, false);
    }
}

document.getElementById("insightsButton").addEventListener("click", event => {
    const button = event.currentTarget;
    const output = document.getElementById("insightsResult");
    output.style.color = "";
    runAiAction(button, "/api/ai/insights", "insightsResult", "insights", "Analyzing…");
});
document.getElementById("suggestionsButton").addEventListener("click", event => {
    const button = event.currentTarget;
    const output = document.getElementById("suggestionsResult");
    output.style.color = "";
    runAiAction(button, "/api/ai/suggestions", "suggestionsResult", "suggestions", "Finding ideas…");
});

async function initialize() {
    document.getElementById("yearLabel").textContent = new Date().getFullYear();
    try {
        const state = await api("/api/auth/session");
        if (state.authenticated && state.user) {
            showWorkspace(state.user);
        } else {
            showAuth();
            setAuthMode(false);
        }
    } catch (error) {
        showAuth(`Could not connect to MarketMate: ${error.message}`);
    }
}

initialize();
