frappe.ui.form.on('Archive Fiscal Year', {
    refresh: function(frm) {

        // ---------- Stuck-state recovery ----------
        if (frm.doc.status === 'Archiving' || frm.doc.status === 'Failed') {
            frm.dashboard.add_indicator(__('Stuck in "{0}" state', [frm.doc.status]), 'orange');

            frm.add_custom_button(__('Resume Archive'), function() {
                frappe.confirm(
                    __('Resume archiving of {0}?', [frm.doc.fiscal_year]),
                    function() {
                        frappe.call({
                            method: 'dagaar_data_archive.dagaar_data_archive.api.recovery.enqueue_resume_archive',
                            args: { archive_fiscal_year_name: frm.doc.name },
                            callback: function(r) {
                                if (r.message && r.message.success) {
                                    frappe.show_alert({ message: r.message.message, indicator: 'blue' }, 10);
                                    setTimeout(function() { frm.reload_doc(); }, 2000);
                                }
                            }
                        });
                    }
                );
            }, __('Recovery')).addClass('btn-primary');

            frm.add_custom_button(__('Force Rollback'), function() {
                frappe.prompt([{
                    fieldtype: 'Data', fieldname: 'confirm_text',
                    label: __('Type ROLLBACK to confirm'), reqd: 1,
                }], function(values) {
                    if (values.confirm_text !== 'ROLLBACK') {
                        frappe.msgprint(__('Cancelled.'));
                        return;
                    }
                    frappe.call({
                        method: 'dagaar_data_archive.dagaar_data_archive.api.recovery.enqueue_force_rollback',
                        args: { archive_fiscal_year_name: frm.doc.name },
                        callback: function(r) {
                            if (r.message && r.message.success) {
                                frappe.show_alert({ message: r.message.message, indicator: 'orange' }, 10);
                                setTimeout(function() { frappe.set_route('List', 'Archive Fiscal Year'); }, 3000);
                            }
                        }
                    });
                }, __('Force Rollback'), __('Rollback'));
            }, __('Recovery')).addClass('btn-danger');
        }

        // ---------- Archived-state actions ----------
        if (frm.doc.status === 'Archived') {

            // Health check
            frappe.call({
                method: 'dagaar_data_archive.dagaar_data_archive.api.maintenance.verify_archive',
                args: { archive_fiscal_year_name: frm.doc.name },
                callback: function(r) {
                    if (!r.message) return;
                    var m = r.message;
                    var color = m.healthy ? 'green' : 'orange';
                    var msg = __('Balance rows: {0}, Synthetic opening rows: {1}',
                                 [m.balance_rows, m.opening_rows_in_live_gl]);
                    frm.dashboard.add_indicator(msg, color);

                    if (!m.healthy && m.balance_rows > 0 && m.opening_rows_in_live_gl === 0) {
                        frm.set_intro(
                            __('Opening balance carry-forward is missing. Click "Recompute Balances" under Maintenance to fix.'),
                            'orange'
                        );
                    }
                }
            });

            frm.add_custom_button(__('Browse Archived Data'), function() {
                const doctypes = ['GL Entry', 'Sales Invoice', 'Purchase Invoice',
                                  'Payment Entry', 'Journal Entry', 'Stock Ledger Entry',
                                  'Sales Order', 'Purchase Order', 'Delivery Note', 'Purchase Receipt'];
                const d = new frappe.ui.Dialog({
                    title: __('Select Doctype to Browse'),
                    fields: [{
                        fieldname: 'doctype', label: __('Doctype'),
                        fieldtype: 'Select', options: doctypes.join('\n'), reqd: 1
                    }],
                    primary_action_label: __('Browse'),
                    primary_action: function(values) {
                        const dt_slug = values.doctype.toLowerCase().replace(/ /g, '-');
                        window.open('/archived-data/' + dt_slug +
                            '?fiscal_year=' + encodeURIComponent(frm.doc.fiscal_year) +
                            '&company=' + encodeURIComponent(frm.doc.company), '_blank');
                        d.hide();
                    }
                });
                d.show();
            }, __('Actions'));

            frm.add_custom_button(__('Restore Fiscal Year'), function() {
                frappe.confirm(
                    __('Restore {0}? Runs as background job. Synthetic opening rows will be removed automatically.',
                       [frm.doc.fiscal_year]),
                    function() {
                        frappe.call({
                            method: 'dagaar_data_archive.dagaar_data_archive.api.restore.start_restore',
                            args: { fiscal_year_name: frm.doc.name },
                            callback: function(r) {
                                if (r.message && r.message.success) {
                                    frappe.show_alert({ message: r.message.message, indicator: 'blue' }, 10);
                                    frm.reload_doc();
                                }
                            }
                        });
                    }
                );
            }, __('Actions')).addClass('btn-danger');

            // Single safe maintenance button - atomic remove + recompute + re-inject
            frm.add_custom_button(__('Recompute Balances'), function() {
                frappe.confirm(
                    __('Atomically rebuild Archive Account Balance and synthetic opening rows for {0}? This is safe to run multiple times.',
                       [frm.doc.fiscal_year]),
                    function() {
                        frappe.call({
                            method: 'dagaar_data_archive.dagaar_data_archive.api.maintenance.recompute_balances',
                            args: { archive_fiscal_year_name: frm.doc.name },
                            freeze: true, freeze_message: __('Recomputing...'),
                            callback: function(r) {
                                if (r.message && r.message.success) {
                                    frappe.msgprint({
                                        title: __('Done'),
                                        message: r.message.message,
                                        indicator: 'green'
                                    });
                                    frm.reload_doc();
                                }
                            }
                        });
                    }
                );
            }, __('Maintenance'));
        }

        // ---------- Records-by-doctype dashboard ----------
        if (frm.doc.records_by_doctype) {
            try {
                const data = JSON.parse(frm.doc.records_by_doctype);
                const rows = Object.keys(data).map(k =>
                    `<tr><td>${frappe.utils.escape_html(k)}</td><td class="text-right">${frappe.format(data[k], {fieldtype: 'Int'})}</td></tr>`
                ).join('');
                const html = `<table class="table table-sm table-bordered" style="max-width:500px;">
                    <thead><tr><th>Doctype</th><th class="text-right">Records</th></tr></thead>
                    <tbody>${rows}</tbody></table>`;
                frm.dashboard.add_section(html, __('Records by Doctype'));
            } catch (e) {}
        }
    }
});
