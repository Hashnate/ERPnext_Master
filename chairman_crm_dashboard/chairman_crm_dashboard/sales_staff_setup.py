import frappe


SALES_PERSONS = [
	("Prakash", "Project Sales Staff"),
	("Safeena", "Project Sales Staff"),
	("Milinda", "Project Sales Staff"),
	("Omar", "Project Sales Staff"),
	("Rohan", "Showroom Staff"),
	("Shiham", "Project Sales Staff"),
	("Akalanka", "Freelance Staff"),
	("Nithira", "Freelance Staff"),
	("Hiran", "Showroom Staff"),
]


def setup_sales_persons():
	parent = "Sales Team" if frappe.db.exists("Sales Person", "Sales Team") else None
	created_or_updated = []

	for name, category in SALES_PERSONS:
		if frappe.db.exists("Sales Person", name):
			frappe.db.set_value("Sales Person", name, "custom_sales_staff_category", category)
		else:
			doc = frappe.get_doc(
				{
					"doctype": "Sales Person",
					"sales_person_name": name,
					"parent_sales_person": parent,
					"is_group": 0,
					"enabled": 1,
					"custom_sales_staff_category": category,
				}
			)
			doc.insert(ignore_permissions=True)
		created_or_updated.append({"sales_person": name, "custom_sales_staff_category": category})

	frappe.db.commit()
	return created_or_updated
