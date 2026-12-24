/**
 * src/portal/static/modules/unit_question.js
 * Asks which unit the amounts of an uploaded file are in, when the file itself does not say.
 */

import { getCurrencySymbol } from './charts.js';

// The choices the site accepts (CHOICES in src/ingestion/units.py), and what one of each is worth.
const UNITS = [
    { value: 'full', name: 'Full amounts', worth: 1 },
    { value: 'thousands', name: 'Thousands', worth: 1e3 },
    { value: 'lakhs', name: 'Lakhs', worth: 1e5, indian: true },
    { value: 'millions', name: 'Millions', worth: 1e6 },
    { value: 'crores', name: 'Crores', worth: 1e7, indian: true },
    { value: 'billions', name: 'Billions', worth: 1e9 },
];

// The words people count in, largest first: in India, and elsewhere.
const INDIAN_WORDS = [['lakh crore', 1e12], ['crore', 1e7], ['lakh', 1e5], ['thousand', 1e3]];
const OTHER_WORDS = [['trillion', 1e12], ['billion', 1e9], ['million', 1e6], ['thousand', 1e3]];

const byId = (id) => document.getElementById(id);
const make = (tag, properties) => Object.assign(document.createElement(tag), properties);

function written(amount, currency, maximumFractionDigits) {
    return new Intl.NumberFormat(currency === 'INR' ? 'en-IN' : 'en', { maximumFractionDigits }).format(amount);
}

/** An amount in words, such as "\u20b915.6 crore" or "$156 million". */
function inWords(amount, currency) {
    const words = currency === 'INR' ? INDIAN_WORDS : OTHER_WORDS;
    const [word, worth] = words.find(([, least]) => amount >= least) ?? ['', 1];
    return `${getCurrencySymbol(currency)}${written(amount / worth, currency, 1)} ${word}`.trim();
}

function chosenUnit() {
    const radios = [...byId('unit-options').children].map((line) => line.children[0]);
    return radios.find((radio) => radio.checked)?.value;
}

/** One line for each unit, with what it would make of the company's sales. */
function showUnits(sales, currency) {
    const chosen = chosenUnit();
    const lines = UNITS.filter((unit) => currency === 'INR' || !unit.indian).map((unit) => {
        const line = make('label');
        line.append(
            make('input', { type: 'radio', name: 'unit', value: unit.value, required: true, checked: unit.value === chosen }),
            make('span', { textContent: unit.name }),
            make('span', { className: 'unit-sales', textContent: `Sales of ${inWords(sales * unit.worth, currency)}` }),
        );
        return line;
    });
    byId('unit-options').replaceChildren(...lines);
}

export function closeUnitQuestion() {
    const form = byId('unit-question');
    if (form) form.hidden = true;
}

/** Asks about this file. `onAnswer` gets the unit, and the currency too where the file names none. */
export function askForUnit(fileName, question, onAnswer) {
    const form = byId('unit-question');
    const currency = byId('unit-currency');
    const { latest_sales: sales, currency_named: currencyNamed } = question;
    const show = (code) => {
        byId('unit-question-reason').textContent = `"${fileName}" does not clearly say what unit its amounts are in. `
            + `Its latest sales figure is ${written(sales, code, 2)}.`;
        showUnits(sales, code);
    };
    byId('unit-currency-row').hidden = currencyNamed;
    currency.value = question.currency;
    byId('unit-options').replaceChildren();
    show(question.currency);

    currency.onchange = () => show(currency.value);
    byId('btn-unit-cancel').onclick = () => {
        closeUnitQuestion();
        byId('dropzone').focus();
    };
    form.onsubmit = (event) => {
        event.preventDefault();
        const unit = chosenUnit();
        return unit && onAnswer(currencyNamed ? { unit } : { unit, currency: currency.value });
    };
    form.hidden = false;
    byId('unit-question-title').focus();
}
