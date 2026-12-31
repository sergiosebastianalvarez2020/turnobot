// Add labels to simple tables for the mobile card layout.
document.querySelectorAll('.management-panel table').forEach((table) => {
    const head = table.tHead;
    if (!head || head.rows.length !== 1) return;
    const headers = Array.from(head.rows[0].cells);
    if (!headers.length || headers.some((cell) => cell.tagName !== 'TH' || cell.colSpan !== 1 || cell.rowSpan !== 1)) return;
    const rows = Array.from(table.tBodies).flatMap((body) => Array.from(body.rows));
    if (rows.some((row) => {
        const cells = Array.from(row.cells);
        return !(cells.length === 1 && cells[0].colSpan === headers.length) &&
            (cells.length !== headers.length || cells.some((cell) => cell.colSpan !== 1 || cell.rowSpan !== 1));
    })) return;
    table.setAttribute('role', 'table');
    head.setAttribute('role', 'rowgroup');
    headers.forEach((cell) => { cell.scope = 'col'; cell.setAttribute('role', 'columnheader'); });
    Array.from(table.tBodies).forEach((body) => body.setAttribute('role', 'rowgroup'));
    rows.forEach((row) => {
        row.setAttribute('role', 'row');
        Array.from(row.cells).forEach((cell, index) => {
            cell.setAttribute('role', 'cell');
            if (cell.colSpan === 1) cell.dataset.mobileLabel = headers[index].textContent.trim();
            else cell.classList.add('mobile-empty-cell');
        });
    });
    table.classList.add('mobile-cards');
});
