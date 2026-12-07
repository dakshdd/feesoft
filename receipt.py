from flask import Blueprint, request, redirect, url_for
from fee_entry import records, report, page
receipt_bp = Blueprint("receipt_bp", __name__)


@receipt_bp.route("/", methods=["GET", "POST"])
@receipt_bp.route("/home", methods=["GET", "POST"])
def receipts_home():
    if request.method == "POST":
        if request.form.get("receipt_no"):
            return redirect(url_for("fee_entry_bp.reprint_receipt", receipt_no=request.form["receipt_no"]))
        return report("Receipts", records(request.form.get("admission_no")))
    return page('<h2>Reprint receipts</h2><form method="post"><input name="receipt_no" placeholder="Receipt number"><input name="admission_no" placeholder="Admission number"><button>Search</button></form>')


receipt_home = receipts_home


@receipt_bp.route("/home", methods=["GET", "POST"])
def receipt_home():
    return receipts_home()
