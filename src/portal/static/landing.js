// ValuCore landing page: scroll reveals, hand-drawn doodle strokes, sticky step story,
// counters and a light parallax. No dependencies; respects prefers-reduced-motion.

const REDUCED_MOTION = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const COUNTER_DURATION_MS = 1400;

document.documentElement.classList.add("js");

function measureStrokes() {
    document.querySelectorAll(".draw").forEach((path) => {
        const length = typeof path.getTotalLength === "function" ? Math.ceil(path.getTotalLength()) : 1000;
        path.style.setProperty("--len", String(length));
    });
}

function formatCount(value, el) {
    const decimals = Number(el.dataset.decimals || 0);
    const text = value.toLocaleString("en-US", { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
    return `${el.dataset.prefix || ""}${text}${el.dataset.suffix || ""}`;
}

function runCounter(el) {
    const target = Number(el.dataset.count);
    if (!Number.isFinite(target)) return;
    if (REDUCED_MOTION) {
        el.textContent = formatCount(target, el);
        return;
    }
    const start = performance.now();
    const tick = (now) => {
        const t = Math.min(1, (now - start) / COUNTER_DURATION_MS);
        const eased = 1 - Math.pow(1 - t, 3);
        el.textContent = formatCount(target * eased, el);
        if (t < 1) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
}

function observeReveals() {
    const targets = document.querySelectorAll(".reveal, .doodle, .doodle-arrow-wide, .feature, .sparkline, .model-card");
    const observer = new IntersectionObserver((entries) => {
        entries.forEach((entry) => {
            if (!entry.isIntersecting) return;
            entry.target.classList.add("is-visible");
            entry.target.querySelectorAll("[data-count]").forEach(runCounter);
            observer.unobserve(entry.target);
        });
    }, { threshold: 0.2, rootMargin: "0px 0px -8% 0px" });
    targets.forEach((el) => observer.observe(el));
}

function observeSteps() {
    const steps = [...document.querySelectorAll(".step")];
    const dots = [...document.querySelectorAll(".how-dots li")];
    const activate = (index) => {
        steps.forEach((s, i) => s.classList.toggle("active", i === index));
        dots.forEach((d, i) => d.classList.toggle("active", i <= index));
    };
    const observer = new IntersectionObserver((entries) => {
        entries.forEach((entry) => {
            if (entry.isIntersecting) activate(Number(entry.target.dataset.step));
        });
    }, { rootMargin: "-45% 0px -45% 0px" });
    steps.forEach((s) => observer.observe(s));
    activate(0);
}

function bindScroll() {
    const root = document.documentElement;
    const topbar = document.querySelector(".topbar");
    const card = document.querySelector(".model-card");
    let pending = false;
    const update = () => {
        pending = false;
        const max = root.scrollHeight - root.clientHeight;
        const y = window.scrollY;
        root.style.setProperty("--progress", max > 0 ? String(y / max) : "0");
        topbar?.classList.toggle("scrolled", y > 8);
        if (card && !REDUCED_MOTION) card.style.setProperty("--parallax", `${Math.min(y * -0.08, 0)}px`);
    };
    window.addEventListener("scroll", () => {
        if (!pending) {
            pending = true;
            requestAnimationFrame(update);
        }
    }, { passive: true });
    update();
}

measureStrokes();
observeReveals();
observeSteps();
bindScroll();
