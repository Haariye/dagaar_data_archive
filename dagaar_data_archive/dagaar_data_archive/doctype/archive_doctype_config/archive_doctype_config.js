frappe.ui.form.on('Archive Doctype Config', {
    refresh: function(frm) {
        frm.add_custom_button(__('Auto-detect Child Tables'), function() {
            frappe.call({
                method: 'dagaar_data_archive.dagaar_data_archive.api.utils.autofill_child_tables',
                args: {config_name: frm.doc.name},
                callback: function(r) {
                    if (r.message) {
                        frm.reload_doc();
                        frappe.show_alert({message: __('Child tables detected.'), indicator: 'green'});
                    }
                }
            });
        });
    },
    doctype_name: function(frm) {
        if (frm.doc.doctype_name && !frm.doc.date_field) {
            // Guess date field
            const guesses = {
                'GL Entry': 'posting_date',
                'Sales Invoice': 'posting_date',
                'Purchase Invoice': 'posting_date',
                'Payment Entry': 'posting_date',
                'Journal Entry': 'posting_date',
                'Stock Ledger Entry': 'posting_date',
                'Sales Order': 'transaction_date',
                'Purchase Order': 'transaction_date',
                'Delivery Note': 'posting_date',
                'Purchase Receipt': 'posting_date'
            };
            const guess = guesses[frm.doc.doctype_name] || 'posting_date';
            frm.set_value('date_field', guess);
        }
    }
});
