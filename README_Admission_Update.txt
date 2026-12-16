DAKSH D SCHOOL ERP
NEW ADMISSION CATEGORY & BUS NUMBER MASTER UPDATE

Installation:
1. Back up D:\SGN-ONLINE\SGN_SCHOOL.
2. Extract the five .py files from this ZIP into the SGN_SCHOOL folder.
   Replace the existing four files; admission_policy.py is new.
3. Restart the Flask application as usual.
4. Log in as Admin and open Transport Master. In Bus Number Master, enter
   a bus number (e.g. BUS 01 or DL 1A 1234) and click Add Bus Number.
5. Open New Admission for the active academic session. Select a class,
   category, transport stand (if applicable), and the bus number.
6. Check the fee preview before saving. Test a new admission in your
   local/test database before deploying to Render.

Categories: GEN, OBC, SC, ST, EWS, STAFF, AREA.
EWS: all configured non-transport heads have zero amounts and annual fees,
including custom heads. The transport head continues to use the selected
stand rate and configured month percentages. Annual discount is set to
zero for EWS so transport is not discounted. If no transport is selected,
the total fee is zero. STAFF and AREA have standard class fees.

Bus Numbers: school-level master, shared by academic sessions. Bus
selection is optional. Duplicate numbers are blocked (case insensitive).
MongoDB creates the transport_buses collection and unique index as needed.
No migration of existing bus numbers is performed. Modify Admission
retains previously saved bus numbers and permits new master selections.

EWS category is retained in promotion and fee recalculation on class changes.
Changing to/from EWS in Modify Admission recalculates the fees only when
there have been no fee payments or scheduled transport modifications.
Already saved records and receipts are not bulk changed.

Files: app.py, transport_settings.py, student_crud.py, student_promotion.py,
admission_policy.py.
These replacements are based on SGN_SCHOOL(2).rar. No super-admin update
files are replaced. If you separately changed any of these four files after
that upload, merge the modifications rather than overwrite them blindly.

Validation: Python compilation, Jinja template parsing, mocked admission
POST tests and frontend fee-preview logic, plus mock Modify Admission tests
passed. Full Flask/MongoDB integration and deployment have not been tested.
