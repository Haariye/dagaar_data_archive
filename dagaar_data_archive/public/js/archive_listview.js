/**
 * Adds a "Retrieve Archived Data" entry under the Menu dropdown on list views
 * of archivable doctypes. Goes to /archived-data/<slug> in a new tab.
 */
(function() {
    function attach(doctype) {
        if (!frappe.listview_settings[doctype]) {
            frappe.listview_settings[doctype] = {};
        }
        var prev = frappe.listview_settings[doctype].onload;
        frappe.listview_settings[doctype].onload = function(listview) {
            if (typeof prev === 'function') {
                try { prev(listview); } catch (e) {}
            }

            try {
                listview.page.add_menu_item(__('Retrieve Archived Data'), function() {
                    var slug = doctype.toLowerCase().replace(/ /g, '-');
                    window.open('/archived-data/' + encodeURIComponent(slug), '_blank');
                });
            } catch (e) {
                // older Frappe variants
                try {
                    listview.page.add_inner_button(__('Retrieve Archived Data'), function() {
                        var slug = doctype.toLowerCase().replace(/ /g, '-');
                        window.open('/archived-data/' + encodeURIComponent(slug), '_blank');
                    });
                } catch (e2) {}
            }
        };
    }

    var archivable = [
        'GL Entry', 'Sales Invoice', 'Purchase Invoice', 'Payment Entry',
        'Journal Entry', 'Stock Ledger Entry', 'Sales Order', 'Purchase Order',
        'Delivery Note', 'Purchase Receipt'
    ];
    archivable.forEach(attach);
})();
