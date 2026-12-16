DAKSH D SCHOOL ERP - STUDENT COMPLETE DETAILS
Accounts > Student Complete Details

REQUIREMENT
Install SGN_Complete_New_Admission_Update.zip first. This update uses its
admission_details.py, admission_policy.py, and templates/admission_style.html,
and its saved document records. If you changed student_crud.py since that
update, merge the new details functions/route rather than overwriting your
custom changes.

INSTALLATION (Windows)
1. Back up SGN_SCHOOL.
2. Extract this ZIP into D:\SGN-ONLINE\SGN_SCHOOL.
   Copy student_crud.py, templates\student_complete_details.html,
   and install_student_details_menu.py into their respective paths.
3. At Command Prompt:
   cd /d D:\SGN-ONLINE\SGN_SCHOOL
   python install_student_details_menu.py
4. The installer adds exactly one Student Complete Details link inside
   the ADMIN Accounts menu and keeps the existing base.html backup.
   It is safe to run twice. It does not replace other menus.
   If it reports the Accounts menu was not found, do not overwrite base.html;
   use the optional manual menu snippet below.
5. Restart Flask. Login as Admin and open Accounts > Student Complete Details.
6. Search using actual test admission code or name, check details, documents
   and Print. If multiple students share a name, choose the correct record.
7. After local tests, commit the updated application files:
   git add student_crud.py templates/student_complete_details.html templates/base.html
   git commit -m "Add student complete details and saved documents in Accounts"
   git push
   The installer and backup need not be committed or deployed to Render.

MANUAL MENU SNIPPET (only if needed)
Insert in the admin Accounts <ul> in templates/base.html:
{% if admin_menu_allowed('student_crud_bp.complete_details') %}
<li><a class="nav-link text-white" href="{{ url_for('student_crud_bp.complete_details') }}" target="contentFrame">📋 Student Complete Details</a></li>
{% endif %}

FEATURES
- Active academic session, own school only, Admin with Student Modify
  module access (including Super Admin). Does not grant clerk or teacher
  access to sensitive information.
- Exact admission code, partial code or case-insensitive student name.
  Duplicate/multiple matches show class, section, code, status; select a row.
- Read-only student information, parents, emergency/guardian contact,
  address, prior school, transport registration, concessions, admission
  metadata and status; ID numbers are masked on view and print. Student
  photo is displayed when saved in MongoDB.
- Annual and previous pending fees, paid/outstanding balances, individual
  fee heads, month-wise outstanding and latest 50 payment records (including
  cancelled status and late fees). Reconciliation warning for inconsistent
  ledger. Open full Student Ledger for complete transactions when permitted.
- Each saved admission document displays availability, verification and
  verifying account. Download individual files or photo. Missing files
  are shown as unavailable, not as successfully uploaded. The Modify /
  Upload Documents link opens the existing admin modification screen.
- Print read-only details. No new document data is copied or changed.
- No migration, no new dependencies, no changes to main.py, security files,
  parent or mobile apps. Menu uses existing student_crud_bp permissions.

TESTS
Python compilation, Jinja rendering, mocked name/code search, multiple
matches, school isolation, pending records, fee totals, sensitive ID
masking, download authorization and non-destructive menu installation
passed. Live Flask, MongoDB and Render have not been tested in this workspace.
