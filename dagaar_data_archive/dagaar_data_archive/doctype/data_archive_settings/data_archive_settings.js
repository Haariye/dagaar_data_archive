frappe.ui.form.on('Data Archive Settings', {
    refresh: function(frm) {
        frm.disable_save();

        // Quick links
        frm.set_df_property('quick_links_html', 'options', `
            <div class="dagaar-quick-links">
                <a class="btn btn-default btn-sm" href="/app/archive-fiscal-year">
                    <i class="fa fa-calendar"></i> Archived Fiscal Years
                </a>
                <a class="btn btn-default btn-sm" href="/app/archive-job-log">
                    <i class="fa fa-list"></i> Job Logs
                </a>
                <a class="btn btn-default btn-sm" href="/app/archive-account-balance">
                    <i class="fa fa-balance-scale"></i> Account Balances
                </a>
                <a class="btn btn-default btn-sm" href="/app/archive-doctype-config">
                    <i class="fa fa-cog"></i> Doctype Config
                </a>
                <a class="btn btn-default btn-sm" href="/app/archive-permission-rule">
                    <i class="fa fa-shield"></i> Permissions
                </a>
                <a class="btn btn-default btn-sm" href="/app/archive-audit-trail">
                    <i class="fa fa-history"></i> Audit Trail
                </a>
            </div>
        `);

        // Primary action buttons
        frm.add_custom_button(__('Archive a Fiscal Year'), function() {
            show_archive_dialog(frm);
        }).addClass('btn-primary');

        frm.add_custom_button(__('Refresh Stats'), function() {
            load_dashboard(frm);
        });

        load_dashboard(frm);
        load_archived_years(frm);
    }
});

function load_dashboard(frm) {
    frappe.call({
        method: 'dagaar_data_archive.dagaar_data_archive.api.dashboard.get_dashboard_data',
        callback: function(r) {
            if (r.message) {
                render_dashboard(frm, r.message);
            }
        }
    });
}

function render_dashboard(frm, data) {
    const html = `
        <div class="dagaar-dashboard">
            <div class="row">
                <div class="col-sm-3">
                    <div class="dagaar-stat-card">
                        <div class="stat-number">${data.total_archived_years || 0}</div>
                        <div class="stat-label">Archived Years</div>
                    </div>
                </div>
                <div class="col-sm-3">
                    <div class="dagaar-stat-card">
                        <div class="stat-number">${frappe.format(data.total_archived_records || 0, {fieldtype: 'Int'})}</div>
                        <div class="stat-label">Archived Records</div>
                    </div>
                </div>
                <div class="col-sm-3">
                    <div class="dagaar-stat-card">
                        <div class="stat-number">${data.total_companies || 0}</div>
                        <div class="stat-label">Companies</div>
                    </div>
                </div>
                <div class="col-sm-3">
                    <div class="dagaar-stat-card">
                        <div class="stat-number">${data.space_saved_mb || 0} MB</div>
                        <div class="stat-label">Est. Space Saved</div>
                    </div>
                </div>
            </div>
        </div>
    `;
    frm.set_df_property('dashboard_html', 'options', html);
}

function load_archived_years(frm) {
    frappe.call({
        method: 'dagaar_data_archive.dagaar_data_archive.api.dashboard.get_archived_years',
        callback: function(r) {
            if (!r.message) return;
            const rows = r.message.map(y => `
                <tr>
                    <td>${frappe.utils.escape_html(y.fiscal_year)}</td>
                    <td>${frappe.utils.escape_html(y.company || '')}</td>
                    <td>${frappe.format(y.total_records || 0, {fieldtype: 'Int'})}</td>
                    <td>${frappe.datetime.str_to_user(y.archived_on)}</td>
                    <td><span class="indicator ${y.status === 'Archived' ? 'green' : 'orange'}">${y.status}</span></td>
                    <td>
                        <button class="btn btn-xs btn-default" onclick="dagaar_view_year('${y.name}')">View</button>
                        <button class="btn btn-xs btn-danger" onclick="dagaar_restore_year('${y.name}')">Restore</button>
                    </td>
                </tr>
            `).join('');
            const html = r.message.length === 0 ?
                '<div class="text-muted">No fiscal years have been archived yet.</div>' :
                `<table class="table table-bordered table-sm">
                    <thead><tr>
                        <th>Fiscal Year</th><th>Company</th><th>Records</th><th>Archived On</th><th>Status</th><th>Actions</th>
                    </tr></thead>
                    <tbody>${rows}</tbody>
                </table>`;
            frm.set_df_property('archived_years_summary', 'options', html);
        }
    });
}

window.dagaar_view_year = function(name) {
    frappe.set_route('Form', 'Archive Fiscal Year', name);
};

window.dagaar_restore_year = function(name) {
    frappe.confirm(
        __('Restore fiscal year {0}? All archived records will be moved back to live tables. This may take several minutes.', [name]),
        function() {
            frappe.show_alert({message: __('Restore started...'), indicator: 'blue'});
            frappe.call({
                method: 'dagaar_data_archive.dagaar_data_archive.api.restore.start_restore',
                args: {fiscal_year_name: name},
                callback: function(r) {
                    if (r.message && r.message.success) {
                        frappe.show_alert({message: __('Restore completed.'), indicator: 'green'});
                        cur_frm.reload_doc();
                    }
                }
            });
        }
    );
};

function show_archive_dialog(frm) {
    const d = new frappe.ui.Dialog({
        title: __('Archive a Fiscal Year'),
        fields: [
            {
                label: __('Fiscal Year'),
                fieldname: 'fiscal_year',
                fieldtype: 'Link',
                options: 'Fiscal Year',
                reqd: 1,
                description: __('Select a past fiscal year to archive. Current year cannot be archived.')
            },
            {
                label: __('Company'),
                fieldname: 'company',
                fieldtype: 'Link',
                options: 'Company',
                description: __('Leave blank to archive all companies for this fiscal year.')
            },
            {
                fieldtype: 'HTML',
                fieldname: 'preview_html'
            }
        ],
        primary_action_label: __('Start Archiving'),
        primary_action: function(values) {
            frappe.confirm(
                __('Start archiving {0}? This will move all records for that fiscal year into archive tables. Financial reports will continue to show correct numbers. This operation can be rolled back via Restore.', [values.fiscal_year]),
                function() {
                    d.hide();
                    frappe.call({
                        method: 'dagaar_data_archive.dagaar_data_archive.api.archive.start_archive',
                        args: {
                            fiscal_year: values.fiscal_year,
                            company: values.company || null
                        },
                        freeze: true,
                        freeze_message: __('Archiving fiscal year {0}. Please wait...', [values.fiscal_year]),
                        callback: function(r) {
                            if (r.message && r.message.success) {
                                frappe.show_alert({
                                    message: __('Fiscal year {0} archived. Records: {1}',
                                        [values.fiscal_year, r.message.total_records]),
                                    indicator: 'green'
                                });
                                frm.reload_doc();
                            }
                        }
                    });
                }
            );
        }
    });

    d.fields_dict.fiscal_year.df.onchange = function() {
        const fy = d.get_value('fiscal_year');
        const co = d.get_value('company');
        if (!fy) return;
        frappe.call({
            method: 'dagaar_data_archive.dagaar_data_archive.api.archive.preview_archive',
            args: {fiscal_year: fy, company: co || null},
            callback: function(r) {
                if (r.message) {
                    d.fields_dict.preview_html.$wrapper.html(build_preview_html(r.message));
                }
            }
        });
    };

    d.show();
}

function build_preview_html(data) {
    if (data.error) {
        return `<div class="alert alert-danger">${frappe.utils.escape_html(data.error)}</div>`;
    }
    const rows = Object.keys(data.counts || {}).map(k =>
        `<tr><td>${k}</td><td class="text-right">${frappe.format(data.counts[k], {fieldtype: 'Int'})}</td></tr>`
    ).join('');
    return `
        <div style="margin-top: 15px;">
            <h5>Preview</h5>
            <table class="table table-sm table-bordered">
                <thead><tr><th>Doctype</th><th class="text-right">Records</th></tr></thead>
                <tbody>${rows || '<tr><td colspan="2" class="text-muted">No records to archive.</td></tr>'}</tbody>
                <tfoot><tr><th>Total</th><th class="text-right">${frappe.format(data.total || 0, {fieldtype: 'Int'})}</th></tr></tfoot>
            </table>
        </div>
    `;
}
