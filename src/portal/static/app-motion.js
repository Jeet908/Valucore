// ValuCore app: scroll progress, panel reveals and hand-drawn doodles.
// Purely decorative; no dependencies; respects prefers-reduced-motion.

const REDUCED = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const SVG_NS = "http://www.w3.org/2000/svg";

const DOODLES = {
    underline: { viewBox: "0 0 200 12", d: "M2 8 C40 2, 80 11, 120 5 S180 3, 198 7" },
    star: { viewBox: "0 0 50 50", d: "M25 3 L29 20 L46 25 L29 30 L25 47 L21 30 L4 25 L21 20 Z" },
    arrow: { viewBox: "0 0 100 60", d: "M4 8 C30 4, 62 14, 72 44 M60 36 L72 46 L80 32" },
    loop: { viewBox: "0 0 120 50", d: "M4 40 C20 6, 40 6, 44 26 C48 46, 70 44, 74 24 C78 4, 100 6, 116 30" },
    spark: { viewBox: "0 0 40 40", d: "M20 2 V14 M20 26 V38 M2 20 H14 M26 20 H38 M8 8 L14 14 M26 26 L32 32 M32 8 L26 14 M14 26 L8 32" },
};

function makeSvg(kind, className) {
    const spec = DOODLES[kind];
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("viewBox", spec.viewBox);
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("class", className);
    const path = document.createElementNS(SVG_NS, "path");
    path.setAttribute("d", spec.d);
    path.setAttribute("fill", "none");
    path.setAttribute("stroke", "currentColor");
    path.setAttribute("stroke-width", kind === "underline" ? "3" : "2.4");
    path.setAttribute("stroke-linecap", "round");
    path.setAttribute("stroke-linejoin", "round");
    svg.appendChild(path);
    return svg;
}

function measure(svg) {
    const path = svg.querySelector("path");
    const len = typeof path.getTotalLength === "function" ? Math.ceil(path.getTotalLength()) : 400;
    path.style.setProperty("--len", String(len));
}

function addFree(hostSelector, kind) {
    const host = document.querySelector(hostSelector);
    if (!host) return null;
    host.classList.add("doodle-host");
    const svg = makeSvg(kind, `doodle-free ${kind}`);
    host.appendChild(svg);
    measure(svg);
    return svg;
}

function decorate() {
    const targets = [];
    document.querySelectorAll("main section h2, #results-dashboard .dash-entity").forEach((heading) => {
        heading.classList.add("doodle-heading");
        const svg = makeSvg("underline", "doodle-underline");
        heading.appendChild(svg);
        measure(svg);
        targets.push(heading);
    });
    [
        addFree(".bento-hero-left", "star"),
        addFree(".bento-hero-left", "arrow"),
        addFree("#pricing", "loop"),
        addFree("#enterprise", "spark"),
        addFree("#developer-api", "spark"),
    ].forEach((svg) => svg && targets.push(svg));
    return targets;
}

function observe(elements) {
    if (REDUCED || !("IntersectionObserver" in window)) {
        elements.forEach((el) => el.classList.add("is-visible"));
        return;
    }
    const io = new IntersectionObserver((entries) => {
        entries.forEach((entry) => {
            if (!entry.isIntersecting) return;
            entry.target.classList.add("is-visible");
            io.unobserve(entry.target);
        });
    }, { threshold: 0.12, rootMargin: "0px 0px -6% 0px" });
    elements.forEach((el) => io.observe(el));
}

function bindProgress() {
    const bar = document.createElement("div");
    bar.className = "app-progress";
    bar.setAttribute("aria-hidden", "true");
    document.body.appendChild(bar);
    const root = document.documentElement;
    let pending = false;
    const update = () => {
        pending = false;
        const max = root.scrollHeight - root.clientHeight;
        root.style.setProperty("--app-progress", max > 0 ? String(window.scrollY / max) : "0");
    };
    window.addEventListener("scroll", () => {
        if (pending) return;
        pending = true;
        requestAnimationFrame(update);
    }, { passive: true });
    update();
}

function init() {
    const panels = [...document.querySelectorAll("main > section, main > .bento-panel, .viz-panel")];
    panels.forEach((el) => el.classList.add("app-reveal"));
    document.documentElement.classList.add("motion-ready");
    observe([...panels, ...decorate()]);
    bindProgress();
}

if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
} else {
    init();
}
