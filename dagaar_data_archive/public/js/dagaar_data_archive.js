/**
 * Dagaar Data Archive - global JS.
 * Wires up real-time progress events and global helpers.
 */
frappe.provide('dagaar_data_archive');

dagaar_data_archive.bind_realtime = function() {
    if (!frappe.realtime) return;
    frappe.realtime.on('dagaar_archive_progress', function(data) {
        if (!data) return;
        var msg = (data.operation === 'restore' ? 'Restoring: ' : 'Archiving: ')
                + (data.doctype || '') + ' - batch '
                + (data.batch || '?') + ', moved '
                + (data.total_moved || 0) + ' so far';
        try {
            frappe.show_alert({ message: msg, indicator: 'blue' }, 3);
        } catch (e) {}
    });
};

$(document).ready(function() {
    try { dagaar_data_archive.bind_realtime(); } catch (e) {}
});
