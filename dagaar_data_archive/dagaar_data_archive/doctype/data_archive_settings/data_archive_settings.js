frappe.ui.form.on('Data Archive Settings', {
    refresh: function(frm) {
        frm.disable_save();

        frm.set_df_property('quick_links_html', 'options', `
            <div class="dagaar-quick-links">
                <a class="btn btn-default btn-sm" href="/app/archive-fiscal-year">Archived Fiscal Years</a>
                <a class="btn btn-default btn-sm" href="/app/archive-job-log">Job Logs</a>
                <a class="btn btn-default btn-sm" href="/app/archive-account-balance">Account Balances</a>
                <a class="btn btn-default btn-sm" href="/app/archive-doctype-config">Doctype Config</a>
                <a class="btn btn-default btn-sm" href="/app/archive-permission-rule">Permissions</a>
                <a class="btn btn-default btn-sm" href="/app/archive-audit-trail">Audit Trail</a>
            </div>
        `);

        frm.add_custom_button(__('Archive a Fiscal Year'), function() {
            show_archive_dialog(frm);
        }).addClass('btn-primary');

        frm.add_custom_button(__('Refresh Stats'), function() { load_dashboard(frm); });

        // Run diagnostic on load - show warning banner if orphans exist
        run_diagnostic(frm);

        // Diagnostic tools under their own menu
        frm.add_custom_button(__('Diagnose Synthetic Rows'), function() {
            frappe.call({
                method: 'dagaar_data_archive.dagaar_data_archive.api.maintenance.diagnose',
                callback: function(r) {
                    if (r.message) show_diagnose_dialog(r.message);
                }
            });
        }, __('Diagnostics'));

        frm.add_custom_button(__('Clean Orphan Rows'), function() {
            frappe.confirm(
                __('Remove every synthetic opening row whose source fiscal year is NOT currently archived? This fixes "phantom balance" issues caused by failed restores or repeated archive/restore cycles.'),
                function() {
                    frappe.call({
                        method: 'dagaar_data_archive.dagaar_data_archive.api.maintenance.clean_orphans',
                        freeze: true, freeze_message: __('Cleaning orphans...'),
                        callback: function(r) {
                            if (r.message && r.message.success) {
                                frappe.msgprint({
                                    title: __('Orphans Cleaned'),
                                    message: r.message.message,
                                    indicator: 'green'
                                });
                                run_diagnostic(frm);
                            }
                        }
                    });
                }
            );
        }, __('Diagnostics'));

        frm.add_custom_button(__('EMERGENCY: Remove ALL Synthetic Rows'), function() {
            frappe.prompt([{
                fieldtype: 'Data', fieldname: 'confirm_text',
                label: __('Type CLEAN-ALL to confirm'), reqd: 1,
                description: __('This removes EVERY synthetic opening row across ALL archived years. Balance Sheet opening will show zero for every archived year until you Recompute Balances on each Archive Fiscal Year record. Use only if diagnose shows corruption.')
            }], function(values) {
                if (values.confirm_text !== 'CLEAN-ALL') {
                    frappe.msgprint(__('Cancelled.'));
                    return;
                }
                frappe.call({
                    method: 'dagaar_data_archive.dagaar_data_archive.api.maintenance.clean_all_synthetic_rows',
                    freeze: true, freeze_message: __('Cleaning all synthetic rows...'),
                    callback: function(r) {
                        if (r.message && r.message.success) {
                            frappe.msgprint({
                                title: __('Cleaned'),
                                message: r.message.message + '<br><br><b>Next step:</b> go to each Archive Fiscal Year record in Archived status and click Maintenance → Recompute Balances to restore carry-forward.',
                                indicator: 'orange'
                            });
                            run_diagnostic(frm);
                        }
                    }
                });
            }, __('Emergency Cleanup'), __('Confirm Clean All'));
        }, __('Diagnostics'));

        load_dashboard(frm);
        load_archived_years(frm);
    }
});

function run_diagnostic(frm) {
    frappe.call({
        method: 'dagaar_data_archive.dagaar_data_archive.api.maintenance.diagnose',
        callback: function(r) {
            if (!r.message) return;
            var orphans = r.message.orphan_count || 0;
            if (orphans > 0) {
                frm.dashboard.clear_headline();
                frm.set_intro(
                    __('{0} orphan synthetic opening row group(s) detected. These are leftovers from past archive/restore cycles and may be inflating your Balance Sheet. Use "Diagnostics → Clean Orphan Rows" to fix.',
                       [orphans]),
                    'red'
                );
            }
        }
    });
}

function show_diagnose_dialog(data) {
    var rows = (data.summary || []).map(function(r) {
        var badge = r.is_orphan
            ? '<span class="indicator red">ORPHAN</span>'
            : '<span class="indicator green">Valid</span>';
        return '<tr>' +
            '<td>' + frappe.utils.escape_html(r.fiscal_year || '') + '</td>' +
            '<td>' + frappe.utils.escape_html(r.company || '') + '</td>' +
            '<td class="text-right">' + frappe.format(r.row_count || 0, {fieldtype: 'Int'}) + '</td>' +
            '<td class="text-right">' + frappe.format(r.total_debit || 0, {fieldtype: 'Currency'}) + '</td>' +
            '<td class="text-right">' + frappe.format(r.total_credit || 0, {fieldtype: 'Currency'}) + '</td>' +
            '<td>' + badge + '</td>' +
            '</tr>';
    }).join('');

    var html = '<table class="table table-bordered table-sm">' +
               '<thead><tr><th>Fiscal Year</th><th>Company</th><th class="text-right">Rows</th>' +
               '<th class="text-right">Total Debit</th><th class="text-right">Total Credit</th><th>Status</th></tr></thead>' +
               '<tbody>' + (rows || '<tr><td colspan="6" class="text-center text-muted">No synthetic rows found.</td></tr>') + '</tbody>' +
               '<tfoot><tr><th colspan="2">TOTAL</th>' +
               '<th class="text-right">' + frappe.format(data.totals.row_count || 0, {fieldtype: 'Int'}) + '</th>' +
               '<th class="text-right">' + frappe.format(data.totals.total_debit || 0, {fieldtype: 'Currency'}) + '</th>' +
               '<th class="text-right">' + frappe.format(data.totals.total_credit || 0, {fieldtype: 'Currency'}) + '</th>' +
               '<th></th></tr></tfoot></table>';

    var d = new frappe.ui.Dialog({
        title: __('Synthetic Opening Rows in Live GL'),
        size: 'large',
        fields: [{fieldtype: 'HTML', fieldname: 'content', options: html}],
    });
    d.show();
}

function load_dashboard(frm) {
    frappe.call({
        method: 'dagaar_data_archive.dagaar_data_archive.api.dashboard.get_dashboard_data',
        callback: function(r) { if (r.message) render_dashboard(frm, r.message); }
    });
}

function render_dashboard(frm, data) {
    const html = `
        <div class="dagaar-dashboard">
            <div class="row">
                <div class="col-sm-3"><div class="dagaar-stat-card">
                    <div class="stat-number">${data.total_archived_years || 0}</div>
                    <div class="stat-label">Archived Years</div>
                </div></div>
                <div class="col-sm-3"><div class="dagaar-stat-card">
                    <div class="stat-number">${frappe.format(data.total_archived_records || 0, {fieldtype: 'Int'})}</div>
                    <div class="stat-label">Archived Records</div>
                </div></div>
                <div class="col-sm-3"><div class="dagaar-stat-card">
                    <div class="stat-number">${data.total_companies || 0}</div>
                    <div class="stat-label">Companies</div>
                </div></div>
                <div class="col-sm-3"><div class="dagaar-stat-card">
                    <div class="stat-number">${data.space_saved_mb || 0} MB</div>
                    <div class="stat-label">Est. Space Saved</div>
                </div></div>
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
                    <td><span class="indicator ${y.status === 'Archived' ? 'green' :
                        y.status === 'Archiving' ? 'orange' :
                        y.status === 'Failed' ? 'red' : 'blue'}">${y.status}</span></td>
                    <td>
                        <a href="/app/archive-fiscal-year/${encodeURIComponent(y.name)}" class="btn btn-xs btn-default">Open</a>
                    </td>
                </tr>
            `).join('');
            const html = r.message.length === 0
                ? '<div class="text-muted">No fiscal years archived yet.</div>'
                : `<table class="table table-bordered table-sm">
                    <thead><tr>
                        <th>Fiscal Year</th><th>Company</th><th>Records</th>
                        <th>Archived On</th><th>Status</th><th>Actions</th>
                    </tr></thead>
                    <tbody>${rows}</tbody>
                </table>`;
            frm.set_df_property('archived_years_summary', 'options', html);
        }
    });
}

function show_archive_dialog(frm) {
    const d = new frappe.ui.Dialog({
        title: __('Archive a Fiscal Year'),
        fields: [
            { label: __('Fiscal Year'), fieldname: 'fiscal_year',
              fieldtype: 'Link', options: 'Fiscal Year', reqd: 1,
              description: __('Archive runs as a background job.') },
            { label: __('Company'), fieldname: 'company',
              fieldtype: 'Link', options: 'Company',
              description: __('Leave blank to archive all companies.') },
            { fieldtype: 'HTML', fieldname: 'preview_html' }
        ],
        primary_action_label: __('Queue Archive Job'),
        primary_action: function(values) {
            frappe.confirm(
                __('Queue archiving of {0}?', [values.fiscal_year]),
                function() {
                    d.hide();
                    frappe.call({
                        method: 'dagaar_data_archive.dagaar_data_archive.api.archive.start_archive',
                        args: { fiscal_year: values.fiscal_year, company: values.company || null },
                        callback: function(r) {
                            if (r.message && r.message.success) {
                                frappe.msgprint({
                                    title: __('Archive Queued'),
                                    message: r.message.message, indicator: 'blue'
                                });
                                setTimeout(function() { frm.reload_doc(); }, 1500);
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
            args: { fiscal_year: fy, company: co || null },
            callback: function(r) {
                if (r.message) d.fields_dict.preview_html.$wrapper.html(build_preview_html(r.message));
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
