DAKSH D ERP | Salary Master Remarks Update

Install:
1. Back up your existing SGN_SCHOOL/payroll.py and templates/payroll_master.html.
2. Extract this ZIP into D:\SGN-ONLINE\SGN_SCHOOL, preserving templates folder.
3. Restart Flask.
4. Payroll > Salary Master. Select employee. Enter text under
   Remarks (Allowance / Deduction Details), then Save Salary.
5. Select employee again to see saved remarks. The Staff Salary List and
   its print include the Remarks column.

Remarks are optional, multiline, limited to 1000 characters, stored into
the existing salary_master record for selected employee, school and session.
Existing salaries and previously generated salary slips are not modified.
Amounts, gross/net calculation, attendance policy and payment logic remain
unchanged. Remarks are internal master notes, not displayed on salary slips.
Based on your uploaded SGN_SCHOOL source; if payroll files have separately
changed since that upload, merge the changes before replacing.
Python compilation, Jinja render and mocked save/load tests passed;
live Flask/MongoDB and Render deployment not tested.
