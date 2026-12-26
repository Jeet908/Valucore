// Parvouch public verify page. The chosen file is hashed in the browser with
// Web Crypto; only its SHA-256 is sent. Results are written with textContent.

const MAX_FILE_BYTES = 200 * 1024 * 1024;
const SHA256 = /^[0-9a-f]{64}$/;
const RESULT_TEXT = {
    file: { title: "Genuine and unchanged", sub: "This exact file was issued by Parvouch (formerly ValuCore)." },
    certificate: {
        title: "Certificate recognised",
        sub: "Parvouch (formerly ValuCore) issued a report with this certificate ID. No file was checked: to confirm a copy is unchanged, drop the file itself above.",
    },
};
const NOTE_TEXT = {
    file: "This confirms what went into the model and that the file is unchanged. It is not an audit, and it does not certify the conclusion of value, which is the valuer’s own.",
    certificate: "This confirms the certificate exists, not that any particular copy is unchanged. It is not an audit, and it does not certify the conclusion of value, which is the valuer’s own.",
};
let currentCheck = 0; // only the latest check may change the page

const form = document.getElementById("verify-form");
const fileInput = document.getElementById("verify-file");
const idInput = document.getElementById("verify-id");
const drop = document.getElementById("drop");
const errorBox = document.getElementById("verify-error");
const result = document.getElementById("verify-result");
const card = document.getElementById("result-card");

function toHex(buffer) {
    return [...new Uint8Array(buffer)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

async function fingerprint(file) {
    if (file.size > MAX_FILE_BYTES) throw new Error("That file is larger than 200 MB, which no Parvouch report is.");
    if (!window.crypto?.subtle) throw new Error("This browser can’t work out a fingerprint here. Enter the certificate ID instead.");
    return toHex(await crypto.subtle.digest("SHA-256", await file.arrayBuffer()));
}

function showError(message) {
    errorBox.textContent = message;
    errorBox.hidden = !message;
}

function setBusy(busy) {
    drop.classList.toggle("is-busy", busy);
    form.setAttribute("aria-busy", String(busy));
    form.querySelectorAll("button, input").forEach((el) => { el.disabled = busy; });
}

function row(list, label, value, mono = false) {
    const dt = document.createElement("dt");
    dt.textContent = label;
    const dd = document.createElement("dd");
    dd.textContent = value;
    if (mono) dd.className = "mono";
    list.append(dt, dd);
}

function formatDate(iso) {
    if (!iso) return "Not recorded";
    return new Date(iso).toLocaleDateString("en-IN", { day: "numeric", month: "long", year: "numeric" });
}

function render(data, checked, fileName) {
    const rows = document.getElementById("result-rows");
    rows.replaceChildren();
    card.classList.toggle("is-match", Boolean(data.verified));
    card.classList.toggle("is-miss", !data.verified);
    if (data.verified) {
        const text = RESULT_TEXT[data.match] ?? RESULT_TEXT.certificate;
        document.getElementById("result-title").textContent = text.title;
        document.getElementById("result-sub").textContent = text.sub;
        document.getElementById("result-note").textContent = NOTE_TEXT[data.match] ?? NOTE_TEXT.certificate;
        card.classList.toggle("is-certificate", data.match !== "file");
        if (data.company) row(rows, "Company", data.company);
        if (data.file_kind) row(rows, "File", data.file_kind);
        row(rows, "Issued on", formatDate(data.issued_at));
        row(rows, "Accounting checks", data.checks_passed ? "Passed" : "Did not all pass");
        row(rows, "Certificate ID", data.certificate_id, true);
    } else {
        document.getElementById("result-title").textContent = "No match";
        document.getElementById("result-sub").textContent = fileName
            ? "Parvouch has no record of this exact file. If it was edited, even re-saved, its fingerprint changes. Ask for the original, or check the certificate ID from its annexure."
            : "Parvouch has no record of this certificate ID. Check it was copied in full.";
    }
    row(rows, fileName ? "Fingerprint of your file" : "ID checked", checked, true);
    result.hidden = false;
    card.classList.remove("is-shown");
    void card.offsetWidth; // replay the stamp
    card.classList.add("is-shown");
    card.querySelectorAll(".draw").forEach((path) => {
        path.style.setProperty("--len", String(Math.ceil(path.getTotalLength())));
    });
    card.querySelectorAll(".doodle").forEach((el) => el.classList.add("is-visible"));
    result.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

async function check(hash, fileName, token) {
    try {
        const response = await fetch("/api/v1/verify/report", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ sha256: hash }),
        });
        if (!response.ok) {
            const body = await response.json().catch(() => ({}));
            throw new Error(body.detail || "The check could not run. Try again in a minute.");
        }
        const data = await response.json();
        if (token === currentCheck) render(data, hash, fileName);
    } catch (problem) {
        if (token === currentCheck) showError(problem.message);
    } finally {
        if (token === currentCheck) setBusy(false);
    }
}

function startCheck() {
    currentCheck += 1;
    showError("");
    setBusy(true);
    return currentCheck;
}

async function checkFile(file) {
    if (!file) return;
    const token = startCheck();
    let hash;
    try {
        hash = await fingerprint(file);
    } catch (problem) {
        if (token === currentCheck) {
            showError(problem.message);
            setBusy(false);
        }
        return;
    }
    if (token === currentCheck) await check(hash, file.name, token);
}

fileInput.addEventListener("change", () => checkFile(fileInput.files[0]));

form.addEventListener("submit", (event) => {
    event.preventDefault();
    const value = idInput.value.trim().toLowerCase();
    if (!SHA256.test(value)) {
        showError("A certificate ID is 64 characters, using only 0–9 and a–f.");
        idInput.focus();
        return;
    }
    check(value, null, startCheck());
});

["dragenter", "dragover"].forEach((type) => drop.addEventListener(type, (event) => {
    event.preventDefault();
    drop.classList.add("is-over");
}));
["dragleave", "drop"].forEach((type) => drop.addEventListener(type, () => drop.classList.remove("is-over")));
drop.addEventListener("drop", (event) => {
    event.preventDefault();
    if (form.getAttribute("aria-busy") === "true") return;
    checkFile(event.dataTransfer?.files?.[0]);
});
