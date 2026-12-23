// Drags the results page's discount-rate slider and prints what the bar above the table then says, for the Python check.
const elements = {};
globalThis.document = {
    getElementById: (id) => (elements[id] ??= {
        min: '1', max: '18', style: {}, classList: { toggle() {} }, querySelectorAll: () => [],
    }),
};
const { initSensitivityHeatmap, onWaccSliderChange } = await import('../../src/portal/static/modules/charts.js');

const { sensitivity, rates } = JSON.parse(process.argv[2]);
initSensitivityHeatmap({ company: { currency: 'CHF' }, sensitivity });
const shown = rates.map((rate) => {
    onWaccSliderChange(rate);
    return ['prec-coords', 'prec-price', 'prec-ev', 'prec-upside'].map((id) => elements[id].textContent);
});
process.stdout.write(JSON.stringify(shown));
