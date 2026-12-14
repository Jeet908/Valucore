// ValuCore app: one view at a time (Value, Integrations, API, Plans).
// Sections keep their ids and wiring; this only decides which ones are shown.
// The view follows the URL hash, so /app#pricing and existing links still land.

const VIEW_BY_SECTION = Object.freeze({
    enterprise: "integrations",
    "developer-api": "api",
    pricing: "plans",
});
const DEFAULT_VIEW = "value";

function viewForHash(hash) {
    const id = (hash || "").replace(/^#/, "");
    return VIEW_BY_SECTION[id] || DEFAULT_VIEW;
}

function viewForElement(el) {
    for (const [id, view] of Object.entries(VIEW_BY_SECTION)) {
        const section = document.getElementById(id);
        if (section && section.contains(el)) return view;
    }
    return DEFAULT_VIEW;
}

function showView(view) {
    document.body.dataset.view = view;
    document.querySelectorAll("[data-view-link]").forEach((link) => {
        const active = link.dataset.viewLink === view;
        link.classList.toggle("is-active", active);
        if (active) link.setAttribute("aria-current", "page");
        else link.removeAttribute("aria-current");
    });
}

// Scripts that jump to a section (for example to Plans when a quota runs out)
// call scrollIntoView; open that section's view first so the jump lands.
function routeScrollsThroughViews() {
    const original = Element.prototype.scrollIntoView;
    Element.prototype.scrollIntoView = function routedScrollIntoView(...args) {
        const view = viewForElement(this);
        if (document.body.dataset.view !== view) showView(view);
        return original.apply(this, args);
    };
}

function trackResults() {
    const results = document.getElementById("results-dashboard");
    if (!results) return;
    const sync = () => document.body.classList.toggle("has-results", results.style.display !== "none");
    new MutationObserver(sync).observe(results, { attributes: true, attributeFilter: ["style", "hidden"] });
    sync();
}

function init() {
    showView(viewForHash(window.location.hash));
    window.addEventListener("hashchange", () => {
        showView(viewForHash(window.location.hash));
        if (viewForHash(window.location.hash) !== DEFAULT_VIEW) window.scrollTo({ top: 0 });
    });
    routeScrollsThroughViews();
    trackResults();
}

if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
else init();
