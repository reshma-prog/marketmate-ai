const authScreen = document.getElementById("authScreen");
const appShell = document.getElementById("appShell");
const authForm = document.getElementById("authForm");
const authError = document.getElementById("authError");
const toast = document.getElementById("toast");
const csrfMeta = document.querySelector('meta[name="csrf-token"]');
const installAppButton = document.getElementById("installAppButton");
let isRegisterMode = false;
let currentUser = null;
let editingTransactionId = null;
let selectedReceiptFile = null;
let receiptPreviewUrl = null;
let toastTimer;
let deferredInstallPrompt = null;

async function api(url, options = {}) {
    const method = (options.method || "GET").toUpperCase();
    const headers = { ...(options.headers || {}) };
    if (method !== "GET") headers["X-CSRFToken"] = csrfMeta.content;
    if (options.body && !(options.body instanceof FormData) && !headers["Content-Type"]) {
        headers["Content-Type"] = "application/json";
    }
    const response = await fetch(url, { credentials: "same-origin", ...options, headers });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || `Request failed (${response.status}).`);
    if (data.csrf_token) csrfMeta.content = data.csrf_token;
    return data;
}

function escapeHTML(value) {
    return String(value ?? "").replace(/[&<>"']/g, character => ({
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
    })[character]);
}

function money(value) {
    return new Intl.NumberFormat(undefined, { style: "currency", currency: "INR" }).format(Number(value || 0));
}

function localISODate(value = new Date()) {
    const year = value.getFullYear();
    const month = String(value.getMonth() + 1).padStart(2, "0");
    const day = String(value.getDate()).padStart(2, "0");
    return `${year}-${month}-${day}`;
}

function localYearMonth(value = new Date()) {
    return localISODate(value).slice(0, 7);
}

function showToast(message, isError = false) {
    toast.textContent = message;
    toast.classList.toggle("error", isError);
    toast.classList.add("show");
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => toast.classList.remove("show"), 3400);
}

function setBusy(button, busy, busyText = "Working…") {
    if (busy) {
        button.dataset.originalText = button.innerHTML;
        button.innerHTML = `<span class="spinner" aria-hidden="true"></span>${busyText}`;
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
    document.getElementById("todayLabel").textContent = new Intl.DateTimeFormat(undefined, {
        weekday: "short", month: "short", day: "numeric", year: "numeric"
    }).format(new Date());
    renderSection(location.hash.slice(1) || "dashboard");
    refreshWorkspace().catch(error => showToast(error.message, true));
}

function setAuthMode(register) {
    isRegisterMode = register;
    document.getElementById("authEyebrow").textContent = register ? "A FRESH START" : "WELCOME BACK";
    document.getElementById("authTitle").textContent = register ? "Build better money habits." : "Your money, in focus.";
    document.getElementById("authIntro").textContent = register
        ? "Create your private account and take the first step."
        : "Sign in to see your personal financial picture.";
    document.getElementById("authNameField").hidden = !register;
    document.getElementById("authName").required = register;
    document.getElementById("authPassword").autocomplete = register ? "new-password" : "current-password";
    document.getElementById("authSwitchText").textContent = register ? "Already have an account?" : "New to SmartSpend?";
    document.getElementById("authSwitch").textContent = register ? "Sign in" : "Create an account";
    document.getElementById("authSubmit").innerHTML = register ? "Create account <span>→</span>" : "Sign in <span>→</span>";
    authError.textContent = "";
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
        ? selectedLink.textContent.trim().replace("ML", "").trim()
        : "Overview";
    document.getElementById("sidebar").classList.remove("open");
    document.getElementById("menuToggle").setAttribute("aria-expanded", "false");
}

async function refreshWorkspace() {
    await Promise.all([loadDashboard(), loadTransactions(), loadBudgets(), loadGoals(), loadInsights()]);
}

async function loadDashboard() {
    const data = await api("/api/dashboard");
    const month = data.summaries.month;
    document.getElementById("monthIncome").textContent = money(month.income);
    document.getElementById("monthExpenses").textContent = money(month.expenses);
    const savings = document.getElementById("monthSavings");
    savings.textContent = money(month.savings);
    savings.classList.toggle("negative", month.savings < 0);
    const balance = document.getElementById("recordedBalance");
    balance.textContent = money(data.summaries.all_time.savings);
    balance.classList.toggle("negative", data.summaries.all_time.savings < 0);
    document.getElementById("weekExpenses").textContent = money(data.summaries.week.expenses);
    document.getElementById("todayIncome").textContent = money(data.summaries.today.income);
    document.getElementById("todayExpenses").textContent = money(data.summaries.today.expenses);
    document.getElementById("weekIncome").textContent = money(data.summaries.week.income);
    renderDailyChart(data.daily);
    renderCategoryChart(data.categories);
    const recent = document.getElementById("recentTransactions");
    recent.innerHTML = data.recent.length ? data.recent.map(transactionRow).join("") :
        '<div class="empty-state compact">Your recent transactions will appear here.</div>';
    document.getElementById("loadDemoButton").hidden = data.recent.length !== 0;
}

function renderDailyChart(days) {
    const chart = document.getElementById("dailyChart");
    const highest = Math.max(1, ...days.map(day => day.expenses));
    chart.innerHTML = days.map(day => {
        const height = day.expenses ? Math.max(5, day.expenses / highest * 112) : 3;
        const label = new Intl.DateTimeFormat(undefined, { weekday: "short" })
            .format(new Date(`${day.date}T12:00:00`));
        return `<div class="chart-column" title="${escapeHTML(day.date)} · ${money(day.expenses)}">
            <span class="chart-value">${day.expenses ? escapeHTML(money(day.expenses)) : ""}</span>
            <div class="chart-track"><span style="height:${height}px"></span></div><small>${escapeHTML(label)}</small>
        </div>`;
    }).join("");
}

function renderCategoryChart(items) {
    const chart = document.getElementById("categoryChart");
    if (!items.length) {
        chart.innerHTML = '<div class="empty-state compact">Category spending appears after you add expenses.</div>';
        return;
    }
    const max = Math.max(...items.map(item => item.amount), 1);
    chart.innerHTML = items.slice(0, 6).map(item => `
        <div class="category-line"><div class="category-line-head"><span>${escapeHTML(item.category)}</span><strong>${money(item.amount)}</strong></div>
        <div class="category-track"><span style="width:${item.amount / max * 100}%"></span></div></div>`).join("");
}

function transactionRow(item) {
    const icon = item.type === "income" ? "↙" : "↗";
    const payment = item.payment_method ? ` · ${escapeHTML(item.payment_method)}` : "";
    return `<div class="transaction-item">
        <span class="transaction-icon ${item.type}">${icon}</span>
        <span class="transaction-description"><strong>${escapeHTML(item.description)}</strong><small>${escapeHTML(item.category)} · ${escapeHTML(item.date)}${payment}${item.merchant ? ` · ${escapeHTML(item.merchant)}` : ""}</small></span>
        <strong class="transaction-amount ${item.type}">${item.type === "income" ? "+" : "−"}${money(item.amount)}</strong>
    </div>`;
}

async function loadTransactions() {
    const { transactions } = await api("/api/transactions");
    const filter = document.getElementById("transactionFilter").value;
    const visible = transactions.filter(item => filter === "all" || item.type === filter);
    document.getElementById("transactionRows").innerHTML = visible.map(item => `
        <tr>
            <td data-label="Transaction"><span class="table-description">${item.receipt_url ? `<a class="receipt-thumb-link" href="${escapeHTML(item.receipt_url)}" target="_blank" rel="noopener" aria-label="View receipt for ${escapeHTML(item.description)}"><img class="receipt-thumb" src="${escapeHTML(item.receipt_url)}" alt=""></a>` : `<i class="${item.type}">${item.type === "income" ? "↙" : "↗"}</i>`}<span class="table-description-copy"><strong>${escapeHTML(item.description)}</strong><small>${[item.merchant, item.payment_method].filter(Boolean).map(escapeHTML).join(" · ") || escapeHTML(item.type)}</small></span></span></td>
            <td data-label="Category"><span class="category-chip">${escapeHTML(item.category)}</span></td>
            <td data-label="Date">${escapeHTML(item.date)}</td>
            <td class="table-amount ${item.type}" data-label="Amount">${item.type === "income" ? "+" : "−"}${money(item.amount)}</td>
            <td class="table-actions" data-label="Actions"><button type="button" class="icon-action" data-edit-transaction="${item.id}" aria-label="Edit ${escapeHTML(item.description)}">✎</button><button type="button" class="icon-action danger" data-delete-transaction="${item.id}" aria-label="Delete ${escapeHTML(item.description)}">×</button></td>
        </tr>`).join("");
    document.getElementById("transactionEmpty").hidden = visible.length > 0;
    document.getElementById("transactionRows").closest("table").hidden = visible.length === 0;
}

function openTransactionForm(item = null) {
    editingTransactionId = item ? item.id : null;
    const form = document.getElementById("transactionForm");
    form.reset();
    form.elements.date.value = item?.date || localISODate();
    form.elements.type.value = item?.type || "expense";
    form.elements.category.value = item?.category || "";
    form.elements.merchant.value = item?.merchant || "";
    form.elements.payment_method.value = item?.payment_method || "";
    if (item) {
        form.elements.amount.value = item.amount;
        form.elements.description.value = item.description;
    }
    document.getElementById("transactionFormTitle").textContent = item ? "Edit transaction" : "Add a transaction";
    document.getElementById("saveTransaction").textContent = item ? "Save changes" : "Save transaction";
    document.getElementById("transactionFeedback").textContent = "";
    document.getElementById("transactionEditor").hidden = false;
    document.getElementById("transactionEditor").scrollIntoView({ behavior: "smooth", block: "start" });
}

function updateReceiptPreview() {
    const preview = document.getElementById("receiptPreview");
    const image = document.getElementById("receiptPreviewImage");
    const pdf = document.getElementById("receiptPreviewPdf");
    if (receiptPreviewUrl) URL.revokeObjectURL(receiptPreviewUrl);
    receiptPreviewUrl = null;
    if (!selectedReceiptFile) {
        preview.hidden = true;
        image.hidden = true;
        pdf.hidden = true;
        image.removeAttribute("src");
        pdf.removeAttribute("src");
        return;
    }
    receiptPreviewUrl = URL.createObjectURL(selectedReceiptFile);
    document.getElementById("receiptFileName").textContent = selectedReceiptFile.name;
    document.getElementById("receiptScanStatus").textContent = "Ready to scan";
    document.getElementById("receiptError").textContent = "";
    document.getElementById("receiptReview").hidden = true;
    preview.hidden = false;
    if (selectedReceiptFile.type === "application/pdf" || /\.pdf$/i.test(selectedReceiptFile.name)) {
        pdf.src = receiptPreviewUrl;
        pdf.hidden = false;
        image.hidden = true;
    } else {
        image.src = receiptPreviewUrl;
        image.hidden = false;
        pdf.hidden = true;
    }
    document.getElementById("scanReceiptButton").disabled = false;
}

function clearReceiptSelection() {
    selectedReceiptFile = null;
    document.getElementById("receiptCameraInput").value = "";
    document.getElementById("receiptGalleryInput").value = "";
    updateReceiptPreview();
    document.getElementById("receiptReview").hidden = true;
}

function renderReceiptReview(receipt) {
    const details = [];
    if (receipt.merchant) details.push(`<span><small>Merchant</small><strong>${escapeHTML(receipt.merchant)}</strong></span>`);
    if (receipt.date) details.push(`<span><small>Date</small><strong>${escapeHTML(receipt.date)}</strong></span>`);
    if (receipt.category) details.push(`<span><small>Suggested category</small><strong>${escapeHTML(receipt.category)} (${Math.round((receipt.category_confidence || 0) * 100)}%)</strong></span>`);
    if (receipt.payment_method) details.push(`<span><small>Payment</small><strong>${escapeHTML(receipt.payment_method)}</strong></span>`);
    document.getElementById("receiptReviewDetails").innerHTML =
        details.join("") || '<span><small>Receipt</small><strong>Text extracted; review fields below.</strong></span>';
    const total = document.getElementById("receiptReviewTotal");
    total.textContent = receipt.amount_found ? `Total found: ${money(receipt.amount)}` : "Total not found";
    total.classList.toggle("missing", !receipt.amount_found);
    const components = [];
    if (receipt.subtotal !== null) components.push(`Subtotal ${money(receipt.subtotal)}`);
    if (receipt.tax !== null) components.push(`Tax ${money(receipt.tax)}`);
    if (receipt.discount !== null) components.push(`Discount −${money(receipt.discount)}`);
    if (receipt.calculation) components.push(receipt.calculation);
    const summary = document.getElementById("receiptReviewMessage");
    summary.classList.toggle("error", !receipt.amount_found);
    summary.textContent = receipt.amount_found
        ? (components.join(" · ") || "Total taken from the receipt’s final total line. Item prices were not added again.")
        : "No final price was detected. Enter the amount yourself; the receipt total is never guessed.";
    const list = document.getElementById("receiptLineItems");
    list.hidden = receipt.line_items.length === 0;
    list.innerHTML = receipt.line_items.map(item =>
        `<li><span>${escapeHTML(item.name)}</span><strong>${money(item.amount)}</strong></li>`
    ).join("");
    document.getElementById("receiptReview").hidden = false;
}

async function scanSelectedReceipt() {
    if (!selectedReceiptFile) return;
    const button = document.getElementById("scanReceiptButton");
    const status = document.getElementById("receiptScanStatus");
    const errorBox = document.getElementById("receiptError");
    errorBox.textContent = "";
    document.getElementById("receiptReview").hidden = true;
    setBusy(button, true, "Reading receipt…");
    status.textContent = "Extracting receipt text…";
    try {
        const body = new FormData();
        body.append("receipt", selectedReceiptFile, selectedReceiptFile.name);
        const result = await api("/api/receipts/scan", { method: "POST", body });
        const receipt = result.receipt;
        const form = document.getElementById("transactionForm");
        form.elements.type.value = "expense";
        form.elements.amount.value = receipt.amount ?? "";
        form.elements.date.value = receipt.date || localISODate();
        form.elements.description.value = receipt.description || receipt.merchant || "";
        form.elements.merchant.value = receipt.merchant || "";
        form.elements.payment_method.value = receipt.payment_method || "";
        form.elements.category.value = receipt.category || "";
        renderReceiptReview(receipt);
        status.textContent = receipt.amount_found ? "Review the extracted details before saving" : "Receipt has no readable total";
        document.getElementById("transactionFormTitle").textContent = "Confirm scanned expense";
        document.getElementById("saveTransaction").textContent = "Save expense";
        document.getElementById("transactionEditor").hidden = false;
        document.getElementById("transactionEditor").scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (error) {
        status.textContent = "Could not read the receipt automatically";
        errorBox.textContent = error.message;
    } finally {
        setBusy(button, false);
    }
}

async function loadBudgets() {
    const month = document.getElementById("budgetMonth").value || localYearMonth();
    document.getElementById("budgetMonthLabel").textContent = `Spending vs. plan · ${month}`;
    const data = await api(`/api/budgets?month=${encodeURIComponent(month)}`);
    const list = document.getElementById("budgetList");
    document.getElementById("budgetEmpty").hidden = data.budgets.length > 0;
    list.innerHTML = data.budgets.map(budget => {
        const percent = Math.min(100, budget.percent);
        const status = budget.alert === "exceeded" ? "over" : budget.alert === "approaching" ? "near" : "";
        return `<article class="budget-row">
            <div class="budget-row-head"><div><strong>${escapeHTML(budget.category)}</strong><small>${money(budget.spent)} of ${money(budget.amount)}</small></div>
            <span class="budget-status ${status}">${budget.alert === "exceeded" ? "Over limit" : budget.alert === "approaching" ? "Near limit" : `${Math.round(budget.percent)}%`}</span></div>
            <div class="budget-progress ${status}"><span style="width:${percent}%"></span></div>
            <div class="budget-row-foot"><small>${money(Math.max(0, budget.remaining))} remaining</small><button class="text-button delete-budget" data-delete-budget="${budget.id}" type="button">Remove</button></div>
        </article>`;
    }).join("");
    const suggestions = document.getElementById("budgetSuggestions");
    document.getElementById("suggestionsEmpty").hidden = data.suggestions.length > 0;
    suggestions.innerHTML = data.suggestions.map(item => `
        <button class="suggestion-chip" type="button" data-suggestion-category="${escapeHTML(item.category)}" data-suggestion-amount="${item.amount}">
            <span>${escapeHTML(item.category)} <small>· ${item.months_observed} month(s)</small></span><strong>${money(item.amount)} <i>↗</i></strong>
        </button>`).join("");
}

async function loadGoals() {
    const { goals } = await api("/api/goals");
    document.getElementById("goalEmpty").hidden = goals.length > 0;
    document.getElementById("goalList").innerHTML = goals.map(goal => `
        <article class="surface goal-card">
            <div class="goal-card-head"><span class="goal-icon">◎</span><button class="icon-action danger" type="button" data-delete-goal="${goal.id}" aria-label="Delete ${escapeHTML(goal.name)}">×</button></div>
            <h2>${escapeHTML(goal.name)}</h2><p>${money(goal.saved_amount)} saved of ${money(goal.target_amount)}</p>
            <div class="goal-progress"><span style="width:${Math.min(100, goal.progress)}%"></span></div>
            <div class="goal-card-foot"><strong>${goal.progress}%</strong><span>${goal.target_date ? `Target ${escapeHTML(goal.target_date)}` : "No target date"}</span><button class="text-button" type="button" data-update-goal="${goal.id}" data-saved="${goal.saved_amount}">Update saved</button></div>
        </article>`).join("");
}

async function loadInsights() {
    const data = await api("/api/insights");
    document.getElementById("insightDataNote").textContent =
        `Analyzed ${data.analyzed_transactions} of your expenses across ${data.months_with_data} month(s).`;
    const forecast = data.forecast;
    document.getElementById("forecastAmount").textContent = forecast.available ? money(forecast.amount) : "Not enough data";
    document.getElementById("forecastMonth").textContent = forecast.next_month;
    document.getElementById("forecastExplanation").textContent = forecast.explanation;
    const chart = document.getElementById("forecastChart");
    if (forecast.history.some(item => item.expenses > 0)) {
        const max = Math.max(1, ...forecast.history.map(item => item.expenses));
        chart.innerHTML = forecast.history.map(item => `
            <div class="forecast-bar-wrap" title="${escapeHTML(item.month)} · ${money(item.expenses)}">
                <span style="height:${item.expenses ? Math.max(4, item.expenses / max * 58) : 3}px"></span><small>${escapeHTML(item.month.slice(5))}</small>
            </div>`).join("");
    } else chart.innerHTML = "";
    document.getElementById("insightTips").innerHTML = data.tips.length ? data.tips.map(tip => `
        <article class="tip-item"><span class="tip-bullet">${tip.kind === "budget" ? "!" : "✦"}</span><div><strong>${escapeHTML(tip.title)}</strong><p>${escapeHTML(tip.detail)}</p></div></article>`).join("") :
        '<div class="empty-state compact">Add transactions to see personalized saving ideas.</div>';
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
            method: "POST", body: JSON.stringify(payload)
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
    const target = event.target;
    const link = target.closest('a[href^="#"]');
    if (link && appShell.contains(link)) {
        event.preventDefault();
        const section = link.getAttribute("href").slice(1);
        if (location.hash !== `#${section}`) location.hash = section;
        else renderSection(section);
    }
    if (target.closest("[data-open-transaction]")) openTransactionForm();
});
window.addEventListener("hashchange", () => {
    if (!appShell.hidden) renderSection(location.hash.slice(1) || "dashboard");
});
document.getElementById("menuToggle").addEventListener("click", event => {
    const open = document.getElementById("sidebar").classList.toggle("open");
    event.currentTarget.setAttribute("aria-expanded", String(open));
});

document.getElementById("transactionForm").addEventListener("submit", async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const isEditing = editingTransactionId !== null;
    const payload = new FormData(form);
    if (selectedReceiptFile) payload.append("receipt", selectedReceiptFile, selectedReceiptFile.name);
    const feedback = document.getElementById("transactionFeedback");
    feedback.textContent = "";
    const button = document.getElementById("saveTransaction");
    setBusy(button, true, "Saving…");
    try {
        await api(editingTransactionId ? `/api/transactions/${editingTransactionId}` : "/api/transactions", {
            method: editingTransactionId ? "PUT" : "POST", body: payload
        });
        document.getElementById("transactionEditor").hidden = true;
        if (selectedReceiptFile) clearReceiptSelection();
        await Promise.all([loadTransactions(), loadDashboard(), loadInsights(), loadBudgets()]);
        showToast(isEditing ? "Transaction updated." : "Transaction saved.");
        editingTransactionId = null;
    } catch (error) {
        feedback.textContent = error.message;
        feedback.classList.add("error");
    } finally {
        setBusy(button, false);
    }
});

document.getElementById("cancelTransaction").addEventListener("click", () => {
    document.getElementById("transactionEditor").hidden = true;
    editingTransactionId = null;
});
document.getElementById("cancelEdit").addEventListener("click", () => {
    document.getElementById("transactionEditor").hidden = true;
    editingTransactionId = null;
});
document.getElementById("transactionFilter").addEventListener("change", () => loadTransactions().catch(error => showToast(error.message, true)));

function handleReceiptSelection(event) {
    const file = event.target.files && event.target.files[0];
    if (!file) return;
    const extension = file.name.split(".").pop().toLowerCase();
    if (!["jpg", "jpeg", "png", "webp", "pdf"].includes(extension)) {
        event.target.value = "";
        document.getElementById("receiptError").textContent = "Choose a JPG, JPEG, PNG, WEBP, or PDF receipt.";
        return;
    }
    if (file.size > 8 * 1024 * 1024) {
        event.target.value = "";
        document.getElementById("receiptError").textContent = "Receipt files must be 8 MB or smaller.";
        return;
    }
    selectedReceiptFile = file;
    updateReceiptPreview();
}
document.getElementById("receiptCameraInput").addEventListener("change", handleReceiptSelection);
document.getElementById("receiptGalleryInput").addEventListener("change", handleReceiptSelection);
document.getElementById("scanReceiptButton").addEventListener("click", scanSelectedReceipt);
document.getElementById("removeReceiptButton").addEventListener("click", clearReceiptSelection);
document.getElementById("manualReceiptButton").addEventListener("click", () => {
    const form = document.getElementById("transactionForm");
    form.reset();
    form.elements.type.value = "expense";
    form.elements.date.value = localISODate();
    document.getElementById("transactionFormTitle").textContent = "Add expense with receipt";
    document.getElementById("saveTransaction").textContent = "Save expense";
    document.getElementById("transactionEditor").hidden = false;
    document.getElementById("transactionEditor").scrollIntoView({ behavior: "smooth", block: "start" });
});

document.getElementById("suggestCategory").addEventListener("click", async event => {
    const description = document.getElementById("transactionDescription").value.trim();
    const feedback = document.getElementById("transactionFeedback");
    try {
        const result = await api("/api/ai/categorize", { method: "POST", body: JSON.stringify({ description }) });
        document.getElementById("transactionCategory").value = result.category;
        feedback.classList.remove("error");
        feedback.textContent = `Suggested ${result.category} · model confidence ${Math.round(result.confidence * 100)}%. Review before saving.`;
    } catch (error) {
        feedback.classList.add("error");
        feedback.textContent = error.message;
    }
});

document.getElementById("transactionRows").addEventListener("click", async event => {
    const editButton = event.target.closest("[data-edit-transaction]");
    const deleteButton = event.target.closest("[data-delete-transaction]");
    try {
        if (editButton) {
            const { transactions } = await api("/api/transactions");
            const item = transactions.find(row => row.id === Number(editButton.dataset.editTransaction));
            if (item) openTransactionForm(item);
        } else if (deleteButton && window.confirm("Delete this transaction? This cannot be undone.")) {
            await api(`/api/transactions/${deleteButton.dataset.deleteTransaction}`, { method: "DELETE" });
            await Promise.all([loadTransactions(), loadDashboard(), loadInsights(), loadBudgets()]);
            showToast("Transaction deleted.");
        }
    } catch (error) {
        showToast(error.message, true);
    }
});

document.getElementById("budgetForm").addEventListener("submit", async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const payload = Object.fromEntries(new FormData(form).entries());
    payload.amount = Number(payload.amount);
    const feedback = document.getElementById("budgetFeedback");
    try {
        await api("/api/budgets", { method: "POST", body: JSON.stringify(payload) });
        feedback.textContent = "Budget saved for the selected month.";
        feedback.classList.remove("error");
        await loadBudgets();
        showToast("Budget saved.");
    } catch (error) {
        feedback.textContent = error.message;
        feedback.classList.add("error");
    }
});
document.getElementById("budgetMonth").addEventListener("change", () => loadBudgets().catch(error => showToast(error.message, true)));
document.getElementById("budgetList").addEventListener("click", async event => {
    const button = event.target.closest("[data-delete-budget]");
    if (!button) return;
    try {
        await api(`/api/budgets/${button.dataset.deleteBudget}`, { method: "DELETE" });
        await loadBudgets();
        showToast("Budget removed.");
    } catch (error) {
        showToast(error.message, true);
    }
});
document.getElementById("budgetSuggestions").addEventListener("click", event => {
    const button = event.target.closest("[data-suggestion-category]");
    if (!button) return;
    document.getElementById("budgetCategory").value = button.dataset.suggestionCategory;
    document.querySelector('#budgetForm [name="amount"]').value = button.dataset.suggestionAmount;
    document.getElementById("budgetForm").scrollIntoView({ behavior: "smooth", block: "center" });
});

document.getElementById("goalForm").addEventListener("submit", async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const payload = Object.fromEntries(new FormData(form).entries());
    payload.target_amount = Number(payload.target_amount);
    payload.saved_amount = Number(payload.saved_amount || 0);
    try {
        await api("/api/goals", { method: "POST", body: JSON.stringify(payload) });
        form.reset();
        form.elements.saved_amount.value = "0";
        await loadGoals();
        showToast("Savings goal created.");
    } catch (error) {
        document.getElementById("goalFeedback").textContent = error.message;
        document.getElementById("goalFeedback").classList.add("error");
    }
});
document.getElementById("goalList").addEventListener("click", async event => {
    const updateButton = event.target.closest("[data-update-goal]");
    const deleteButton = event.target.closest("[data-delete-goal]");
    try {
        if (updateButton) {
            const current = Number(updateButton.dataset.saved);
            const entered = window.prompt("Enter your updated total saved amount (₹):", String(current));
            if (entered === null) return;
            const saved = Number(entered);
            if (!Number.isFinite(saved) || saved < 0) throw new Error("Enter a valid non-negative amount.");
            await api(`/api/goals/${updateButton.dataset.updateGoal}`, {
                method: "PATCH", body: JSON.stringify({ saved_amount: saved })
            });
            await loadGoals();
            showToast("Savings progress updated.");
        } else if (deleteButton && window.confirm("Delete this savings goal?")) {
            await api(`/api/goals/${deleteButton.dataset.deleteGoal}`, { method: "DELETE" });
            await loadGoals();
            showToast("Savings goal deleted.");
        }
    } catch (error) {
        showToast(error.message, true);
    }
});

document.getElementById("refreshInsights").addEventListener("click", () => {
    loadInsights().then(() => showToast("Your insights are up to date.")).catch(error => showToast(error.message, true));
});
document.getElementById("loadDemoButton").addEventListener("click", async event => {
    const button = event.currentTarget;
    try {
        await api("/api/demo", { method: "POST", body: "{}" });
        await refreshWorkspace();
        showToast("Sample transactions loaded. They are demonstration data and can be edited or deleted.");
    } catch (error) {
        showToast(error.message, true);
    }
});

window.addEventListener("beforeinstallprompt", event => {
    event.preventDefault();
    deferredInstallPrompt = event;
    installAppButton.hidden = false;
    document.body.classList.add("install-available");
});
installAppButton.addEventListener("click", async () => {
    if (!deferredInstallPrompt) return;
    deferredInstallPrompt.prompt();
    const choice = await deferredInstallPrompt.userChoice;
    deferredInstallPrompt = null;
    if (choice.outcome === "accepted") {
        installAppButton.hidden = true;
        document.body.classList.remove("install-available");
    }
});
window.addEventListener("appinstalled", () => {
    installAppButton.hidden = true;
    document.body.classList.remove("install-available");
    deferredInstallPrompt = null;
});

if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/service-worker.js").catch(error => {
        console.error("SmartSpend offline support could not be registered.", error);
    });
}

document.getElementById("budgetMonth").value = localYearMonth();
document.getElementById("transactionDate").value = localISODate();

api("/api/auth/session").then(result => {
    if (result.authenticated) showWorkspace(result.user);
    else {
        authScreen.hidden = false;
        appShell.hidden = true;
    }
}).catch(error => {
    authScreen.hidden = false;
    appShell.hidden = true;
    authError.textContent = error.message;
});
