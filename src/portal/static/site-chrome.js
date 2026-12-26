// Parvouch public pages: the small-screen menu, and a calculator answer that
// reacts to edits and follows you down the form. No dependencies. Without
// scripting the footer still carries every link.

const SVG_NS = "http://www.w3.org/2000/svg";
const MENU_LINES = ["M4 6 C9 5 15 7 20 6", "M4 12 C10 13 14 11 20 12", "M4 18 C9 17 15 19 20 18"];
const DESKTOP_QUERY = "(min-width: 961px)";

document.documentElement.classList.add("js");

function buildMenuIcon() {
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    MENU_LINES.forEach((line) => {
        const path = document.createElementNS(SVG_NS, "path");
        path.setAttribute("d", line);
        svg.appendChild(path);
    });
    return svg;
}

function addMenu() {
    const row = document.querySelector(".topbar-row");
    const nav = row?.querySelector("nav");
    if (!nav) return;
    nav.id = nav.id || "site-menu";

    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "menu-toggle";
    toggle.setAttribute("aria-controls", nav.id);
    toggle.appendChild(buildMenuIcon());
    row.appendChild(toggle);

    const setOpen = (open) => {
        nav.classList.toggle("is-open", open);
        toggle.setAttribute("aria-expanded", String(open));
        toggle.setAttribute("aria-label", open ? "Close menu" : "Open menu");
    };
    setOpen(false);

    toggle.addEventListener("click", () => {
        const opening = !nav.classList.contains("is-open");
        setOpen(opening);
        // The toggle sits after the links in the DOM, so send focus into the menu.
        if (opening) nav.querySelector("a")?.focus();
    });
    nav.addEventListener("click", (event) => {
        if (event.target.closest("a")) setOpen(false);
    });
    document.addEventListener("click", (event) => {
        if (!row.contains(event.target)) setOpen(false);
    });
    document.addEventListener("keydown", (event) => {
        if (event.key !== "Escape" || !nav.classList.contains("is-open")) return;
        setOpen(false);
        toggle.focus();
    });
    window.matchMedia(DESKTOP_QUERY).addEventListener("change", () => setOpen(false));
}

function buildFollower(panel) {
    panel.id = panel.id || "result";
    const follower = document.createElement("a");
    follower.className = "result-follow";
    follower.href = `#${panel.id}`;
    const label = document.createElement("span");
    label.textContent = panel.querySelector("h2")?.textContent ?? "Result";
    const value = document.createElement("strong");
    follower.append(label, value);
    document.body.appendChild(follower);
    return { follower, value };
}

function followResult() {
    const answer = document.getElementById("per-share");
    const panel = answer?.closest(".result");
    const form = document.getElementById("calc");
    if (!panel || !form) return;
    const { follower, value } = buildFollower(panel);

    const sync = () => { value.textContent = answer.textContent; };
    sync();
    new MutationObserver(() => {
        if (value.textContent === answer.textContent) return;
        sync();
        answer.classList.remove("is-stamped");
        void answer.offsetWidth; // restart the stamp
        answer.classList.add("is-stamped");
    }).observe(answer, { childList: true, characterData: true, subtree: true });

    if (!("IntersectionObserver" in window)) return;
    // Show it only while the form is on screen and the answer figure is not.
    const inView = new Map([[form, false], [answer, false]]);
    const observer = new IntersectionObserver((entries) => {
        entries.forEach((entry) => inView.set(entry.target, entry.isIntersecting));
        follower.classList.toggle("is-shown", inView.get(form) && !inView.get(answer));
    });
    inView.forEach((_, el) => observer.observe(el));
}

addMenu();
followResult();
