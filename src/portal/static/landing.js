// ValuCore landing: the hero "machine" (trial balance in, balanced valuation out),
// drawn doodle strokes, scroll reveals. No dependencies; respects prefers-reduced-motion.

const REDUCED_MOTION = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const BALANCE_START = 1234.5;
const BALANCE_MS = 1300;
const BALANCE_DELAY_MS = 2100;

document.documentElement.classList.add("js");

function measureStrokes(root = document) {
    root.querySelectorAll(".draw").forEach((path) => {
        const length = typeof path.getTotalLength === "function" ? Math.ceil(path.getTotalLength()) : 1000;
        path.style.setProperty("--len", String(length));
    });
}

function formatBalance(value) {
    return value.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

let balanceTimer = 0;
let balanceFrame = 0;

function runBalance(el) {
    clearTimeout(balanceTimer);
    cancelAnimationFrame(balanceFrame);
    el.textContent = formatBalance(BALANCE_START);
    balanceTimer = setTimeout(() => {
        const start = performance.now();
        const tick = (now) => {
            const t = Math.min(1, (now - start) / BALANCE_MS);
            el.textContent = formatBalance(BALANCE_START * Math.pow(1 - t, 3));
            if (t < 1) balanceFrame = requestAnimationFrame(tick);
        };
        balanceFrame = requestAnimationFrame(tick);
    }, BALANCE_DELAY_MS);
}

function playMachine() {
    const machine = document.querySelector(".machine");
    if (!machine) return;
    const balance = machine.querySelector("[data-balance]");
    const replay = machine.querySelector(".replay");
    const play = () => {
        machine.classList.remove("is-playing");
        void machine.offsetWidth; // restart the CSS sequence
        machine.classList.add("is-playing");
        if (balance) runBalance(balance);
    };
    if (REDUCED_MOTION) {
        machine.classList.add("is-done");
        return;
    }
    if (replay) {
        replay.hidden = false;
        replay.addEventListener("click", play);
    }
    play();
}

function observeReveals() {
    const targets = document.querySelectorAll(".reveal, .cta .doodle");
    const observer = new IntersectionObserver((entries) => {
        entries.forEach((entry) => {
            if (!entry.isIntersecting) return;
            entry.target.classList.add("is-visible");
            observer.unobserve(entry.target);
        });
    }, { threshold: 0.2, rootMargin: "0px 0px -8% 0px" });
    targets.forEach((el) => observer.observe(el));
}

function bindScroll() {
    const root = document.documentElement;
    const topbar = document.querySelector(".topbar");
    let pending = false;
    const update = () => {
        pending = false;
        const max = root.scrollHeight - root.clientHeight;
        const y = window.scrollY;
        root.style.setProperty("--progress", max > 0 ? String(y / max) : "0");
        topbar?.classList.toggle("scrolled", y > 8);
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
playMachine();
observeReveals();
bindScroll();
