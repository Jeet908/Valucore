// ValuCore doodles for every page except the home page (which runs landing.js):
// measure each hand-drawn stroke, draw it in when it scrolls into view, and
// mark the top bar once the page has scrolled. No dependencies. Without
// scripting the strokes simply show; reduced motion is handled in CSS.

document.documentElement.classList.add("js");

function measureStrokes(root = document) {
    root.querySelectorAll(".draw").forEach((path) => {
        const length = typeof path.getTotalLength === "function" ? Math.ceil(path.getTotalLength()) : 1000;
        path.style.setProperty("--len", String(length));
    });
}

function revealOnView() {
    const targets = document.querySelectorAll(".reveal, .doodle, .doodle-signoff, .marked, .circled");
    if (!("IntersectionObserver" in window)) {
        targets.forEach((el) => el.classList.add("is-visible"));
        return;
    }
    const observer = new IntersectionObserver((entries) => {
        entries.forEach((entry) => {
            if (!entry.isIntersecting) return;
            entry.target.classList.add("is-visible");
            observer.unobserve(entry.target);
        });
    }, { threshold: 0.15, rootMargin: "0px 0px -6% 0px" });
    targets.forEach((el) => observer.observe(el));
}

function markScrolledTopbar() {
    const topbar = document.querySelector(".topbar");
    if (!topbar) return;
    let pending = false;
    const update = () => {
        pending = false;
        topbar.classList.toggle("scrolled", window.scrollY > 8);
    };
    window.addEventListener("scroll", () => {
        if (pending) return;
        pending = true;
        requestAnimationFrame(update);
    }, { passive: true });
    update();
}

function init() {
    measureStrokes();
    revealOnView();
    markScrolledTopbar();
}

if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
else init();
