import frappe
from frappe.model.document import Document


class ArchiveDoctypeConfig(Document):
    def validate(self):
        # Validate doctype exists
        if not frappe.db.exists("DocType", self.doctype_name):
            frappe.throw(f"Doctype '{self.doctype_name}' does not exist.")

        # Validate date field exists
        meta = frappe.get_meta(self.doctype_name)
        field_names = [f.fieldname for f in meta.fields]
        field_names.extend(["creation", "modified", "posting_date"])
        if self.date_field not in field_names:
            # Allow standard fields always
            if self.date_field not in ("creation", "modified"):
                frappe.throw(
                    f"Field '{self.date_field}' does not exist on '{self.doctype_name}'."
                )

    def autofill_child_tables(self):
        """Autofill child tables from DocType definition."""
        meta = frappe.get_meta(self.doctype_name)
        existing = {c.child_doctype for c in (self.child_tables or [])}
        for df in meta.get_table_fields():
            if df.options and df.options not in existing:
                self.append("child_tables", {
                    "child_doctype": df.options,
                    "parent_fieldname": df.fieldname,
                })
