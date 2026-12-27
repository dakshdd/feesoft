from flask import (
    Blueprint, request, url_for
)

from fee_entry import (
    roster, ledger, labels, page,
    scope, get_school, YEAR
)

studledg_bp = Blueprint(
    "studledg_bp", __name__
)


def payment_details(t):
    d = t.get("payment_details") or {}
    mode = t.get("mode", "")

    if mode in ("Online", "UPI"):
        return d.get("payment_reference") or "-"

    if mode == "Cheque":
        return ", ".join(
            str(d[k]) for k in (
                "cheque_number",
                "cheque_date",
                "bank_name",
                "branch_name"
            ) if d.get(k)
        ) or "-"

    return "-"


@studledg_bp.route("/", methods=["GET", "POST"])
def ledger_home():

    school = get_school(scope()["school_id"]) or {}

    adm = (
        request.values.get("admission_no") or ""
    ).strip()

    s = roster(adm) if adm else None

    rows = []
    heads = {}
    payments = []
    error = ""

    totals = {
        "fee": 0,
        "paid": 0,
        "balance": 0,
        "fine": 0,
        "received": 0
    }

    if adm and not s:
        error = "Student not found"

    if s:
        try:
            outstanding = ledger(s)
        except (ValueError, ArithmeticError) as e:
            return page(
                "<h3>Ledger Error</h3><p>{{error}}</p>",
                error=str(e)
            )

        heads = labels(s)

        transactions = sorted(
            s.get("fee_payments", []),
            key=lambda t: t["date"],
            reverse=True
        )

        paid_map = {}

        for t in transactions:

            cancelled = t.get("is_cancelled", False)

            payments.append({
                **t,
                "details": payment_details(t)
            })

            if cancelled:
                continue

            totals["fine"] += t.get("late", 0)

            for month, allocation in (
                t.get("allocation") or {}
            ).items():

                month_paid = paid_map.setdefault(
                    month, {}
                )

                for key, value in allocation.items():
                    month_paid[key] = (
                        month_paid.get(key, 0) + value
                    )

        for month, balances in outstanding.items():

            paid_heads = paid_map.get(month, {})

            original = {
                k: balances.get(k, 0)
                + paid_heads.get(k, 0)
                for k in heads
            }

            total = sum(original.values())
            paid = sum(paid_heads.values())
            remaining = sum(balances.values())

            if total == 0:
                status = "N/A"
            elif remaining == 0:
                status = "Paid"
            elif paid > 0:
                status = "Partial"
            else:
                status = "Unpaid"

            rows.append({
                "month": (
                    "Previous Pending"
                    if month == "Previous Pending"
                    else month
                ),
                "heads": original,
                "paid_heads": paid_heads,
                "pending_heads": balances,
                "total": total,
                "paid": paid,
                "balance": remaining,
                "status": status
            })

            totals["fee"] += total
            totals["paid"] += paid
            totals["balance"] += remaining

        totals["received"] = (
            totals["paid"] + totals["fine"]
        )

    return page(
        TEMPLATE,
        school=school,
        s=s,
        adm=adm,
        year=YEAR,
        rows=rows,
        heads=heads,
        payments=payments,
        totals=totals,
        error=error
    )


TEMPLATE = """
<style>

main {
    max-width: 1500px;
    padding: 15px;
}

.school-header {
    text-align: center;
    border-bottom: 2px solid #174c85;
    margin-bottom: 12px;
}

.school-header h2 {
    margin: 5px;
}

.school-header p {
    margin: 4px;
}

.search-panel {
    background: #eef4fa;
    padding: 12px;
    border-radius: 6px;
}

.search-panel input,
.search-panel select {
    width: 100%;
    box-sizing: border-box;
    margin: 4px 0;
}

.student-info {
    display: flex;
    align-items: center;
    gap: 15px;
    padding: 12px;
    margin-top: 10px;
    border: 1px solid #ddd;
}

.student-info img {
    width: 65px;
    height: 80px;
    object-fit: cover;
}

.student-data {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 8px 20px;
    flex: 1;
}

.summary-grid {
    display: grid;
    grid-template-columns: repeat(5, 1fr);
    gap: 8px;
    margin: 12px 0;
}

.summary-box {
    padding: 10px;
    text-align: center;
    background: #eef4fa;
    border: 1px solid #d6e1ec;
    border-radius: 5px;
}

.summary-box strong {
    display: block;
    margin-top: 5px;
    font-size: 18px;
}

.table-wrap {
    overflow-x: auto;
}

table {
    width: 100%;
    border-collapse: collapse;
    font-size: 12px;
}

th, td {
    border: 1px solid #ccc;
    padding: 6px;
    text-align: center;
    overflow-wrap: anywhere;
}

th {
    background: #e7eef7;
}

.total-row {
    font-weight: bold;
    background: #e7eef7;
}

.paid {
    color: #15803d;
    font-weight: bold;
}

.partial {
    color: #b45309;
    font-weight: bold;
}

.unpaid, .cancelled {
    color: #b91c1c;
}

.cancelled {
    background: #fff0f0;
}

.print-area {
    text-align: center;
    margin-top: 20px;
}

.print-area button {
    padding: 10px 25px;
    cursor: pointer;
}

@page {
    size: A4 landscape;
    margin: 8mm;
}

@media print {

    body, main {
        background: white;
        margin: 0;
        padding: 0;
        max-width: none;
        font-size: 10px;
    }

    .no-print,
    .print-area,
    button {
        display: none !important;
    }

    table {
        font-size: 9px;
        table-layout: fixed;
    }

    th, td {
        padding: 3px;
    }

    .table-wrap {
        overflow: visible;
    }

    .summary-box {
        padding: 5px;
    }

    .summary-box strong {
        font-size: 13px;
    }

    thead {
        display: table-header-group;
    }

    tr {
        break-inside: avoid;
    }
}

</style>


<div class="school-header">

    <h2>
        {{school.school_name or school.name or 'School'}}
    </h2>

    <p>
        {{school.address or school.school_address or ''}}
    </p>

    <h3>STUDENT LEDGER</h3>

    <p>Academic Session: {{year}}</p>

</div>


<div class="search-panel no-print">

    <b>Search Student</b>

    <input
        id="searchBox"
        placeholder="Student Name / Admission Code..."
        autocomplete="off"
        value="{{adm}}"
    >

    <select id="studentList" size="5">

        {% if s %}

        <option value="{{s.adm_code}}" selected>
            {{s.student_name}} |
            {{s.adm_code}} |
            {{s.class}} {{s.sec}}
        </option>

        {% endif %}

    </select>

    <span id="searchStatus"></span>

</div>

{% if error %}
<p class="unpaid">{{error}}</p>
{% endif %}


{% if s %}

<div class="student-info">

    <img
        src="{{url_for(
            'fee_entry_bp.student_photo',
            adm_code=s.adm_code
        )}}"
        onerror="this.style.display='none'"
    >

    <div class="student-data">

        <div>
            <b>Admission No:</b> {{s.adm_code}}
        </div>

        <div>
            <b>Student Name:</b> {{s.student_name}}
        </div>

        <div>
            <b>Father Name:</b>
            {{s.get('father_name') or '-'}}
        </div>

        <div>
            <b>Class:</b> {{s.class}}
        </div>

        <div>
            <b>Section:</b>
            {{s.get('sec') or s.get('section') or '-'}}
        </div>

        <div>
            <b>Session:</b> {{year}}
        </div>

    </div>

</div>


<div class="summary-grid">

    <div class="summary-box">
        Total Fee + Previous Dues
        <strong>
            ₹{{'%.2f'|format(totals.fee/100)}}
        </strong>
    </div>

    <div class="summary-box">
        Paid Fee
        <strong class="paid">
            ₹{{'%.2f'|format(totals.paid/100)}}
        </strong>
    </div>

    <div class="summary-box">
        Balance Fee
        <strong class="unpaid">
            ₹{{'%.2f'|format(totals.balance/100)}}
        </strong>
    </div>

    <div class="summary-box">
        Late Fine Paid
        <strong>
            ₹{{'%.2f'|format(totals.fine/100)}}
        </strong>
    </div>

    <div class="summary-box">
        Total Received
        <strong>
            ₹{{'%.2f'|format(totals.received/100)}}
        </strong>
    </div>

</div>


<h3>Month Wise Fee Details</h3>
<p>Each fee head shows its original amount, amount paid and outstanding balance.</p>

<div class="table-wrap">

<table>

    <thead>
        <tr>

            <th>Month</th>

            {% for k,n in heads.items() %}
            <th>{{n}}</th>
            {% endfor %}

            <th>Total Fee</th>
            <th>Paid</th>
            <th>Balance</th>
            <th>Status</th>

        </tr>
    </thead>

    <tbody>

        {% for r in rows %}

        <tr>

            <td>{{r.month}}</td>

            {% for k in heads %}

            <td>
                {{'%.2f'|format(r.heads.get(k,0)/100)}}
                {% if r.heads.get(k,0)>0 %}<div style="font-size:11px;line-height:1.4;white-space:nowrap"><span style="color:#076b39">Paid {{'%.2f'|format(r.paid_heads.get(k,0)/100)}}</span><br><span style="color:#9a3412">Due {{'%.2f'|format(r.pending_heads.get(k,0)/100)}}</span></div>{% endif %}
            </td>

            {% endfor %}

            <td>{{'%.2f'|format(r.total/100)}}</td>

            <td class="paid">
                {{'%.2f'|format(r.paid/100)}}
            </td>

            <td>
                {{'%.2f'|format(r.balance/100)}}
            </td>

            <td class="{{r.status|lower}}">
                {{r.status}}
            </td>

        </tr>

        {% endfor %}

        <tr class="total-row">

            <td>Total</td>

            {% for k in heads %}

            {% set ns = namespace(total=0) %}

            {% for r in rows %}
                {% set ns.total =
                    ns.total + r.heads.get(k,0) %}
            {% endfor %}

            <td>{{'%.2f'|format(ns.total/100)}}</td>

            {% endfor %}

            <td>{{'%.2f'|format(totals.fee/100)}}</td>

            <td>{{'%.2f'|format(totals.paid/100)}}</td>

            <td>{{'%.2f'|format(totals.balance/100)}}</td>

            <td></td>

        </tr>

    </tbody>

</table>

</div>


<h3>Payment History</h3>

<div class="table-wrap">

<table>

    <thead>

        <tr>

            <th>Receipt No.</th>
            <th>Date & Time</th>
            <th>Months</th>
            <th>Mode</th>
            <th>Payment Details</th>
            <th>Paid Fee</th>
            <th>Late Fine</th>
            <th>Received</th>
            <th>Status</th>
            <th class="no-print">Receipt</th>

        </tr>

    </thead>

    <tbody>

        {% for t in payments %}

        <tr class="{{'cancelled' if t.is_cancelled else ''}}">

            <td>{{t.receipt_no}}</td>

            <td>
                {{t.date.strftime('%d-%m-%Y %I:%M %p')}}
            </td>

            <td>{{t.months|join(', ')}}</td>

            <td>{{t.mode}}</td>

            <td>{{t.details}}</td>

            <td>{{'%.2f'|format(t.paid/100)}}</td>

            <td>{{'%.2f'|format(t.late/100)}}</td>

            <td>
                {{'%.2f'|format((t.paid+t.late)/100)}}
            </td>

            <td>
                {{'Cancelled' if t.is_cancelled else 'Active'}}
            </td>

            <td class="no-print">

                {% if not t.is_cancelled and module_allowed('receipt_bp','print') %}

                <a href="{{url_for(
                    'fee_entry_bp.reprint_receipt',
                    receipt_no=t.receipt_no
                )}}" target="_blank" rel="noopener">
                    Print
                </a>

                {% else %}
                    -
                {% endif %}

            </td>

        </tr>

        {% else %}

        <tr>
            <td colspan="10">No Payment Found</td>
        </tr>

        {% endfor %}

        <tr class="total-row">

            <td colspan="5">Net Total</td>

            <td>{{'%.2f'|format(totals.paid/100)}}</td>

            <td>{{'%.2f'|format(totals.fine/100)}}</td>

            <td>{{'%.2f'|format(totals.received/100)}}</td>

            <td></td>

            <td class="no-print"></td>

        </tr>

    </tbody>

</table>

</div>

{% if module_allowed('studledg_bp','print') %}<div class="print-area">

    <button onclick="window.print()">
        Print Student Ledger
    </button>

</div>{% endif %}

{% endif %}


<script>

const box = document.getElementById("searchBox");
const list = document.getElementById("studentList");
const statusBox = document.getElementById("searchStatus");

let timer;
let sequence = 0;

function loadStudent() {

    if (!list.value) return;

    const u = new URL(
        {{url_for('studledg_bp.ledger_home')|tojson}},
        location.origin
    );

    u.searchParams.set("admission_no", list.value);

    location.href = u.href;
}

list.addEventListener("change", loadStudent);

box.addEventListener("input", function() {

    clearTimeout(timer);

    const id = ++sequence;
    const q = box.value.trim();

    list.replaceChildren();
    statusBox.textContent = "";

    if (!q) return;

    timer = setTimeout(async function() {

        try {

            const u = new URL(
                {{url_for(
                    'fee_entry_bp.live_student_search'
                )|tojson}},
                location.origin
            );

            u.searchParams.set("q", q);

            const response = await fetch(
                u, {cache: "no-store"}
            );

            if (!response.ok) throw Error();

            const data = await response.json();

            if (id !== sequence) return;

            data.forEach(function(x) {

                list.add(new Option(
                    x.student_name + " | " +
                    x.adm_code + " | " +
                    x.class + " " + x.sec,
                    x.adm_code
                ));

            });

            list.selectedIndex = -1;

            statusBox.textContent = data.length
                ? "Select Student"
                : "No Student Found";

            if (data.length === 1) {

                list.selectedIndex = 0;
                loadStudent();

            }

        } catch (e) {

            if (id === sequence) {
                statusBox.textContent = "Search Failed";
            }

        }

    }, 200);

});

</script>
"""
