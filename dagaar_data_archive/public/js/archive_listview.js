/**
 * Dagaar Data Archive - list view integration.
 *
 * Adds a "Retrieve Archived Data" entry under the standard Menu dropdown
 * (the top-right "..." menu on list views, same place as Import/Export/Settings).
 *
 * Visibility is gated by a server-side permission check — only users with
 * "can view archived data" see the menu item.
 *
 * Added once per list-view render. No blinking: registered in `refresh`,
 * guarded by a per-listview flag so we don't add duplicates on re-renders.
 */
(function() {
    var ARCHIVABLE = [
        'GL Entry', 'Sales Invoice', 'Purchase Invoice', 'Payment Entry',
        'Journal Entry', 'Stock Ledger Entry', 'Sales Order', 'Purchase Order',
        'Delivery Note', 'Purchase Receipt'
    ];

    // Cache the permission result for the session so we don't hit the server
    // every time the user opens a list.
    var _perm_cache = null;

    function check_view_permission(callback) {
        if (_perm_cache !== null) {
            callback(_perm_cache);
            return;
        }
        frappe.call({
            method: 'dagaar_data_archive.dagaar_data_archive.api.permissions.can_view_archived',
            callback: function(r) {
                _perm_cache = !!(r && r.message && r.message.allowed);
                callback(_perm_cache);
            },
            error: function() {
                _perm_cache = false;
                callback(false);
            }
        });
    }

    function add_menu_item(listview, doctype) {
        // Guard: only add once per listview instance.
        if (listview._dagaar_menu_added) return;
        listview._dagaar_menu_added = true;

        check_view_permission(function(allowed) {
            if (!allowed) return;
            try {
                listview.page.add_menu_item(__('Retrieve Archived Data'), function() {
                    var slug = doctype.toLowerCase().replace(/ /g, '-');
                    window.open('/archived-data/' + encodeURIComponent(slug), '_blank');
                });
            } catch (e) {
                // Swallow silently - don't break the list view
            }
        });
    }

    ARCHIVABLE.forEach(function(doctype) {
        if (!frappe.listview_settings[doctype]) {
            frappe.listview_settings[doctype] = {};
        }
        var prev_refresh = frappe.listview_settings[doctype].refresh;
        frappe.listview_settings[doctype].refresh = function(listview) {
            if (typeof prev_refresh === 'function') {
                try { prev_refresh(listview); } catch (e) {}
            }
            add_menu_item(listview, doctype);
        };
    });
})();
