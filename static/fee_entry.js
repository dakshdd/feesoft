
let student = null, monthData = {}, timer = null;
let studentRequestId = 0, searchRequestId = 0;

const months = [
    "April", "May", "June", "July", "August", "September",
    "October", "November", "December", "January", "February", "March"
];

const $ = id => document.getElementById(id);

const searchBox = $("searchBox"),
    studentList = $("studentList"),
    details = $("details"),
    monthBox = $("monthBox"),
    monthsDiv = $("months"),
    totalEl = $("selectedTotal"),
    balanceEl = $("studentBalance"),
    amountEl = $("amount"),
    paidAmountEl = $("paidAmount"),
    balanceAmountEl = $("balanceAmount"),
    lateFeeEl = $("lateFee"),
    saveBtn = $("saveBtn");


/* RESET */
function resetStudent() {
    student = null;
    monthData = {};

    details.innerHTML = "";
    monthsDiv.innerHTML = "";
    monthBox.style.display = "none";

    amountEl.value = "";
    paidAmountEl.value = "";
    balanceAmountEl.value = "";
    lateFeeEl.value = 0;
    totalEl.textContent = "0.00";
    balanceEl.textContent = "0.00";
}


/* SEARCH */
searchBox.addEventListener("input", function () {
    clearTimeout(timer);

    const q = this.value.trim();
    const requestId = ++searchRequestId;

    ++studentRequestId;
    resetStudent();
    studentList.innerHTML = "";

    if (!q) return;

    timer = setTimeout(async () => {
        try {
            const r = await fetch(
                FEE_URLS.autocomplete + "?q=" + encodeURIComponent(q),
                { cache: "no-store" }
            );

            const data = await r.json();

            if (requestId !== searchRequestId) return;

            studentList.innerHTML = "";

            if (!data.length) {
                const o = document.createElement("option");
                o.textContent = "No student found";
                o.disabled = true;
                studentList.appendChild(o);
                return;
            }

            data.forEach(s => {
                const o = document.createElement("option");
                o.value = s.adm_code;
                o.textContent =
                    `${s.student_name} | ${s.adm_code} | Class ${s.class || ""}`;

                studentList.appendChild(o);
            });

            studentList.selectedIndex = 0;
            await loadStudent();

        } catch (e) {
            console.error("Search error:", e);
        }
    }, 200);
});


studentList.addEventListener("change", loadStudent);


/* STUDENT LOAD */

function escapeText(value) {
    const el = document.createElement("span");
    el.textContent = String(value ?? "");
    return el.innerHTML;
}

/* STUDENT LOAD */
async function loadStudent() {
    const adm = studentList.value;
    if (!adm) return;

    const requestId = ++studentRequestId;

    student = null;
    monthData = {};
    details.innerHTML = "";
    monthsDiv.innerHTML = "";
    monthBox.style.display = "none";

    try {
        const r = await fetch(
            FEE_URLS.details + "?adm_code=" + encodeURIComponent(adm),
            { cache: "no-store" }
        );

        const d = await r.json();

        if (requestId !== studentRequestId) return;
        if (!d.adm_code) { alert(d.error || "Student not found"); return; }

        student = d;

        details.innerHTML = `
        <div class="info student-info">
          <div class="student-info-text">
            <b>Name:</b> ${escapeText(d.student_name)}<br>
            <b>Admission:</b> ${escapeText(d.adm_code)}<br>
            <b>Class:</b> ${escapeText(d.class || "")} ${escapeText(d.section || "")}<br>
            <b>Father:</b> ${escapeText(d.father_name || "")}<br>
            <b>Total Fee:</b> ₹${Number(d.total_fee || 0).toFixed(2)}<br>
            <b>Previous Pending:</b> ₹${Number(d.previous_pending_fee || 0).toFixed(2)}<br>
            <b>Paid:</b> ₹${Number(d.paid_fee || 0).toFixed(2)}<br>
            <b>Balance:</b> ₹${Number(d.balance_fee || 0).toFixed(2)}
          </div>

          <div class="student-photo">
            <img alt="Student photo" hidden>
            <div class="photo-placeholder"
                 aria-label="No photo available">
                &#128100;
            </div>
            <div class="small">Student Photo</div>
          </div>
        </div>`;

        const photo = details.querySelector(".student-photo img");
        const placeholder = details.querySelector(".photo-placeholder");

        if (d.photo_url) {
            photo.onload = () => {
                photo.hidden = false;
                placeholder.hidden = true;
            };

            photo.onerror = () => {
                photo.hidden = true;
                placeholder.hidden = false;
            };

            photo.src = d.photo_url;
        }

        balanceEl.textContent =
            Number(d.balance_fee || 0).toFixed(2);

        amountEl.value = "";
        paidAmountEl.value = "";
        balanceAmountEl.value = "";
        lateFeeEl.value = 0;

        await loadMonths(adm, requestId);

    } catch (e) {
        if (e.name !== "AbortError")
            console.error("Student loading error:", e);
    }
}


/* BULK MONTH LOADING - ONLY ONE API REQUEST */
async function loadMonths(adm, requestId) {
    try {
        const r = await fetch(
            FEE_URLS.months + "?adm_code=" + encodeURIComponent(adm),
            { cache: "no-store" }
        );

        const data = await r.json();

        // Important: Never show old student's months
        if (requestId !== studentRequestId) return;
        if (!student || student.adm_code !== adm) return;

        if (!data.months) {
            throw new Error(data.error || "Months not found");
        }

        monthData = data.months;
        monthsDiv.innerHTML = "";

        [...months, "Previous Pending"].forEach(month => {
            const d = monthData[month];
            if (!d) return;

            const paid = Number(d.balance || 0) <= 0;

            const div = document.createElement("div");

            div.className = "month" + (paid ? " paid" : "");

            div.innerHTML = `
                <label>
                    <input type="checkbox"
                        value="${month}"
                        ${paid ? "disabled" : ""}>
                    <b>${month}</b><br>

                    <span class="amount">
                        ₹${Number(d.balance || 0).toFixed(2)}
                    </span>

                    ${paid ? " - PAID" :
                    d.status === "Partial" ? " - PARTIAL" : ""}
                </label>
            `;

            const cb = div.querySelector("input");
            cb.addEventListener("change", calculateTotal);

            div.querySelector(".amount").addEventListener(
                "click", () => showMonthDetails(month)
            );

            monthsDiv.appendChild(div);
        });

        if (requestId !== studentRequestId) return;

        monthBox.style.display = "block";

    } catch (e) {
        console.error("Month loading error:", e); alert(e.message);
    }
}


/* SELECTED MONTHS */
function selectedMonths() {
    return [...monthsDiv.querySelectorAll(
        "input[type=checkbox]:checked"
    )].map(x => x.value);
}


/* TOTAL */
function calculateTotal() {
    let total = 0;

    selectedMonths().forEach(month => {
        const d = monthData[month];
        if (d) total += Number(d.balance || 0);
    });

    total = Math.round(total * 100) / 100;

    amountEl.value = total.toFixed(2);
    paidAmountEl.value = total.toFixed(2);

    updateBalance();

    totalEl.textContent = total.toFixed(2);

    calculateLateFee();
}


/* BALANCE */
function updateBalance() {
    const total = Number(amountEl.value) || 0;
    const paid = Number(paidAmountEl.value) || 0;

    balanceAmountEl.value =
        Math.max(total - paid, 0).toFixed(2);
}

paidAmountEl.addEventListener("input", updateBalance);


/* LATE FEE - ₹5 PER DAY AFTER 10TH */
function calculateLateFee() {
    lateFeeEl.value = selectedMonths().reduce((sum,m)=>sum+Number(monthData[m]?.fine || 0),0).toFixed(2);
}
function showMonthDetails(month) {
    const d=monthData[month];
    if (!d) return;
    alert(month + " FEE DETAILS (outstanding)\n\n" +
        Object.entries(d.heads || {}).map(([k,v])=>k+": ₹"+Number(v).toFixed(2)).join("\n")+
        "\n\nTotal: ₹"+Number(d.total).toFixed(2)+"\nPaid: ₹"+Number(d.paid).toFixed(2)+"\nBalance: ₹"+Number(d.balance).toFixed(2));
}

/* SAVE PAYMENT */
saveBtn.addEventListener("click", async function () {

    if (!student)
        return alert("Please select student");

    const selectedStudent = student;
    const selected = selectedMonths();

    if (!selected.length)
        return alert("Please select at least one month");

    const total = Number(amountEl.value || 0);
    const paid = Number(paidAmountEl.value || 0);

    if (paid <= 0)
        return alert("Please enter Paid Amount");

    if (paid > total)
        return alert("Paid Amount cannot be greater than Amount Due.");

    if (paid > Number(selectedStudent.balance_fee || 0))
        return alert("Paid Amount cannot be greater than student balance.");

    const lateFee = Math.max(Number(lateFeeEl.value || 0), 0);

    saveBtn.disabled = true;
    saveBtn.textContent = "Saving...";

    const form=document.createElement("form");
    form.method="POST";
    form.action=FEE_URLS.pay;
    const add=(name,value)=>{const el=document.createElement("input");el.type="hidden";el.name=name;el.value=value;form.appendChild(el);};
    add("csrf",FEE_CSRF);add("token",selectedStudent.token);add("adm_code",selectedStudent.adm_code);
    selected.forEach(m=>add("months",m));
    add("amount",paid);add("fine",lateFee);add("mode",$("mode").value);add("remark",$("remark").value);
    document.body.appendChild(form);form.submit();
});
