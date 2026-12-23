// Recalculates the results page's value table from saved figures and prints it, for the Python check.
import { readFileSync } from 'node:fs';

globalThis.document = { getElementById: () => null };
const { calculateSensitivityCell, initSensitivityHeatmap } = await import('../../src/portal/static/modules/charts.js');

const grids = JSON.parse(readFileSync(process.argv[2], 'utf8')).map((sensitivity) => {
    initSensitivityHeatmap({ company: {}, sensitivity });
    return sensitivity.row_values.map((w) => sensitivity.col_values.map((g) => {
        const cell = calculateSensitivityCell(w, g);
        return cell.invalid ? null : cell.price;
    }));
});
process.stdout.write(JSON.stringify(grids));
