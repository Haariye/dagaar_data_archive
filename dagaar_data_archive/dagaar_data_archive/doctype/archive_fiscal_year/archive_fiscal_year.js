frappe.ui.form.on('Archive Fiscal Year', {
    refresh: function(frm) {
        if (frm.doc.status === 'Archived') {
            frm.add_custom_button(__('Browse Archived Data'), function() {
                const doctypes = ['GL Entry', 'Sales Invoice', 'Purchase Invoice',
                                  'Payment Entry', 'Journal Entry', 'Stock Ledger Entry',
                                  'Sales Order', 'Purchase Order', 'Delivery Note', 'Purchase Receipt'];
                const d = new frappe.ui.Dialog({
                    title: __('Select Doctype to Browse'),
                    fields: [{
                        fieldname: 'doctype',
                        label: __('Doctype'),
                        fieldtype: 'Select',
                        options: doctypes.join('\n'),
                        reqd: 1
                    }],
                    primary_action_label: __('Browse'),
                    primary_action: function(values) {
                        const dt_slug = values.doctype.toLowerCase().replace(/ /g, '-');
                        window.open(`/archived-data/${dt_slug}?fiscal_year=${encodeURIComponent(frm.doc.fiscal_year)}&company=${encodeURIComponent(frm.doc.company)}`, '_blank');
                        d.hide();
                    }
                });
                d.show();
            }, __('Actions'));

            frm.add_custom_button(__('Restore Fiscal Year'), function() {
                frappe.confirm(
                    __('Restore fiscal year {0} for company {1}? All archived records will be moved back to live tables and the closing balances for this year will be removed.',
                       [frm.doc.fiscal_year, frm.doc.company]),
                    function() {
                        frappe.call({
                            method: 'dagaar_data_archive.dagaar_data_archive.api.restore.start_restore',
                            args: {fiscal_year_name: frm.doc.name},
                            freeze: true,
                            freeze_message: __('Restoring fiscal year {0}...', [frm.doc.fiscal_year]),
                            callback: function(r) {
                                if (r.message && r.message.success) {
                                    frappe.show_alert({message: __('Restore completed.'), indicator: 'green'});
                                    frm.reload_doc();
                                }
                            }
                        });
                    }
                );
            }, __('Actions')).addClass('btn-danger');
        }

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
