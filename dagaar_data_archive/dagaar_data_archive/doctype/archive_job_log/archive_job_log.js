frappe.ui.form.on('Archive Job Log', {
    refresh: function(frm) {
        if (frm.doc.status === 'Running') {
            frm.dashboard.add_indicator(__('Running'), 'blue');
            frm.set_intro(__('Job is running. Refresh the page to see progress.'), 'blue');
        } else if (frm.doc.status === 'Completed') {
            frm.dashboard.add_indicator(__('Completed'), 'green');
        } else if (frm.doc.status === 'Failed') {
            frm.dashboard.add_indicator(__('Failed'), 'red');
        }
    }
});
