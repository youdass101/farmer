/*
 * Optional mixed-reason editor for index.html's existing bulk-harvest form.
 * Input: DOM hooks/template from waste_reason_editor.html and any bound hidden
 * waste_breakdown JSON returned after a server validation error.
 * Output: [{reason: code, quantity: whole number, notes: string}] serialized into
 * that hidden field; Nbulkharvest.clean() validates it, and save_bulk_harvest()
 * assigns it to actual wasted Tray records inside the harvest transaction.
 * main.js still owns the modal and normal form submission. This file makes no
 * requests and never decides which tray IDs are written on the server.
 */
document.querySelectorAll('[data-waste-editor]').forEach(editor => {
    const form = editor.closest('form');
    const input = form.querySelector('[name="waste_breakdown"]');
    const wasted = form.querySelector('[name="wasted_trays"]');
    const rows = editor.querySelector('[data-waste-rows]');
    const status = editor.querySelector('[data-waste-reconciliation]');

    // Serialize only explicit rows; the server validates codes, counts and notes.
    // Takes no arguments, reading the current editor DOM. Writes hidden JSON,
    // browser validation and the reconciliation status; returns nothing.
    function reconcile() {
        const allocations = Array.from(rows.children, row => ({
            reason: row.querySelector('[data-reason]').value,
            quantity: Number(row.querySelector('[data-quantity]').value),
            notes: row.querySelector('[data-notes]').value
        }));
        input.value = allocations.length ? JSON.stringify(allocations) : '';
        const total = allocations.reduce((sum, row) => sum + row.quantity, 0);
        const expected = Number(wasted.value || 0);
        const valid = !allocations.length || total === expected;
        wasted.setCustomValidity(valid ? '' : 'Reason quantities must equal the wasted tray count.');
        status.textContent = allocations.length ? `${total} of ${expected} wasted trays assigned.` : 'Single reason applies to all wasted trays.';
    }

    // Rebuild rejected input so users can correct quantities without retyping notes.
    // Takes an optional {reason, quantity, notes} allocation. Clones the template,
    // connects input/remove events, appends the row and refreshes reconciliation.
    function addRow(value = {}) {
        const row = editor.querySelector('template').content.firstElementChild.cloneNode(true);
        row.querySelector('[data-reason]').value = value.reason || 'unknown';
        row.querySelector('[data-quantity]').value = value.quantity || '';
        row.querySelector('[data-quantity]').required = true;
        row.querySelector('[data-notes]').value = value.notes || '';
        row.querySelector('[data-remove-reason]').addEventListener('click', () => { row.remove(); reconcile(); });
        row.addEventListener('input', reconcile);
        rows.append(row);
        reconcile();
    }
    // Hydrate bound server input before registering further edits. Never insert
    // notes as HTML; assigning control values preserves text safely.
    let initial = [];
    try { initial = JSON.parse(input.value || '[]'); } catch { status.textContent = 'Please re-enter the waste reason rows.'; }
    if (Array.isArray(initial)) initial.forEach(row => { if (row && typeof row === 'object') addRow(row); });
    if (rows.children.length) editor.open = true;
    editor.querySelector('[data-add-waste-reason]').addEventListener('click', () => {
        if (rows.children.length < 100) addRow();
    });
    wasted.addEventListener('input', reconcile);
    form.querySelector('[name="Trays"]').addEventListener('input', reconcile);
    // Reset optional allocations when opening a different batch; server errors stay intact until then.
    document.querySelectorAll('.harvestbulk').forEach(button => button.addEventListener('click', () => {
        rows.replaceChildren(); input.value = ''; editor.open = false;
        form.querySelector('[name="waste_reason"]').value = 'unknown';
        form.querySelector('[name="waste_notes"]').value = '';
        reconcile();
    }));
    reconcile();
});
