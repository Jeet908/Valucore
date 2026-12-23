// Sets up the results page's two rate sliders for each pair of rates and prints them, for the Python check.
const elements = {};
globalThis.document = {
    // A range input, as a browser treats it: a value outside its limits is moved to the nearest one.
    getElementById: (id) => (id.endsWith('-slider') ? (elements[id] ??= {
        min: '1', max: '6', set value(v) { this.v = Math.min(Math.max(Number(v), Number(this.min)), Number(this.max)); },
        get value() { return this.v; },
    }) : null),
};
const { initSensitivityHeatmap } = await import('../../src/portal/static/modules/charts.js');

const shown = JSON.parse(process.argv[2]).map(([rate, growth]) => {
    initSensitivityHeatmap({ company: {}, sensitivity: { center_wacc: rate, center_growth: growth } });
    const read = ({ min, max, value }) => ({ min, max, value });
    return { wacc: read(elements['wacc-slider']), growth: read(elements['growth-slider']) };
});
process.stdout.write(JSON.stringify(shown));
