frappe.ui.form.on('Archive Account Balance', {
    refresh: function(frm) {
        if (!frm.is_new()) {
            frm.set_df_property('fiscal_year', 'read_only', 1);
            frm.set_df_property('company', 'read_only', 1);
            frm.set_df_property('account', 'read_only', 1);
        }
    }
});
